import { type Page, expect } from "@playwright/test";

// Helpers shared by the newer UI specs: accounts made over REST, scripted model turns
// (the x-genie-mock header, honoured only because the UI test server runs with
// ALLOW_MOCK_MODELS=1), and the chat composer.

export const PASSWORD = "correct horse battery";

export const ORDER = { kind: "order", has_target: true, has_constraints: false, refers_to_previous: false };

export interface Mock {
  intent?: Record<string, unknown>;
  steps?: Record<string, unknown>[];
}

export interface ProfileSetup {
  diet: string;
  city: string;
  allergens: string[];
}

const VEG_BENGALURU: ProfileSetup = { diet: "veg", city: "Bengaluru", allergens: ["peanut"] };

export function uniqueEmail(tag: string): string {
  const salt = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  return `ui-${tag}-${salt}@example.com`;
}

/** A signed-in user who has not said what they eat yet; returns the email. Sign-ups are
 * limited per IP and minute, so this may wait out the window. */
export async function createAccount(page: Page, tag: string): Promise<string> {
  const email = uniqueEmail(tag);
  for (let attempt = 0; ; attempt++) {
    const r = await page.request.post("/api/auth/signup", { data: { email, password: PASSWORD, name: "Asha" } });
    if (r.status() === 429 && attempt < 5) {
      await new Promise((done) => setTimeout(done, Number(r.headers()["retry-after"] ?? "5") * 1000));
      continue;
    }
    expect(r.status(), await r.text()).toBe(200);
    return email;
  }
}

/** Press "Create account" on the filled-in form, again in the next minute if the limit says so. */
export async function submitSignUp(page: Page): Promise<void> {
  await expect(async () => {
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page).not.toHaveURL(/\/signup/, { timeout: 3000 });
  }).toPass({ intervals: [10_000], timeout: 90_000 });
}

/** A signed-in, onboarded user with a default address in their city; returns the email. */
export async function signUp(page: Page, tag: string, profile: ProfileSetup = VEG_BENGALURU): Promise<string> {
  const email = await createAccount(page, tag);
  const saved = await page.request.patch("/api/v1/profile", { data: profile });
  expect(saved.status(), await saved.text()).toBe(200);
  const address = await page.request.post("/api/v1/addresses", {
    data: { label: "Home", line: "12 MG Road", city: profile.city, make_default: true },
  });
  expect(address.status(), await address.text()).toBe(200);
  return email;
}

/** Script the models for the turns that follow. */
export async function script(page: Page, mock: Mock): Promise<void> {
  const header = Buffer.from(JSON.stringify(mock)).toString("base64");
  await page.setExtraHTTPHeaders({ "x-genie-mock": header });
}

/** Add one Mysore Masala Dosa (or `quantity`), then preview: a confirm card. */
export function previewSteps(quantity = 1): Record<string, unknown>[] {
  const add: Record<string, unknown> = { dish_id: "D0001" };
  if (quantity !== 1) add.quantity = quantity;
  return [
    { tool_calls: [{ name: "add_to_cart", args: add }] },
    { tool_calls: [{ name: "preview_order", args: {} }] },
    { text: "Here is your order." },
  ];
}

export const composer = (page: Page) => page.getByRole("textbox", { name: "Message Genie" });

export async function orderCount(page: Page): Promise<number> {
  const r = await page.request.get("/api/v1/orders");
  expect(r.status()).toBe(200);
  return (await r.json()).orders.length;
}

/** Order one Mysore Masala Dosa over REST. */
export async function orderDosa(page: Page): Promise<void> {
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: "D0001" } })).status()).toBe(200);
  const preview = await page.request.post("/api/v1/orders/preview", { data: {} });
  expect(preview.status(), await preview.text()).toBe(200);
  const { confirmation_id } = await preview.json();
  const placed = await page.request.post("/api/v1/orders", { data: { confirmation_id } });
  expect(placed.status(), await placed.text()).toBe(200);
}

/** Elements that stick out past the right edge of the screen. */
export async function tooWide(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const wide = [...document.querySelectorAll("body *")].filter((el) => {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.right <= innerWidth + 1) return false;
      for (let p = el.parentElement; p; p = p.parentElement) {
        if (p !== document.body && p !== document.documentElement && getComputedStyle(p).overflowX !== "visible") return false;
      }
      return true;
    });
    return wide.map((el) => `${el.tagName}.${el.className}`).slice(0, 3);
  });
}
