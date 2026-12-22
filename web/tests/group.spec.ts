import { type Browser, type BrowserContext, type Page, expect, test } from "@playwright/test";
import { ORDER, composer, orderCount, script, signUp } from "./support";

// Group orders: the host starts one from the chat (a scripted model turn), guests join from
// the share link in their own browser contexts with no Twiggy account, and the host locks,
// reviews and places it. Guest text (names) is only ever shown as plain text.

test.describe.configure({ timeout: 120_000 });

const DOSA = "D0001"; // Mysore Masala Dosa, veg, ₹343
const CHICKEN = "D0002"; // Chettinad Chicken, non-veg
const LEMON_RICE = "D0010"; // Lemon Rice (Regular), veg, peanut, ₹228
const LOCK_TEXT = "lock the group order and show me the total";

const groupCard = (page: Page) => page.getByRole("region", { name: "Group order" });
const dishRow = (page: Page, id: string) => page.getByTestId(`dish-${id}`);

/** Type a message, press Enter and wait for the turn to finish. */
async function send(page: Page, text: string): Promise<void> {
  await composer(page).fill(text);
  await composer(page).press("Enter");
  await expect(page.getByTestId("user-message").last()).toHaveText(text);
  await expect(composer(page)).toBeEnabled({ timeout: 30_000 });
}

/** A signed-in host on /chat who has started a group order at Chaat Hub 1; returns the link. */
async function startGroup(page: Page, tag: string): Promise<string> {
  await signUp(page, tag);
  await page.goto("/chat");
  await expect(page.getByRole("heading", { name: "Chat with Genie" })).toBeVisible();
  await script(page, {
    intent: ORDER,
    steps: [
      { tool_calls: [{ name: "start_group_order", args: { restaurant_id: "R001" } }] },
      { text: "Share the link with your friends." },
    ],
  });
  await send(page, "start a group order from Chaat Hub 1");
  const link = groupCard(page).getByRole("textbox", { name: "Share link" });
  await expect(link).toHaveValue(/\/g\/[A-Z0-9]{16}$/);
  return link.inputValue();
}

function codeOf(link: string): string {
  return link.slice(link.lastIndexOf("/") + 1);
}

/** A fresh browser context (no Twiggy account) on the share link. */
async function guestPage(browser: Browser, link: string): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(new URL(link).pathname);
  await expect(page.getByRole("heading", { name: "Join the group order" })).toBeVisible();
  return { context, page };
}

async function join(page: Page, name: string, diet = "Non-vegetarian", allergies: string[] = []): Promise<void> {
  await page.getByRole("textbox", { name: "Your name" }).fill(name);
  await page.getByRole("combobox", { name: "Your diet" }).selectOption({ label: diet });
  for (const a of allergies) await page.getByRole("checkbox", { name: a }).check();
  await page.getByRole("button", { name: "Join" }).click();
}

async function addDosas(page: Page, count: number): Promise<void> {
  const add = dishRow(page, DOSA).getByRole("button", { name: "Add Mysore Masala Dosa" });
  for (let i = 1; i <= count; i++) {
    await add.click();
    await expect(page.getByRole("region", { name: "Your dishes" })).toContainText(`${i} × Mysore Masala Dosa`);
  }
}

test("two guests join from the link, add items, and the host sees them live", async ({ page, browser }) => {
  const link = await startGroup(page, "group-live");
  await expect(groupCard(page)).toContainText("Chaat Hub 1");

  const ravi = await guestPage(browser, link);
  const asha = await guestPage(browser, link);
  try {
    await join(ravi.page, "Ravi");
    await expect(ravi.page.getByRole("heading", { name: "Group order at Chaat Hub 1" })).toBeVisible();
    await join(asha.page, "Asha", "Vegetarian");
    await expect(asha.page.getByRole("heading", { name: "Group order at Chaat Hub 1" })).toBeVisible();

    // A guest is told how long a dish cooks, not when it arrives.
    await expect(dishRow(ravi.page, DOSA)).toContainText(/\d+ min to cook/);
    await addDosas(ravi.page, 2);
    await dishRow(asha.page, DOSA).getByRole("button", { name: "Add Mysore Masala Dosa" }).click();
    await expect(asha.page.getByRole("region", { name: "Your dishes" })).toContainText("1 × Mysore Masala Dosa");

    // The host's card follows the roster without a reload.
    const roster = groupCard(page).getByRole("list", { name: "Who's in" });
    await expect(roster.getByRole("listitem").filter({ hasText: "Ravi" })).toContainText("₹686", { timeout: 10_000 });
    await expect(roster.getByRole("listitem").filter({ hasText: "Asha" })).toContainText("₹343", { timeout: 10_000 });
    // So does each guest's own page, every few seconds.
    const guestRoster = ravi.page.getByRole("list", { name: "Who's in" });
    await expect(guestRoster.getByRole("listitem").filter({ hasText: "Asha" })).toContainText("₹343", {
      timeout: 10_000,
    });
    await expect(guestRoster.getByRole("listitem").filter({ hasText: "Ravi" })).toContainText("(you)");
    // A guest never sees the host's address.
    await expect(ravi.page.getByText("12 MG Road")).toHaveCount(0);
  } finally {
    await ravi.context.close();
    await asha.context.close();
  }
});

test("host locks, reviews the split by person, confirms twice above ₹2,000, and the order is placed", async ({
  page,
  browser,
}) => {
  const link = await startGroup(page, "group-lock");
  const ravi = await guestPage(browser, link);
  const asha = await guestPage(browser, link);
  try {
    await join(ravi.page, "Ravi");
    await join(asha.page, "Asha", "Vegetarian");
    await addDosas(ravi.page, 4); // ₹1,372
    // Lemon Rice has peanut: fine for Ravi, but the host is allergic, so the host is warned.
    await dishRow(ravi.page, LEMON_RICE).getByRole("button", { name: "Add Lemon Rice (Regular)" }).click();
    await expect(ravi.page.getByRole("region", { name: "Your dishes" })).toContainText("1 × Lemon Rice (Regular)");
    await addDosas(asha.page, 3); // ₹1,029: ₹2,629 in all
  } finally {
    await ravi.context.close();
    await asha.context.close();
  }
  const roster = groupCard(page).getByRole("list", { name: "Who's in" });
  await expect(roster.getByRole("listitem").filter({ hasText: "Asha" })).toContainText("₹1,029", { timeout: 10_000 });

  await script(page, {
    intent: ORDER,
    steps: [
      { tool_calls: [{ name: "lock_group_order", args: {} }] },
      { tool_calls: [{ name: "preview_order", args: {} }] },
      { text: "Here is the group order." },
    ],
  });
  await groupCard(page).getByRole("button", { name: "Lock and review" }).click();
  await expect(page.getByTestId("user-message").last()).toHaveText(LOCK_TEXT);
  await expect(composer(page)).toBeEnabled({ timeout: 30_000 });

  const card = page.getByRole("region", { name: "Confirm your order" });
  await expect(card).toBeVisible();
  await expect(card).toContainText("for Ravi");
  await expect(card).toContainText("for Asha");
  const split = card.getByRole("list", { name: "Split by person" });
  await expect(split.getByRole("listitem").filter({ hasText: "Ravi" })).toContainText("₹1,600");
  await expect(split.getByRole("listitem").filter({ hasText: "Asha" })).toContainText("₹1,029");
  // The server's warning, in its own words, at lock and on the card.
  await expect(card.getByRole("alert")).toContainText("Lemon Rice (Regular) is for a group member");
  await expect(card.getByRole("alert")).toContainText("does not fit your own profile");
  await expect(card.getByRole("alert")).not.toContainText("Ravi");
  await expect(page.getByRole("alert").filter({ hasText: "Lemon Rice" })).toHaveCount(2); // lock, then preview
  // The live cart panel labels the group lines too.
  await expect(page.getByRole("complementary", { name: "Your cart" })).toContainText("for Ravi");

  expect(await orderCount(page)).toBe(0);
  await card.getByRole("button", { name: "Confirm order" }).click();
  await expect(card).toContainText(/above ₹2,000/);
  expect(await orderCount(page)).toBe(0);
  const place = card.getByRole("button", { name: /^Place order for ₹/ });
  await expect(place).toBeEnabled(); // the second step is held back for a moment
  await place.click();
  await expect(page.getByRole("region", { name: "Order placed" })).toBeVisible();
  expect(await orderCount(page)).toBe(1);
});

test("a guest sees which dishes do not fit their diet and cannot add them", async ({ page, browser }) => {
  const link = await startGroup(page, "group-diet");
  const guest = await guestPage(browser, link);
  try {
    await join(guest.page, "Meera", "Vegetarian", ["Peanuts"]);
    await expect(guest.page.getByRole("heading", { name: "Group order at Chaat Hub 1" })).toBeVisible();

    const menu = await guest.context.request.get(`/api/groups/${codeOf(link)}/menu`);
    expect(menu.status()).toBe(200);
    const dishes: { id: string; compatible: boolean; blocked_reasons: { detail: string }[] }[] = (await menu.json())
      .dishes;
    const chicken = dishes.find((d) => d.id === CHICKEN);
    expect(chicken?.compatible).toBe(false);

    const row = dishRow(guest.page, CHICKEN);
    await expect(row).toContainText("Not for you");
    await expect(row).toContainText(chicken?.blocked_reasons[0]?.detail ?? "missing");
    await expect(row.getByRole("button")).toHaveCount(0);
    await expect(dishRow(guest.page, LEMON_RICE).getByRole("button")).toHaveCount(0); // peanut
    await expect(dishRow(guest.page, DOSA).getByRole("button", { name: "Add Mysore Masala Dosa" })).toBeEnabled();

    // The server refuses it too, whatever the page shows.
    const forced = await guest.context.request.post(`/api/groups/${codeOf(link)}/items`, {
      data: { dish_id: CHICKEN, quantity: 1 },
    });
    expect(forced.ok()).toBe(false);
    await guest.page.reload();
    await expect(guest.page.getByRole("region", { name: "Your dishes" })).not.toContainText("Chettinad Chicken");
  } finally {
    await guest.context.close();
  }
});

test("a name with markup is refused, and allowed names show as plain text", async ({ page, browser }) => {
  const link = await startGroup(page, "group-name");
  const guest = await guestPage(browser, link);
  try {
    await join(guest.page, "<b>x</b>");
    await expect(guest.page.getByRole("alert")).toBeVisible();
    await expect(guest.page.getByRole("heading", { name: "Join the group order" })).toBeVisible();
    await expect(guest.page.locator("b")).toHaveCount(0);

    const name = "Anne-Marie D'Souza";
    await join(guest.page, name);
    await expect(guest.page.getByRole("heading", { name: "Group order at Chaat Hub 1" })).toBeVisible();
    const own = guest.page.getByTestId("member-name").filter({ hasText: "Anne-Marie" });
    await expect(own).toHaveText(name);
    expect(await own.evaluate((el) => el.children.length)).toBe(0);
  } finally {
    await guest.context.close();
  }
  const onHost = groupCard(page).getByTestId("member-name").filter({ hasText: "Anne-Marie" });
  await expect(onHost).toHaveText("Anne-Marie D'Souza", { timeout: 10_000 });
  expect(await onHost.evaluate((el) => el.children.length)).toBe(0);
});
