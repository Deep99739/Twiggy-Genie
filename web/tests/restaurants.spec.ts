import { type Page, expect, test } from "@playwright/test";
import { orderCount, signUp } from "./support";

// Browsing without Genie: the restaurant list, a menu, and ordering from the cart. The
// same server rules apply as in the chat.

test.describe.configure({ timeout: 120_000 });

const dish = (page: Page, id: string) => page.getByTestId(`dish-${id}`);
const LEMON_RICE = "D0004"; // has peanut

async function lemonRice(page: Page): Promise<string> {
  const { dishes } = await (await page.request.get("/api/v1/restaurants/R001/menu")).json();
  return (dishes as { id: string; name: string }[]).find((d) => d.name.startsWith("Lemon Rice"))?.id ?? LEMON_RICE;
}

test("the list shows open restaurants in the user's city, and search narrows it", async ({ page }) => {
  await signUp(page, "rest-list");
  await page.goto("/chat");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Restaurants" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Restaurants in Bengaluru" })).toBeVisible();
  const list = page.getByRole("list", { name: "Restaurants" });
  await expect(list.getByRole("link", { name: /Chaat Hub 1/ })).toBeVisible();
  const open = await list.getByRole("listitem").count();

  await page.getByRole("switch", { name: "Open now" }).click();
  await expect.poll(() => list.getByRole("listitem").count()).toBeGreaterThan(open);

  await page.getByRole("searchbox", { name: "Search restaurants" }).fill("Chaat Hub");
  await expect(list.getByRole("link", { name: /Sweet Corner/ })).toHaveCount(0);
  await list.getByRole("link", { name: /Chaat Hub 1/ }).click();
  await expect(page).toHaveURL(/\/restaurants\/R001$/);
  await expect(page.getByRole("heading", { level: 1, name: "Chaat Hub 1" })).toBeVisible();
});

test("the cuisine buttons are the city's own, and pressing one narrows the list", async ({ page }) => {
  await signUp(page, "rest-cuisine");
  await page.goto("/restaurants");
  const list = page.getByRole("list", { name: "Restaurants" });
  await expect(list.getByRole("link", { name: /Chaat Hub 1/ })).toBeVisible();
  const all = await list.getByRole("listitem").count();
  const buttons = page.getByRole("group", { name: "Cuisines" });
  // Bengaluru has no seafood restaurant, so there is no button that leads nowhere.
  await expect(buttons.getByRole("button", { name: "Seafood" })).toHaveCount(0);

  const chinese = buttons.getByRole("button", { name: "Chinese" });
  await chinese.click();
  await expect(chinese).toHaveAttribute("aria-pressed", "true");
  await expect(list.getByRole("link", { name: /Chaat Hub 1/ })).toHaveCount(0);
  const found = await list.getByRole("listitem").allInnerTexts();
  expect(found.length).toBeGreaterThan(0);
  for (const text of found) expect(text).toContain("Chinese");

  await chinese.click();
  await expect.poll(() => list.getByRole("listitem").count()).toBe(all);
});

test("a menu names each dish once, with its sizes under it", async ({ page }) => {
  await signUp(page, "rest-grouped");
  await page.goto("/restaurants/R001");
  await expect(page.getByRole("heading", { level: 3, name: /^(Vegetarian )?Mysore Masala Dosa$/ })).toHaveCount(1);
  const { dishes } = await (await page.request.get("/api/v1/restaurants/R001/menu")).json();
  const fitting = (dishes as { id: string; name: string; compatible: boolean }[]).filter((d) => d.compatible);
  await expect(page.getByTestId(/^dish-/)).toHaveCount(fitting.length);
  const large = fitting.find((d) => d.name.endsWith("(Large)"));
  if (!large) throw new Error("R001 has no large dish that fits");
  await expect(dish(page, large.id).getByRole("button", { name: `Add ${large.name}` })).toBeVisible();
  await expect(dish(page, large.id)).toContainText("Large, ");
});

test("a search with no match says what to try", async ({ page }) => {
  await signUp(page, "rest-none");
  await page.goto("/restaurants");
  await page.getByRole("searchbox", { name: "Search restaurants" }).fill("zzqx");
  await expect(page.getByRole("status")).toContainText("No restaurant here matches “zzqx”");
});

test("dishes that do not fit show why and cannot be added", async ({ page }) => {
  await signUp(page, "rest-fit");
  const id = await lemonRice(page);
  await page.goto("/restaurants/R001");
  await expect(dish(page, "D0001")).toBeVisible();
  await expect(dish(page, id)).toHaveCount(0);
  // A dish that fits still lists its allergens.
  const { dishes } = await (await page.request.get("/api/v1/restaurants/R001/menu")).json();
  const listed = (dishes as { id: string; compatible: boolean; allergens: string[] }[]).find((d) => d.compatible && d.allergens.length > 0);
  if (!listed) throw new Error("R001 has no fitting dish with an allergen");
  // Its sizes share them, so they are written once, by the dish's name.
  await expect(page.getByRole("listitem").filter({ has: dish(page, listed.id) })).toContainText(`Contains ${listed.allergens.join(", ").replaceAll("_", " ")}`);

  await page.getByRole("switch", { name: "Only show what I can eat" }).click();
  await expect(dish(page, id)).toContainText(/peanut/i);
  await expect(dish(page, id).getByRole("button")).toHaveCount(0);
});

test("add from a menu, change the quantity, review and order", async ({ page }) => {
  await signUp(page, "rest-order");
  await page.goto("/restaurants/R001");
  await dish(page, "D0001").getByRole("button", { name: "Add Mysore Masala Dosa" }).click();
  await dish(page, "D0001").getByRole("button", { name: "Increase Mysore Masala Dosa" }).click();
  await expect(dish(page, "D0001").getByLabel("Quantity of Mysore Masala Dosa")).toHaveText("2");
  const bar = page.getByRole("region", { name: "Your cart" });
  await expect(bar).toContainText("2 dishes");
  await expect(bar).toContainText("₹686");

  await bar.getByRole("link", { name: "Review order" }).click();
  await expect(page).toHaveURL(/\/chat$/);
  const card = page.getByRole("region", { name: "Confirm your order" });
  await expect(card).toContainText("2 × Mysore Masala Dosa");
  await expect(card).toContainText("₹686");
  expect(await orderCount(page)).toBe(0);

  await card.getByRole("button", { name: "Confirm order" }).click();
  await expect(page).toHaveURL(/\/orders\/ord_/);
  await expect(page.getByRole("group", { name: "Order progress" })).toBeVisible();
  expect(await orderCount(page)).toBe(1);
});

test("the last one removed takes the cart bar away", async ({ page }) => {
  await signUp(page, "rest-remove");
  await page.goto("/restaurants/R001");
  await dish(page, "D0001").getByRole("button", { name: "Add Mysore Masala Dosa" }).click();
  await dish(page, "D0001").getByRole("button", { name: "Decrease Mysore Masala Dosa" }).click();
  await expect(dish(page, "D0001").getByRole("button", { name: "Add Mysore Masala Dosa" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Your cart" })).toHaveCount(0);
});

test("a cart from another restaurant is only replaced after a yes", async ({ page }) => {
  await signUp(page, "rest-conflict");
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: "D0001" } })).status()).toBe(200);
  const lines = async () =>
    ((await (await page.request.get("/api/v1/cart")).json()).cart.lines as { name: string }[]).map((l) => l.name);

  await page.goto("/restaurants/R085");
  const row = page.getByTestId(/^dish-/).filter({ hasText: "Mysore Masala Dosa" }).first();
  await row.getByRole("button", { name: /^Add/ }).click();
  const ask = page.getByRole("alertdialog", { name: "Start a new cart?" });
  await expect(ask).toContainText("Chaat Hub 1");
  await ask.getByRole("button", { name: "Keep my cart" }).click();
  await expect(ask).toHaveCount(0);
  await expect(row.getByRole("button", { name: /^Add/ })).toBeFocused();
  expect((await (await page.request.get("/api/v1/cart")).json()).cart.restaurant.name).toBe("Chaat Hub 1");
  expect(await lines()).toEqual(["Mysore Masala Dosa"]);

  await row.getByRole("button", { name: /^Add/ }).click();
  await ask.getByRole("button", { name: "Start a new cart" }).click();
  await expect(ask).toHaveCount(0);
  await expect(row.getByRole("button", { name: /^Increase/ })).toBeVisible();
  expect((await (await page.request.get("/api/v1/cart")).json()).cart.restaurant.name).toBe("Sweet Corner 85");
});

test("reviewing the cart above the budget still asks a second time", async ({ page }) => {
  await signUp(page, "rest-budget");
  expect((await page.request.patch("/api/v1/profile", { data: { budget: 300 } })).status()).toBe(200);
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: "D0001" } })).status()).toBe(200);
  await page.goto("/chat");
  const cart = page.getByRole("complementary", { name: "Your cart" });
  await cart.getByRole("button", { name: "Review order" }).click();
  await cart.getByRole("button", { name: "Confirm order" }).click();
  await expect(cart).toContainText("above your ₹300 budget");
  expect(await orderCount(page)).toBe(0);
  const place = cart.getByRole("button", { name: "Place order for ₹343" });
  await expect(place).toBeEnabled();
  await place.click();
  await expect(page).toHaveURL(/\/orders\/ord_/);
  expect(await orderCount(page)).toBe(1);
});

test("changing the cart closes a review of the old one", async ({ page }) => {
  await signUp(page, "rest-stale");
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: "D0001" } })).status()).toBe(200);
  await page.goto("/chat");
  const cart = page.getByRole("complementary", { name: "Your cart" });
  await cart.getByRole("button", { name: "Review order" }).click();
  await expect(cart.getByRole("button", { name: "Confirm order" })).toBeVisible();
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: "D0001" } })).status()).toBe(200);
  await expect(cart.getByRole("button", { name: "Confirm order" })).toHaveCount(0);
  await expect(cart.getByLabel("Quantity of Mysore Masala Dosa")).toHaveText("2");
});

test("an unknown restaurant says so", async ({ page }) => {
  await signUp(page, "rest-unknown");
  await page.goto("/restaurants/R999");
  await expect(page.getByRole("heading", { level: 1, name: "Restaurant not found" })).toBeVisible();
  await expect(page.getByRole("link", { name: "See all restaurants" })).toBeVisible();
});

test("adding with the keyboard keeps its place on the dish", async ({ page }) => {
  await signUp(page, "menu-keys");
  await page.goto("/restaurants/R001");
  const row = page.getByTestId("dish-D0001");
  await row.getByRole("button", { name: "Add Mysore Masala Dosa" }).press("Enter");
  const more = row.getByRole("button", { name: "Increase Mysore Masala Dosa" });
  await expect(more).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(row.getByLabel("Quantity of Mysore Masala Dosa")).toHaveText("2");
  await expect(more).toBeFocused();
  const fewer = row.getByRole("button", { name: "Decrease Mysore Masala Dosa" });
  await fewer.press("Enter");
  await expect(row.getByLabel("Quantity of Mysore Masala Dosa")).toHaveText("1");
  await expect(fewer).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(row.getByRole("button", { name: "Add Mysore Masala Dosa" })).toBeFocused();
});

test("a restaurant in another city and an allergy nobody can check are pointed out, on the menu and before ordering", async ({ page }) => {
  await signUp(page, "rest-warn");
  expect((await page.request.patch("/api/v1/profile", { data: { allergens: ["sesame"] } })).status()).toBe(200);
  const far = "R047"; // Coastal Point 47, in Pune
  const menu = await (await page.request.get(`/api/v1/restaurants/${far}/menu`)).json();
  const warnings = (menu.messages as { severity: string; content: string }[]).filter((m) => m.severity === "requires_buyer_review");
  expect(warnings.map((m) => m.content).join(" ")).toMatch(/Pune, \d+ km away.*sesame/);

  await page.goto(`/restaurants/${far}`);
  await expect(page.getByText(`${menu.restaurant.cuisine} in ${menu.restaurant.city}`, { exact: true })).toBeVisible();
  for (const w of warnings) await expect(page.getByText(w.content)).toBeVisible();

  const id = (menu.dishes as { id: string; compatible: boolean }[]).find((d) => d.compatible)?.id;
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: id } })).status()).toBe(200);
  await page.goto("/chat");
  const cart = page.getByRole("complementary", { name: "Your cart" });
  await cart.getByRole("button", { name: "Review order" }).click();
  await expect(cart.getByRole("alert")).toContainText("is in Pune and does not deliver to Bengaluru");

  const near = { dish_id: "D0001", replace_cart: true };
  expect((await page.request.post("/api/v1/cart/items", { data: near })).status()).toBe(200);
  await cart.getByRole("button", { name: "Review order" }).click();
  await expect(page.getByRole("region", { name: "Confirm your order" })).toContainText(/sesame/);
});

test("with no live updates, adding a dish still shows the cart", async ({ page }) => {
  await signUp(page, "rest-nolive");
  await page.route("**/api/events", (route) => route.fulfill({ status: 429, headers: { "retry-after": "60" }, body: "" }));
  await page.goto("/restaurants/R001");
  await dish(page, "D0001").getByRole("button", { name: "Add Mysore Masala Dosa" }).click();
  await expect(page.getByRole("region", { name: "Your cart" })).toContainText("1 dish");
});
