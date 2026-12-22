import { type APIRequestContext, type Page, expect, test } from "@playwright/test";
import { submitSignUp } from "./support";

// Every test makes its own account with a unique email, so runs never collide and
// nothing needs deleting afterwards.
function uniqueEmail(tag: string): string {
  const salt = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  return `ui-${tag}-${salt}@example.com`;
}

const PASSWORD = "correct horse battery";

/** POST /api/auth/signup, waiting out the per-IP sign-up limit if a run trips it. */
async function apiSignUp(request: APIRequestContext, email: string, name = "Asha") {
  for (let attempt = 0; attempt < 5; attempt++) {
    const r = await request.post("/api/auth/signup", {
      data: { email, password: PASSWORD, name },
    });
    if (r.status() !== 429) {
      expect(r.status(), await r.text()).toBe(200);
      return;
    }
    const wait = Number(r.headers()["retry-after"] ?? "5");
    await new Promise((done) => setTimeout(done, wait * 1000));
  }
  throw new Error("sign-up stayed rate-limited");
}

/** A signed-in, onboarded account in this page's browser context. */
async function signedInUser(page: Page, tag: string): Promise<string> {
  const email = uniqueEmail(tag);
  await apiSignUp(page.request, email);
  const r = await page.request.patch("/api/v1/profile", {
    data: { diet: "veg", city: "Bengaluru", allergens: [] },
  });
  expect(r.status(), await r.text()).toBe(200);
  return email;
}

const MCP_INITIALIZE = {
  jsonrpc: "2.0",
  id: 1,
  method: "initialize",
  params: {
    protocolVersion: "2025-06-18",
    capabilities: {},
    clientInfo: { name: "ui-test", version: "1" },
  },
};

function postMcp(request: APIRequestContext, token: string) {
  return request.post("/mcp", {
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/json, text/event-stream",
    },
    data: MCP_INITIALIZE,
  });
}

test("sign up → onboarding → chat", async ({ page }) => {
  await page.goto("/signup");
  await page.getByLabel("Your name").fill("Asha Rao");
  await page.getByLabel("Email").fill(uniqueEmail("signup"));
  await page.getByLabel("Password").fill(PASSWORD);
  await submitSignUp(page);

  await expect(page).toHaveURL(/\/onboarding$/);
  await page.getByLabel("City").selectOption({ label: "Pune" });
  await page.getByLabel("Address line").fill("14 Koregaon Park Lane 5");
  await page.getByRole("radio", { name: "Jain" }).check();
  await page.getByRole("checkbox", { name: "Gluten" }).check();
  await page.getByLabel("Default budget").fill("400");
  await page.getByRole("button", { name: "Save and start ordering" }).click();

  await expect(page).toHaveURL(/\/chat$/);
  const r = await page.request.get("/api/v1/profile");
  expect(r.status()).toBe(200);
  const { profile } = await r.json();
  expect(profile.diet).toBe("jain");
  expect(profile.allergens).toEqual(["gluten"]);
  expect(profile.budget).toBe(400);
  expect(profile.city).toBe("Pune");
  expect(profile.default_address.line).toBe("14 Koregaon Park Lane 5");
  expect(profile.default_address.city).toBe("Pune");
});

test("signed-out visitors are sent to /login", async ({ page }) => {
  for (const path of ["/chat", "/settings", "/orders", "/restaurants", "/connect", "/onboarding"]) {
    await page.goto(path);
    await expect(page).toHaveURL(/\/login$/);
  }
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
});

test("a new account is sent to onboarding until its profile is saved", async ({ page }) => {
  await apiSignUp(page.request, uniqueEmail("onboard"));
  await page.goto("/settings");
  await expect(page).toHaveURL(/\/onboarding$/);
  await page.goto("/chat");
  await expect(page).toHaveURL(/\/onboarding$/);
});

test("wrong password shows 'Invalid email or password' and stays on /login", async ({
  page,
  request,
}) => {
  const email = uniqueEmail("login");
  await apiSignUp(request, email); // a separate context: the page stays signed out

  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("not the password");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("alert")).toHaveText("Invalid email or password");
  await expect(page).toHaveURL(/\/login$/);

  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/onboarding$/); // never onboarded
});

test("log out ends the session, and says so when it could not", async ({ page }) => {
  await signedInUser(page, "logout");
  await page.goto("/settings");
  await page.route("**/api/auth/logout", (route) => route.abort());
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page).toHaveURL(/\/settings$/);
  await page.unroute("**/api/auth/logout");
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  expect((await page.request.get("/api/auth/me")).status()).toBe(401);
  // The next person to log in here starts at the front, not in the last one's settings.
  expect(await page.evaluate(() => (history.state as { usr?: { from?: string } | null } | null)?.usr?.from)).toBeUndefined();
  // A page asked for after that is still remembered.
  await page.getByRole("link", { name: "Twiggy", exact: true }).click();
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Connect Claude" }).click();
  await expect(page).toHaveURL(/\/login$/);
  expect(await page.evaluate(() => (history.state as { usr?: { from?: string } | null } | null)?.usr?.from)).toBe("/connect");
  await page.goto("/settings");
  await expect(page).toHaveURL(/\/login$/);
});

test("create a token, see it once, revoke it", async ({ page, request, context, baseURL }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await signedInUser(page, "token");
  await page.goto("/connect");

  await page.getByLabel("Token name").fill("Claude Desktop");
  await page.getByRole("button", { name: "Create token" }).click();
  const shown = page.getByLabel("New token");
  await expect(shown).toHaveValue(/^twg_/);
  const token = await shown.inputValue();

  // The config snippets point at this origin's /mcp and carry the token.
  const claude = page.getByLabel("Claude Desktop config");
  await expect(claude).toContainText(`${baseURL}/mcp`);
  await expect(claude).toContainText(`Authorization: Bearer ${token}`);
  await expect(page.getByLabel("Cursor config")).toContainText(token);

  await page.getByRole("button", { name: "Copy token" }).click();
  await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(token);
  const stored = await page.evaluate(() =>
    JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie]),
  );
  expect(stored).not.toContain(token);

  // It works before revoking.
  expect((await postMcp(request, token)).status()).not.toBe(401);

  // Shown once: after a reload only the label is listed.
  await page.reload();
  await expect(page.getByLabel("New token")).toHaveCount(0);
  await expect(page.getByText(token)).toHaveCount(0);
  const row = page.getByRole("listitem").filter({ hasText: "Claude Desktop" });
  await expect(row).toBeVisible();

  await row.getByRole("button", { name: "Revoke" }).click();
  await row.getByRole("button", { name: "Revoke token" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "Claude Desktop" })).toHaveCount(0);

  expect((await postMcp(request, token)).status()).toBe(401);
});

test("settings edits persist after reload", async ({ page }) => {
  await signedInUser(page, "settings");
  await page.goto("/settings");

  await page.getByLabel("City").selectOption({ label: "Mumbai" });
  await page.getByRole("radio", { name: "Eggetarian" }).check();
  await page.getByRole("checkbox", { name: "Dairy" }).check();
  await page.getByRole("checkbox", { name: "Tree nuts" }).check();
  await page.getByLabel("Default budget").fill("650");
  await page.getByRole("button", { name: "Save profile" }).click();
  await expect(page.getByRole("status")).toHaveText("Profile saved");

  await page.reload();
  await expect(page.getByLabel("City")).toHaveValue("Mumbai");
  await expect(page.getByRole("radio", { name: "Eggetarian" })).toBeChecked();
  await expect(page.getByRole("checkbox", { name: "Dairy" })).toBeChecked();
  await expect(page.getByRole("checkbox", { name: "Tree nuts" })).toBeChecked();
  await expect(page.getByRole("checkbox", { name: "Gluten" })).not.toBeChecked();
  await expect(page.getByLabel("Default budget")).toHaveValue("650");

  // An empty budget clears it.
  await page.getByLabel("Default budget").fill("");
  await page.getByRole("button", { name: "Save profile" }).click();
  await expect(page.getByRole("status")).toHaveText("Profile saved");
  await page.reload();
  await expect(page.getByLabel("Default budget")).toHaveValue("");
  const { profile } = await (await page.request.get("/api/v1/profile")).json();
  expect(profile.budget).toBeNull();
  expect(profile.diet).toBe("eggetarian");
  expect(profile.allergens).toEqual(["dairy", "tree_nut"]);
  expect(profile.city).toBe("Mumbai");
});

test("orders page shows the empty state for a new account", async ({ page }) => {
  await signedInUser(page, "orders");
  await page.goto("/orders");
  await expect(page.getByRole("heading", { name: "Orders", exact: true })).toBeVisible();
  await expect(page.getByText("No orders yet")).toBeVisible();
});

test("deep link /settings loads after a hard refresh", async ({ page }) => {
  await signedInUser(page, "deeplink");
  const first = await page.goto("/settings");
  expect(first?.status()).toBe(200);
  expect(first?.headers()["cache-control"]).toBe("no-cache");
  await expect(page.getByRole("heading", { name: "Settings", level: 1 })).toBeVisible();

  await page.reload();
  await expect(page).toHaveURL(/\/settings$/);
  await expect(page.getByRole("heading", { name: "Settings", level: 1 })).toBeVisible();

  // The fallback never answers for the API.
  const api = await page.request.get("/api/not-a-route");
  expect(api.status()).toBe(404);
  expect(api.headers()["content-type"]).toContain("application/json");
});
