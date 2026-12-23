import { type APIRequestContext, type Page, expect, test } from "@playwright/test";
import { PASSWORD, orderCount, signUp, tooWide } from "./support";

// Approving an assistant's order on Twiggy. The assistant here is a personal token used over
// REST, which the server treats exactly like one on /mcp.

test.describe.configure({ timeout: 120_000 });

const title = (page: Page) => page.getByRole("heading", { level: 1 });
const approve = (page: Page) => page.getByRole("button", { name: "Approve order" });

interface Assistant {
  preview(): Promise<string>;
  place(id: string): Promise<{ status: number; body: any }>;
}

async function assistant(page: Page): Promise<Assistant> {
  const minted = await page.request.post("/api/v1/tokens", { data: { label: "Claude" } });
  expect(minted.status(), await minted.text()).toBe(200);
  const headers = { authorization: `Bearer ${(await minted.json()).token}` };
  const http: APIRequestContext = page.request;
  return {
    async preview() {
      const added = await http.post("/api/v1/cart/items", { headers, data: { dish_id: "D0001" } });
      expect(added.status(), await added.text()).toBe(200);
      const r = await http.post("/api/v1/orders/preview", { headers, data: {} });
      expect(r.status(), await r.text()).toBe(200);
      return (await r.json()).confirmation_id;
    },
    async place(id) {
      const r = await http.post("/api/v1/orders", { headers, data: { confirmation_id: id } });
      return { status: r.status(), body: await r.json() };
    },
  };
}

async function askOnTwiggy(page: Page): Promise<void> {
  const r = await page.request.patch("/api/v1/profile", { data: { approve_on_site: true } });
  expect(r.status(), await r.text()).toBe(200);
}

test("turned on in Settings, an assistant's order waits for a yes on its page", async ({ page }) => {
  await signUp(page, "approve");
  await page.goto("/settings");
  const setting = page.getByRole("switch", { name: "Ask me on Twiggy first" });
  await expect(setting).not.toBeChecked();
  await setting.click();
  await expect(setting).toBeChecked();
  await page.reload();
  await expect(setting).toBeChecked();

  const claude = await assistant(page);
  const id = await claude.preview();
  const refused = await claude.place(id);
  expect(refused.body.error.code).toBe("approval_required");

  await page.goto(new URL(refused.body.error.details.approval_url).pathname);
  await expect(title(page)).toHaveText("Approve this order?");
  const order = page.getByRole("region", { name: "The order" });
  await expect(order).toContainText("Mysore Masala Dosa");
  await expect(order).toContainText("Chaat Hub 1");
  await expect(order).toContainText("12 MG Road");
  await expect(page.getByTestId("approve-total")).toHaveText("₹343");
  await page.setViewportSize({ width: 320, height: 800 });
  expect(await tooWide(page)).toEqual([]);

  await approve(page).click();
  await expect(title(page)).toHaveText("Approved");
  await expect(approve(page)).toHaveCount(0);
  expect(await orderCount(page)).toBe(0); // a yes, not an order

  const placed = await claude.place(id);
  expect(placed.status, JSON.stringify(placed.body)).toBe(200);
  await page.reload();
  await expect(title(page)).toHaveText("This is already ordered");
  await page.getByRole("link", { name: "See the order" }).click();
  await expect(page.getByRole("complementary", { name: "Order summary" })).toContainText("You approved this on Twiggy.");
});

test("a signed-out visitor logs in and comes back to approve", async ({ page }) => {
  const email = await signUp(page, "approve-login");
  await askOnTwiggy(page);
  const claude = await assistant(page);
  const id = await claude.preview();
  expect((await page.request.post("/api/auth/logout", { data: {} })).status()).toBe(200);

  await page.goto(`/approve/${id}`);
  await expect(page).toHaveURL(/\/login$/);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(new RegExp(`/approve/${id}$`));
  await approve(page).click();
  await expect(title(page)).toHaveText("Approved");
});

test("an old preview, somebody else's and a made-up one cannot be approved", async ({ page, browser }) => {
  await signUp(page, "approve-mine");
  await askOnTwiggy(page);
  const claude = await assistant(page);
  const old = await claude.preview();
  const id = await claude.preview();
  await page.goto(`/approve/${old}`);
  await expect(title(page)).toHaveText("There is a newer preview");
  await expect(approve(page)).toHaveCount(0);

  const other = await browser.newContext();
  try {
    const theirs = await other.newPage();
    await signUp(theirs, "approve-theirs");
    for (const wanted of [id, "cnf_made_up"]) {
      await theirs.goto(`/approve/${wanted}`);
      await expect(title(theirs)).toHaveText("Nothing to approve here");
      await expect(approve(theirs)).toHaveCount(0);
      await expect(theirs.getByText("Mysore Masala Dosa")).toHaveCount(0);
    }
  } finally {
    await other.close();
  }

  // Expired: the server's own answer, since the page cannot wait ten minutes for it.
  await page.route(`**/api/v1/approvals/${id}`, (route) =>
    route.fulfill({
      status: 409,
      json: { ok: false, error: { code: "confirmation_expired", message: "Call preview_order again." }, messages: [] },
    }),
  );
  await page.goto(`/approve/${id}`);
  await expect(title(page)).toHaveText("This order has expired");
  await expect(page.getByText("preview_order")).toHaveCount(0);
});

test("a cart changed while the page was open is not approved", async ({ page }) => {
  await signUp(page, "approve-stale");
  await askOnTwiggy(page);
  const claude = await assistant(page);
  const id = await claude.preview();
  await page.goto(`/approve/${id}`);
  await expect(approve(page)).toBeVisible();
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: "D0001" } })).status()).toBe(200);
  await approve(page).click();
  await expect(title(page)).toHaveText("This order has changed");
  await expect(approve(page)).toHaveCount(0);
});
