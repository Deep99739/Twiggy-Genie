import { type APIRequestContext, type Page, expect, test } from "@playwright/test";
import { composer, createAccount, signUp } from "./support";

// The live cart panel on /chat against the real server. The panel follows GET
// /api/events; every change here is made somewhere else (Genie, MCP, REST) or through
// the panel's own buttons, and the panel must show it without a reload.

const PASSWORD = "correct horse battery";
test.describe.configure({ timeout: 120_000 });

const ORDER = { kind: "order", has_target: true, has_constraints: false, refers_to_previous: false };

function uniqueEmail(tag: string): string {
  const salt = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  return `ui-cart-${tag}-${salt}@example.com`;
}

/** A signed-in, onboarded veg Bengaluru user with a default address, on /chat. */
async function cartUser(page: Page, tag: string): Promise<void> {
  const email = uniqueEmail(tag);
  for (let attempt = 0; ; attempt++) {
    const r = await page.request.post("/api/auth/signup", { data: { email, password: PASSWORD, name: "Asha" } });
    if (r.status() === 429 && attempt < 5) {
      await new Promise((done) => setTimeout(done, Number(r.headers()["retry-after"] ?? "5") * 1000));
      continue;
    }
    expect(r.status(), await r.text()).toBe(200);
    break;
  }
  const profile = await page.request.patch("/api/v1/profile", {
    data: { diet: "veg", city: "Bengaluru", allergens: ["peanut"] },
  });
  expect(profile.status(), await profile.text()).toBe(200);
  const address = await page.request.post("/api/v1/addresses", {
    data: { label: "Home", line: "12 MG Road", city: "Bengaluru", make_default: true },
  });
  expect(address.status(), await address.text()).toBe(200);
  await page.goto("/chat");
  await expect(page.getByRole("heading", { name: "Chat with Genie" })).toBeVisible();
}

const panel = (page: Page) => page.getByRole("complementary", { name: "Your cart" });
const EMPTY = "Your cart is empty. Ask Genie for something.";

async function addOverRest(page: Page, dishId = "D0001", quantity = 1): Promise<void> {
  const r = await page.request.post("/api/v1/cart/items", { data: { dish_id: dishId, quantity } });
  expect(r.status(), await r.text()).toBe(200);
}

async function mcpAdd(request: APIRequestContext, token: string, dishId: string): Promise<void> {
  const r = await request.post("/mcp", {
    headers: { Authorization: `Bearer ${token}`, Accept: "application/json, text/event-stream" },
    data: {
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: { name: "add_to_cart", arguments: { dish_id: dishId } },
    },
  });
  expect(r.status(), await r.text()).toBe(200);
  const body = await r.json();
  expect(body.result?.structuredContent?.ok, JSON.stringify(body)).toBe(true);
}

test("the panel updates while Genie adds items", async ({ page }) => {
  await cartUser(page, "genie");
  await expect(panel(page)).toContainText(EMPTY);

  const mock = {
    intent: ORDER,
    steps: [{ tool_calls: [{ name: "add_to_cart", args: { dish_id: "D0001", quantity: 2 } }] }, { text: "Added it." }],
  };
  await page.setExtraHTTPHeaders({ "x-genie-mock": Buffer.from(JSON.stringify(mock)).toString("base64") });
  const composer = page.getByRole("textbox", { name: "Message Genie" });
  await composer.fill("two mysore masala dosas");
  await composer.press("Enter");

  await expect(panel(page)).toContainText("Mysore Masala Dosa", { timeout: 3000 });
  await expect(panel(page).getByLabel("Quantity of Mysore Masala Dosa")).toHaveText("2");
  await expect(panel(page)).toContainText("₹686");
  await expect(panel(page)).not.toContainText(EMPTY);
});

test("the panel updates when the cart changes through MCP in another client", async ({ page, request }) => {
  await cartUser(page, "mcp");
  await expect(panel(page)).toContainText(EMPTY);
  const minted = await page.request.post("/api/v1/tokens", { data: { label: "Another client" } });
  expect(minted.status(), await minted.text()).toBe(200);
  const { token } = (await minted.json()) as { token: string };

  await mcpAdd(request, token, "D0001");
  await expect(panel(page)).toContainText("Mysore Masala Dosa", { timeout: 3000 });
});

test("the stepper changes quantity and total", async ({ page }) => {
  await cartUser(page, "stepper");
  await addOverRest(page);
  const box = panel(page);
  const quantity = box.getByLabel("Quantity of Mysore Masala Dosa");
  await expect(quantity).toHaveText("1");
  await expect(box.getByTestId("cart-total")).toHaveText("₹343");
  await expect(box).toContainText(/about \d+ min/);
  const restaurant = (await (await page.request.get("/api/v1/cart")).json()).cart.restaurant.name as string;
  await expect(box.getByRole("heading", { name: restaurant })).toBeVisible();

  await box.getByRole("button", { name: "Increase Mysore Masala Dosa" }).click();
  await expect(quantity).toHaveText("2");
  await expect(box.getByTestId("cart-total")).toHaveText("₹686");

  await box.getByRole("button", { name: "Decrease Mysore Masala Dosa" }).click();
  await expect(quantity).toHaveText("1");
  await expect(box.getByTestId("cart-total")).toHaveText("₹343");

  // The server's cart, not a copy in the page.
  const cart = await (await page.request.get("/api/v1/cart")).json();
  expect(cart.cart.lines[0].quantity).toBe(1);

  await box.getByRole("button", { name: "Remove Mysore Masala Dosa" }).click();
  await expect(box).toContainText(EMPTY);
  const after = await (await page.request.get("/api/v1/cart")).json();
  expect(after.cart.lines).toEqual([]);
});

test("the panel recovers after the stream ends", async ({ page }) => {
  // The first stream ends at once (as at the server's time limit) and the next attempt
  // fails outright; the one after that reaches the server.
  let attempts = 0;
  await page.route("**/api/events", async (route) => {
    attempts += 1;
    if (attempts === 1) {
      await route.fulfill({ status: 200, contentType: "text/event-stream", body: ": ping\n\n" });
    } else if (attempts === 2) {
      await route.abort("connectionreset");
    } else {
      await route.continue();
    }
  });
  await cartUser(page, "recover");
  await expect.poll(() => attempts, { timeout: 10_000 }).toBeGreaterThanOrEqual(3);
  await expect(panel(page)).toContainText(EMPTY);

  await addOverRest(page);
  await expect(panel(page)).toContainText("Mysore Masala Dosa", { timeout: 5000 });
});

/** The page is hidden or seen again, as when the user switches tabs. */
async function show(page: Page, state: "hidden" | "visible"): Promise<void> {
  await page.evaluate((s) => {
    Object.defineProperty(document, "visibilityState", { value: s, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  }, state);
}

test("a page left open starts over when the browser signs in as someone else", async ({ page }) => {
  await cartUser(page, "first");
  await addOverRest(page);
  await expect(panel(page)).toContainText("Mysore Masala Dosa");

  // Another tab signs in as someone else: same cookies, and this page is told nothing.
  const closed = page.waitForEvent("requestfailed", (r) => r.url().endsWith("/api/events"));
  await show(page, "hidden");
  await closed;
  const email = await createAccount(page, "second");
  const profile = { diet: "veg", city: "Bengaluru", allergens: [] };
  expect((await page.request.patch("/api/v1/profile", { data: profile })).status()).toBe(200);

  const loaded = page.waitForEvent("load");
  await show(page, "visible");
  await loaded;
  await expect(panel(page)).toContainText(EMPTY);
  expect((await (await page.request.get("/api/auth/me")).json()).email).toBe(email);
});

test("a hidden page closes its stream, and catches up when it is seen again", async ({ page }) => {
  let opened = 0;
  let closed = 0;
  page.on("request", (r) => {
    if (r.url().endsWith("/api/events")) opened += 1;
  });
  page.on("requestfailed", (r) => {
    if (r.url().endsWith("/api/events")) closed += 1;
  });

  await cartUser(page, "hidden");
  await expect(panel(page)).toContainText(EMPTY);
  await show(page, "hidden");
  await expect.poll(() => closed, { timeout: 10_000 }).toBe(1);

  await addOverRest(page);
  await page.waitForTimeout(1000);
  // Paused on purpose: the panel keeps what it last showed, with no word of trouble.
  await expect(panel(page)).toContainText(EMPTY);
  expect(opened).toBe(1);

  await show(page, "visible");
  await expect(panel(page)).toContainText("Mysore Masala Dosa", { timeout: 3000 });
  expect(opened).toBe(2);
});

test("editing one line keeps another line's edit pending until it settles", async ({ page }) => {
  await cartUser(page, "pending");
  await addOverRest(page, "D0001");
  await addOverRest(page, "D0006");
  const lines = (await (await page.request.get("/api/v1/cart")).json()).cart.lines as {
    line_id: string;
    name: string;
  }[];
  const [a, b] = lines;
  if (!a || !b) throw new Error("expected two cart lines");

  // Line A's change is slow to answer; line B's is not.
  let releaseA = () => {};
  const aHeld = new Promise<void>((done) => {
    releaseA = done;
  });
  await page.route(`**/api/v1/cart/items/${a.line_id}`, async (route) => {
    await aHeld;
    await route.continue();
  });

  const box = panel(page);
  const increaseA = box.getByRole("button", { name: `Increase ${a.name}` });
  await expect(box.getByLabel(`Quantity of ${b.name}`)).toHaveText("1");
  // Two quick taps are two more: the second waits for the first one's answer.
  await increaseA.click();
  await increaseA.click();
  await expect(box.getByLabel(`Quantity of ${a.name}`)).toHaveText("3");
  await box.getByRole("button", { name: `Increase ${b.name}` }).click();
  await expect(box.getByLabel(`Quantity of ${b.name}`)).toHaveText("2");
  // B finishing says nothing about A: ordering waits for both.
  await expect(box.getByRole("button", { name: "Review order" })).toBeDisabled();

  releaseA();
  await expect(box.getByRole("button", { name: "Review order" })).toBeEnabled();
  await expect(box.getByLabel(`Quantity of ${a.name}`)).toHaveText("3");
  const saved = (await (await page.request.get("/api/v1/cart")).json()).cart.lines as { name: string; quantity: number }[];
  expect(saved.find((l) => l.name === a.name)?.quantity).toBe(3);
});

test("with the keyboard, reaching one dish never lands on Remove", async ({ page }) => {
  await signUp(page, "cart-keys");
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: "D0001", quantity: 2 } })).status()).toBe(200);
  await page.goto("/chat");
  const cart = page.getByRole("complementary", { name: "Your cart" });
  const quantity = cart.getByLabel("Quantity of Mysore Masala Dosa");
  await cart.getByRole("button", { name: "Decrease Mysore Masala Dosa" }).press("Enter");
  await expect(quantity).toHaveText("1");
  await expect(quantity).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(quantity).toHaveText("1");
  // The place in the row is kept: the next Tab reaches the plus button.
  await page.keyboard.press("Tab");
  await expect(cart.getByRole("button", { name: "Increase Mysore Masala Dosa" })).toBeFocused();
});

test("an answer about the cart does not pull focus back from the message box", async ({ page }) => {
  await signUp(page, "cart-focus");
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: "D0001" } })).status()).toBe(200);
  await page.goto("/chat");
  const cart = page.getByRole("complementary", { name: "Your cart" });
  let answer = () => {};
  const held = new Promise<void>((done) => {
    answer = done;
  });
  await page.route("**/api/v1/cart/**", async (route) => {
    await held;
    await route.continue();
  });
  await cart.getByRole("button", { name: "Increase Mysore Masala Dosa" }).press("Enter");
  await composer(page).focus();
  await composer(page).evaluate((box: HTMLElement) => box.blur());
  answer();
  await expect(cart.getByLabel("Quantity of Mysore Masala Dosa")).toHaveText("2");
  await expect(cart.getByRole("button", { name: "Increase Mysore Masala Dosa" })).toBeEnabled();
  await expect(cart.getByRole("button", { name: "Increase Mysore Masala Dosa" })).not.toBeFocused();
});
