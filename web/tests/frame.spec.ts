import { expect, test } from "@playwright/test";
import { script, signUp } from "./support";

// What surrounds every signed-in page: the top bar, the account menu, the settings sidebar.

test.describe.configure({ timeout: 120_000 });

test("the account menu says who is signed in, closes on Escape, and logs out", async ({ page }) => {
  const email = await signUp(page, "frame-menu");
  await page.goto("/chat");
  const open = page.getByRole("button", { name: "Account: Asha" });
  await open.click();
  await expect(page.getByText(email)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByText(email)).toBeHidden();
  await expect(open).toBeFocused();

  await open.click();
  await page.getByRole("link", { name: "Connect an assistant" }).click();
  await expect(page).toHaveURL(/\/connect$/);
  await expect(page.getByRole("button", { name: "Log out" })).toBeHidden();

  await open.click();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { level: 1, name: "Log in" })).toBeVisible();
});

test("the account menu says so when logging out fails", async ({ page }) => {
  await signUp(page, "frame-stuck");
  await page.goto("/chat");
  await page.route("**/api/auth/logout", (route) => route.abort());
  await page.getByRole("button", { name: "Account: Asha" }).click();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page).toHaveURL(/\/chat$/);
});

test("the top bar shows where orders go, leads to changing it, and keeps up", async ({ page }) => {
  await signUp(page, "frame-where");
  await page.goto("/restaurants");
  const where = page.getByRole("banner").getByRole("link", { name: /Delivering to/ });
  await expect(where).toContainText("12 MG Road");
  await where.click();
  await expect(page).toHaveURL(/\/settings#where$/);
  const line = page.getByLabel("Address line");
  await expect(line).toBeInViewport();
  await line.fill("7 Church Street");
  await page.getByRole("button", { name: "Save profile" }).click();
  await expect(where).toContainText("7 Church Street");
});

test("the settings sidebar goes to each part and says where you are", async ({ page }) => {
  await signUp(page, "frame-side");
  await page.goto("/settings");
  const side = page.getByRole("navigation", { name: "Settings" });
  await side.getByRole("link", { name: "What Genie remembers" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "What Genie remembers" })).toBeInViewport();
  await side.getByRole("link", { name: "Connected assistants" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Connect your assistant" })).toBeVisible();
  await expect(side.getByRole("link", { name: "Connected assistants" })).toHaveAttribute("aria-current", "page");
});

test("Genie's bold words and lists are shown as such, and markup stays text", async ({ page }) => {
  await signUp(page, "frame-bold");
  await page.goto("/chat");
  await script(page, { steps: [{ text: "Two ideas:\n\n* **Idli Sambar**, light\n* Medu Vada <b>now</b>" }] });
  await page.getByRole("textbox", { name: "Message Genie" }).fill("what is good here");
  await page.keyboard.press("Enter");
  const log = page.getByRole("log");
  await expect(log.getByRole("strong").filter({ hasText: "Idli Sambar" })).toBeVisible();
  await expect(log.getByText("Medu Vada <b>now</b>")).toBeVisible();
  await expect(log).not.toContainText("**");
});

test("every dish photo is credited", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "All photo credits" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Photo credits" })).toBeVisible();
  const credits = page.getByRole("main").getByRole("listitem");
  expect(await credits.count()).toBeGreaterThan(40);
  await expect(credits.filter({ hasText: "Masala Dosa" }).first().getByRole("link", { name: /^Original/ })).toHaveAttribute("href", /^https:/);
});
