import { type Page, expect, test } from "@playwright/test";

// Memory of past orders against the real server with scripted models. Each test makes a
// veg, peanut-allergic Bengaluru user who has ordered one Mysore Masala Dosa (₹343, Chaat
// Hub 1) twice over REST, which makes it their usual. Orders are checked over REST.

const PASSWORD = "correct horse battery";

test.describe.configure({ timeout: 120_000 });

const REORDER = { kind: "reorder", has_target: false, has_constraints: false, refers_to_previous: true };
const CHIP = "Your usual from Chaat Hub 1 · ₹343";

function uniqueEmail(tag: string): string {
  const salt = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  return `ui-memory-${tag}-${salt}@example.com`;
}

async function signUp(page: Page, tag: string): Promise<void> {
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
}

async function orderDosa(page: Page): Promise<void> {
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: "D0001" } })).status()).toBe(200);
  const preview = await page.request.post("/api/v1/orders/preview", { data: {} });
  expect(preview.status(), await preview.text()).toBe(200);
  const { confirmation_id } = await preview.json();
  const placed = await page.request.post("/api/v1/orders", { data: { confirmation_id } });
  expect(placed.status(), await placed.text()).toBe(200);
}

/** A user whose usual is one Mysore Masala Dosa; returns the usual's order id. */
async function userWithAUsual(page: Page, tag: string): Promise<string> {
  await signUp(page, tag);
  await orderDosa(page);
  await orderDosa(page);
  const r = await page.request.get("/api/v1/orders");
  const usual = (await r.json()).usual;
  expect(usual?.times_ordered).toBe(2);
  return usual.order_id as string;
}

async function orders(page: Page): Promise<{ lines: { dish_id: string; quantity: number }[] }[]> {
  const r = await page.request.get("/api/v1/orders");
  expect(r.status()).toBe(200);
  return (await r.json()).orders;
}

const usualChip = (page: Page) => page.getByRole("group", { name: "Ways to start" }).getByRole("button", { name: CHIP });

test("usual chip → preview → Confirm places the same basket", async ({ page }) => {
  const orderId = await userWithAUsual(page, "chip");
  const mock = {
    intent: REORDER,
    steps: [
      { tool_calls: [{ name: "reorder", args: { order_id: orderId } }] },
      { tool_calls: [{ name: "preview_order", args: {} }] },
      { text: "Your usual is ready to confirm." },
    ],
  };
  await page.setExtraHTTPHeaders({ "x-genie-mock": Buffer.from(JSON.stringify(mock)).toString("base64") });
  await page.goto("/chat");

  await usualChip(page).click();
  await expect(page.getByTestId("user-message").last()).toHaveText("my usual from Chaat Hub 1");
  await expect(page.getByRole("region", { name: "Confirm your order" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Your usual is ready to confirm.")).toBeVisible();
  // The chips belong to an empty chat only.
  await expect(page.getByRole("group", { name: "Ways to start" })).toHaveCount(0);
  expect(await orders(page)).toHaveLength(2); // nothing ordered before Confirm

  await page.getByRole("button", { name: "Confirm order" }).click();
  await expect(page.getByRole("region", { name: "Order placed" })).toBeVisible({ timeout: 30_000 });
  const placed = await orders(page);
  expect(placed).toHaveLength(3);
  expect(placed[0]?.lines.map((l) => [l.dish_id, l.quantity])).toEqual([["D0001", 1]]);
});

test("turning memory off removes the chip", async ({ page }) => {
  await userWithAUsual(page, "off");
  await page.goto("/chat");
  await expect(usualChip(page)).toBeVisible();

  await page.goto("/settings");
  const section = page.getByRole("region", { name: "What Genie remembers" });
  await expect(section.getByText("Mysore Masala Dosa")).toBeVisible();
  const memory = section.getByRole("switch", { name: "Remember my usual order" });
  await expect(memory).toBeChecked();
  await memory.click();
  await expect(memory).not.toBeChecked();
  await expect(section.getByText("Memory is off.")).toBeVisible();

  await page.goto("/chat");
  await expect(page.getByRole("heading", { name: "Chat with Genie" })).toBeVisible();
  await expect(page.getByText(/Try “a light veg dinner/)).toBeVisible();
  await expect(page.getByRole("button", { name: CHIP })).toHaveCount(0);

  // On again: the usual comes back.
  await page.goto("/settings");
  await page.getByRole("switch", { name: "Remember my usual order" }).click();
  await expect(page.getByRole("switch", { name: "Remember my usual order" })).toBeChecked();
  await page.goto("/chat");
  await expect(usualChip(page)).toBeVisible();
});
