import { createHash, randomBytes } from "node:crypto";
import { type APIRequestContext, type Page, expect, test } from "@playwright/test";
import { PASSWORD, signUp, tooWide } from "./support";

// The OAuth consent page (/authorize?request=<handle>). A client registers over the API,
// then the page's own browser context opens /oauth/authorize, so the consent cookie is
// set where the page runs. The client's redirect is a loopback address that nothing
// listens on: page.route answers it, and the test reads the code and state from the URL.

test.describe.configure({ timeout: 120_000 });

const PORT = 53682;
const REDIRECT = `http://127.0.0.1:${PORT}/callback`;
const RESOURCE = `http://127.0.0.1:${process.env.UI_TEST_PORT ?? 8770}/mcp`;

interface Flow {
  clientId: string;
  verifier: string;
  state: string;
  url: string;
}

async function newFlow(request: APIRequestContext, name = "Claude Code"): Promise<Flow> {
  const r = await request.post("/oauth/register", {
    data: {
      client_name: name,
      redirect_uris: [REDIRECT],
      grant_types: ["authorization_code"],
      response_types: ["code"],
      token_endpoint_auth_method: "none",
    },
  });
  expect(r.status(), await r.text()).toBe(201);
  const clientId = (await r.json()).client_id as string;
  const verifier = randomBytes(32).toString("base64url");
  const challenge = createHash("sha256").update(verifier).digest("base64url");
  const state = randomBytes(8).toString("hex");
  const query = new URLSearchParams({
    response_type: "code",
    client_id: clientId,
    redirect_uri: REDIRECT,
    code_challenge: challenge,
    code_challenge_method: "S256",
    state,
    resource: RESOURCE,
  });
  return { clientId, verifier, state, url: `/oauth/authorize?${query}` };
}

/** Answer the loopback redirect in the page, so nothing needs to listen on the port. */
async function catchRedirect(page: Page): Promise<void> {
  await page.route(`http://127.0.0.1:${PORT}/**`, (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: "<p>Connected</p>" }),
  );
}

async function landedAt(page: Page): Promise<URL> {
  await page.waitForURL((url) => url.port === String(PORT));
  return new URL(page.url());
}

const approve = (page: Page) => page.getByRole("button", { name: "Approve" });
const deny = (page: Page) => page.getByRole("button", { name: "Deny" });

test("approving sends the app a code and its state", async ({ page }) => {
  await signUp(page, "consent-approve");
  const flow = await newFlow(page.request);
  await catchRedirect(page);

  await page.goto(flow.url);
  await expect(page).toHaveURL(/\/authorize\?request=/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Connect an app to your Twiggy account?");
  await expect(page.getByText("Claude Code", { exact: true })).toBeVisible();
  await expect(page.getByText("as reported by the app")).toBeVisible();
  await expect(
    page.getByText(`After you approve, you'll be sent to a program on this computer, port ${PORT}`),
  ).toBeVisible();
  await page.setViewportSize({ width: 320, height: 800 });
  expect(await tooWide(page)).toEqual([]);
  await expect(page.getByRole("list", { name: "It will be able to" }).getByRole("listitem")).toHaveText([
    "search restaurants",
    "manage your cart",
    "place orders you confirm",
  ]);
  await expect(page.getByText("Only approve if you just started connecting from Claude yourself.")).toBeVisible();

  await approve(page).click();
  const back = await landedAt(page);
  expect(`${back.origin}${back.pathname}`).toBe(REDIRECT);
  expect(back.searchParams.get("state")).toBe(flow.state);
  const code = back.searchParams.get("code") ?? "";
  expect(code).not.toBe("");

  // The code is real: the app can exchange it for a token.
  const token = await page.request.post("/oauth/token", {
    form: {
      grant_type: "authorization_code",
      code,
      redirect_uri: REDIRECT,
      client_id: flow.clientId,
      code_verifier: flow.verifier,
    },
  });
  expect(token.status(), await token.text()).toBe(200);
  expect((await token.json()).access_token).toMatch(/^twg_/);
});

test("a double click on Approve sends one answer", async ({ page }) => {
  await signUp(page, "consent-double");
  const flow = await newFlow(page.request);
  await catchRedirect(page);
  let answers = 0;
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/api\/oauth\/requests\/[^/]+\/approve$/.test(new URL(r.url()).pathname)) answers++;
  });
  await page.goto(flow.url);
  await approve(page).dblclick();
  const back = await landedAt(page);
  expect(back.searchParams.get("code")).not.toBeNull();
  expect(answers).toBe(1);
});

test("denying tells the app no", async ({ page }) => {
  await signUp(page, "consent-deny");
  const flow = await newFlow(page.request);
  await catchRedirect(page);
  await page.goto(flow.url);
  await deny(page).click();
  const back = await landedAt(page);
  expect(back.searchParams.get("error")).toBe("access_denied");
  expect(back.searchParams.get("state")).toBe(flow.state);
  expect(back.searchParams.get("code")).toBeNull();
});

test("a sign-in started in another browser cannot be answered here", async ({ page, browser }) => {
  // This browser starts the sign-in, and is sent to the consent page.
  const flow = await newFlow(page.request);
  const started = await page.request.get(flow.url, { maxRedirects: 0 });
  expect(started.status()).toBe(302);
  const consent = new URL(started.headers().location ?? "");

  // A different browser, signed in, opens the same consent link.
  const other = await browser.newContext();
  try {
    const victim = await other.newPage();
    await signUp(victim, "consent-other");
    await victim.goto(`${consent.pathname}${consent.search}`);
    await expect(
      victim.getByText("This sign-in was started in a different browser. Start again from your app."),
    ).toBeVisible();
    await expect(approve(victim)).toHaveCount(0);
    await expect(deny(victim)).toHaveCount(0);
  } finally {
    await other.close();
  }
});

test("a signed-out visitor logs in and comes back to the consent page", async ({ page }) => {
  const email = await signUp(page, "consent-login");
  expect((await page.request.post("/api/auth/logout", { data: {} })).status()).toBe(200);
  const flow = await newFlow(page.request, "Claude");
  await catchRedirect(page);

  await page.goto(flow.url);
  await expect(page).toHaveURL(/\/login$/);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();

  await expect(page).toHaveURL(/\/authorize\?request=/);
  await expect(page.getByText("Claude", { exact: true })).toBeVisible();
  await approve(page).click();
  const back = await landedAt(page);
  expect(back.searchParams.get("code")).not.toBeNull();
  expect(back.searchParams.get("state")).toBe(flow.state);
});

test("an expired or answered request says so", async ({ page }) => {
  await signUp(page, "consent-gone");
  await page.goto("/authorize?request=not-a-real-request");
  await expect(page.getByText("This sign-in request has expired or was already answered.")).toBeVisible();
  await expect(approve(page)).toHaveCount(0);
});

test("an app can be connected without being able to place orders", async ({ page }) => {
  await signUp(page, "consent-reader");
  const flow = await newFlow(page.request);
  await catchRedirect(page);
  await page.goto(flow.url);
  const canOrder = page.getByRole("checkbox", { name: "Can place orders" });
  await expect(canOrder).toBeChecked();
  await canOrder.uncheck();
  await expect(page.getByRole("list", { name: "It will be able to" }).getByRole("listitem")).toHaveText([
    "search restaurants",
    "manage your cart",
  ]);
  await expect(page.getByText("Place or cancel orders", { exact: true })).toBeVisible();
  await approve(page).click();
  const code = (await landedAt(page)).searchParams.get("code") ?? "";
  const token = await page.request.post("/oauth/token", {
    form: {
      grant_type: "authorization_code",
      code,
      redirect_uri: REDIRECT,
      client_id: flow.clientId,
      code_verifier: flow.verifier,
    },
  });
  expect(token.status(), await token.text()).toBe(200);
  const { tokens } = await (await page.request.get("/api/v1/tokens")).json();
  expect(tokens.map((t: { can_order: boolean }) => t.can_order)).toEqual([false]);
});
