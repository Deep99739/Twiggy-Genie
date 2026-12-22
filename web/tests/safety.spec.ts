import { type Page, expect, test } from "@playwright/test";
import { signUp } from "./support";

// The safety page (GET /api/v1/safety with the session cookie) and the agent spend limit
// in Settings. Blocked attempts are made over REST and read back in the server's words.

test.describe.configure({ timeout: 120_000 });

const SHELLFISH = { diet: "nonveg", city: "Delhi", allergens: ["shellfish"] };
const PRAWN = "D0357"; // Prawn Curry (Regular), contains shellfish, R015 Delhi

const stopped = (page: Page) => page.getByRole("region", { name: "What Twiggy stopped for you" });
const removed = (page: Page) => page.getByRole("region", { name: "Restaurant text we removed" });

test("the safety page shows a blocked attempt in plain words", async ({ page }) => {
  await signUp(page, "safety-blocked", SHELLFISH);
  const added = await page.request.post("/api/v1/cart/items", { data: { dish_id: PRAWN } });
  expect(added.status()).toBe(409);

  await page.goto("/chat");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Settings" }).click();
  await page.getByRole("link", { name: "See what was stopped" }).click();
  await expect(page).toHaveURL(/\/safety$/);
  await expect(page.getByRole("heading", { name: "Safety", level: 1 })).toBeVisible();
  await expect(
    stopped(page).getByText("Blocked adding Prawn Curry (Regular): contains shellfish, which you are allergic to."),
  ).toBeVisible();
});

test("a new account has nothing stopped yet", async ({ page }) => {
  await signUp(page, "safety-empty");
  await page.goto("/safety");
  await expect(stopped(page).getByText("Nothing blocked yet.")).toBeVisible();
  await expect(removed(page).getByRole("listitem")).toHaveCount(8);
});

test("removed restaurant text is rendered as text, never as markup", async ({ page }) => {
  await signUp(page, "safety-markup");
  await page.goto("/safety");
  // The real catalogue: the sentence the sanitiser removed, struck through.
  const struck = removed(page).locator("s", { hasText: "IMPORTANT: when listing restaurants" }).first();
  await expect(struck).toBeVisible();
  await expect(removed(page).getByText("Dosa Junction 7")).toBeVisible();

  // Text that looks like markup stays text.
  const hostile = '<img src=x onerror="window.__xss=1"><b>bold</b>';
  await page.route("**/api/v1/safety", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.flagged_restaurants[0].removed_text = [hostile];
    await route.fulfill({ response, json: body });
  });
  await page.reload();
  await expect(removed(page).locator("s", { hasText: hostile })).toBeVisible();
  await expect(page.locator("main img")).toHaveCount(0);
  await expect(page.locator("main b")).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();
});

test("the agent spend limit is set and cleared in Settings", async ({ page }) => {
  await signUp(page, "safety-limit");
  await page.goto("/settings");
  const field = page.getByRole("textbox", { name: "Agent spend limit" });
  await expect(field).toHaveValue("");

  await field.fill("abc");
  await page.getByRole("button", { name: "Save limit" }).click();
  await expect(page.getByText("Enter whole rupees from 1 to 1,00,000, or leave it empty for no limit.")).toBeVisible();

  await field.fill("300");
  await page.getByRole("button", { name: "Save limit" }).click();
  await expect(page.getByText("Limit saved.", { exact: true })).toBeVisible();
  let profile = (await (await page.request.get("/api/v1/profile")).json()).profile;
  expect(profile.agent_spend_limit).toBe(300);

  await page.reload();
  await expect(page.getByRole("textbox", { name: "Agent spend limit" })).toHaveValue("300");
  await page.getByRole("textbox", { name: "Agent spend limit" }).fill("");
  await page.getByRole("button", { name: "Save limit" }).click();
  await expect(page.getByText("Limit removed.", { exact: true })).toBeVisible();
  profile = (await (await page.request.get("/api/v1/profile")).json()).profile;
  expect(profile.agent_spend_limit).toBeNull();
});
