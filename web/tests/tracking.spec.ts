import { type Page, expect, test } from "@playwright/test";

// Order tracking in the chat against the real server. Orders move at one simulated
// minute per second (ORDER_SIM_SECONDS_PER_MINUTE=1 in tests/serve.py), so a whole run
// to Delivered takes well under 45 s. Order states are checked over REST.

const PASSWORD = "correct horse battery";
const DELIVERED_WITHIN = 45_000;

test.describe.configure({ timeout: 120_000 });

const ORDER = { kind: "order", has_target: true, has_constraints: false, refers_to_previous: false };
const TRACK = { ...ORDER, kind: "track", has_target: false };

const ACCEPTED = /accepted your order$/;
const PREPARING = "Your food is being prepared";
const OUT = "Your order is out for delivery";
const DELIVERED = "Delivered. Enjoy!";
const ALL_LINES = [ACCEPTED, PREPARING, OUT, DELIVERED];

function uniqueEmail(tag: string): string {
  const salt = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  return `ui-track-${tag}-${salt}@example.com`;
}

async function chatUser(page: Page, tag: string): Promise<void> {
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

async function script(page: Page, mock: Record<string, unknown>): Promise<void> {
  await page.setExtraHTTPHeaders({ "x-genie-mock": Buffer.from(JSON.stringify(mock)).toString("base64") });
}

const composer = (page: Page) => page.getByRole("textbox", { name: "Message Genie" });
const statusLines = (page: Page) => page.getByTestId("status-line");
const tracker = (page: Page) => page.getByRole("group", { name: "Order progress" });

async function send(page: Page, text: string): Promise<void> {
  await composer(page).fill(text);
  await composer(page).press("Enter");
  await expect(page.getByTestId("user-message").last()).toHaveText(text);
  await expect(composer(page)).toBeEnabled({ timeout: 30_000 });
}

/** Preview one dosa through the chat and confirm it: returns the new order's id. */
async function placeOrder(page: Page): Promise<string> {
  await script(page, {
    intent: ORDER,
    steps: [
      { tool_calls: [{ name: "add_to_cart", args: { dish_id: "D0001" } }] },
      { tool_calls: [{ name: "preview_order", args: {} }] },
      { text: "Here is your order." },
    ],
  });
  await send(page, "one mysore masala dosa");
  const recorded = page.waitForResponse((r) => r.url().endsWith("/api/chat/parts") && r.status() === 200);
  await page.getByRole("button", { name: "Confirm order" }).click();
  await expect(page.getByRole("region", { name: "Order placed" })).toBeVisible();
  await recorded;
  const r = await page.request.get("/api/v1/orders");
  const orders = (await r.json()).orders as { order_id: string }[];
  expect(orders).toHaveLength(1);
  return orders[0]?.order_id ?? "";
}

async function orderStatus(page: Page, id: string): Promise<string> {
  const r = await page.request.get(`/api/v1/orders/${id}`);
  expect(r.status()).toBe(200);
  return (await r.json()).order.status;
}

/** Lets the test cut the live stream (/api/events) as a dropped connection would. */
async function droppableLiveStream(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const w = window as unknown as { __liveStreams: AbortController[]; __dropLive: () => void };
    w.__liveStreams = [];
    w.__dropLive = () => {
      for (const c of w.__liveStreams.splice(0)) c.abort();
    };
    const original = window.fetch.bind(window);
    window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (!url.includes("/api/events")) return original(input, init);
      const cut = new AbortController();
      w.__liveStreams.push(cut);
      init?.signal?.addEventListener("abort", () => cut.abort());
      return original(input, { ...init, signal: cut.signal });
    };
  });
}

test("status lines arrive in the chat with no user input, in order, until Delivered", async ({ page }) => {
  await chatUser(page, "lines");
  await placeOrder(page);

  await expect(page.getByText(DELIVERED)).toBeVisible({ timeout: DELIVERED_WITHIN });
  await expect(statusLines(page)).toHaveText(ALL_LINES);
  // The card updated in place: every step reached, nothing left to cancel.
  await expect(tracker(page).getByRole("listitem", { name: /Delivered, reached/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "Cancel order" })).toHaveCount(0);
});

test("cancel asks first, then shows Cancelled and stops updates", async ({ page }) => {
  await chatUser(page, "cancel");
  const id = await placeOrder(page);

  await page.getByRole("button", { name: "Cancel order" }).click();
  await expect(page.getByText("Cancel this order?")).toBeVisible();
  // Asking is not cancelling.
  expect(await orderStatus(page, id)).not.toBe("CANCELLED");
  await page.getByRole("button", { name: "Yes, cancel" }).click();

  await expect(page.getByRole("region", { name: "Order cancelled" })).toBeVisible();
  expect(await orderStatus(page, id)).toBe("CANCELLED");
  await expect(statusLines(page).last()).toHaveText("Order cancelled");
  const shown = await statusLines(page).count();
  await page.waitForTimeout(6000);
  await expect(statusLines(page)).toHaveCount(shown);
  await expect(page.getByText(OUT)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Cancel order" })).toHaveCount(0);
});

test("keeping the order leaves it as it was", async ({ page }) => {
  await chatUser(page, "keep");
  const id = await placeOrder(page);
  await page.getByRole("button", { name: "Cancel order" }).click();
  await page.getByRole("button", { name: "Keep order" }).click();
  await expect(page.getByText("Cancel this order?")).toHaveCount(0);
  expect(await orderStatus(page, id)).not.toBe("CANCELLED");
});

test("the Cancel button disappears once the order is out for delivery", async ({ page }) => {
  await chatUser(page, "out");
  await placeOrder(page);
  await expect(page.getByRole("button", { name: "Cancel order" })).toBeVisible();
  await expect(page.getByText(OUT)).toBeVisible({ timeout: DELIVERED_WITHIN });
  await expect(page.getByRole("button", { name: "Cancel order" })).toHaveCount(0);
});

test("a refused cancel shows the order as the server has it", async ({ page }) => {
  await droppableLiveStream(page);
  await chatUser(page, "refused");
  const id = await placeOrder(page);
  // The page stops hearing about the order, so it still offers Cancel after the order
  // has gone out for delivery; the server is the one that says no.
  await page.route("**/api/events", (route) => route.abort());
  await page.evaluate(() => (window as unknown as { __dropLive: () => void }).__dropLive());
  await expect.poll(() => orderStatus(page, id), { timeout: DELIVERED_WITHIN }).toMatch(/OUT_FOR_DELIVERY|DELIVERED/);
  await page.getByRole("button", { name: "Cancel order" }).click();
  await page.getByRole("button", { name: "Yes, cancel" }).click();
  await expect(page.getByText(/can no longer be cancelled/)).toBeVisible();
  await expect(page.getByRole("region", { name: "Order placed" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Cancel order" })).toHaveCount(0);
});

test("'where is my order?' is answered from track_order", async ({ page }) => {
  await chatUser(page, "where");
  const id = await placeOrder(page);
  await script(page, {
    intent: TRACK,
    steps: [{ tool_calls: [{ name: "track_order", args: {} }] }, { text: "Here is your order." }],
  });
  await send(page, "where is my order?");

  const trace = page.getByTestId("tool-trace").filter({ hasText: "track_order" });
  await expect(trace).toHaveCount(1);
  await trace.locator("summary").click();
  await expect(trace.getByTestId("trace-result")).toContainText(`"order_id": "${id}"`);
  await expect(trace.getByTestId("trace-result")).toContainText('"status"');
});

test("status lines are not repeated after a reconnect", async ({ page }) => {
  await droppableLiveStream(page);
  await chatUser(page, "reconnect");
  await placeOrder(page);
  await expect(statusLines(page).first()).toHaveText(ACCEPTED, { timeout: DELIVERED_WITHIN });

  // Each new stream starts by sending every recent order again, at its current status.
  for (let i = 0; i < 3; i++) {
    const reconnected = page.waitForRequest((r) => r.url().endsWith("/api/events"));
    await page.evaluate(() => (window as unknown as { __dropLive: () => void }).__dropLive());
    await reconnected;
    await page.waitForTimeout(1500);
  }

  await expect(page.getByText(DELIVERED)).toBeVisible({ timeout: DELIVERED_WITHIN });
  await page.waitForTimeout(1500);
  await expect(statusLines(page)).toHaveText(ALL_LINES);
});

test("status lines are not repeated after a reload", async ({ page }) => {
  await chatUser(page, "reload");
  await placeOrder(page);
  await expect(page.getByText(PREPARING)).toBeVisible({ timeout: DELIVERED_WITHIN });

  await page.reload();
  await expect(page.getByRole("region", { name: /Order placed/ })).toBeVisible();
  await expect(page.getByText(DELIVERED)).toBeVisible({ timeout: DELIVERED_WITHIN });
  await page.waitForTimeout(1500);
  await expect(statusLines(page)).toHaveText(ALL_LINES);

  await page.reload();
  await expect(page.getByRole("region", { name: /Order placed/ })).toBeVisible();
  await page.waitForTimeout(3000);
  await expect(statusLines(page)).toHaveText(ALL_LINES);
});

test("status lines never carry over to the next user on the same tab", async ({ page }) => {
  await chatUser(page, "user-a");
  await placeOrder(page);
  await expect(statusLines(page).first()).toHaveText(ACCEPTED, { timeout: DELIVERED_WITHIN });
  const restaurant = ((await statusLines(page).first().textContent()) ?? "").replace(/ accepted your order$/, "");
  expect(restaurant).not.toBe("");

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Settings" }).click();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login/);
  // Logout forgets A's record in this tab.
  const left = await page.evaluate(() => Object.keys(sessionStorage).filter((k) => k.startsWith("twiggy.status-lines")));
  expect(left).toEqual([]);

  // B signs up in the same tab: same sessionStorage, new account.
  await chatUser(page, "user-b");
  await page.waitForTimeout(3000);
  await expect(statusLines(page)).toHaveCount(0);
  await expect(page.getByText(restaurant)).toHaveCount(0);
  await expect(page.getByText(DELIVERED)).toHaveCount(0);
});
