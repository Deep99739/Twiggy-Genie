import { expect, test } from "@playwright/test";
import { PASSWORD, signUp, uniqueEmail } from "./support";

test("Settings leads to connecting an assistant, with the address to paste", async ({ page, context, baseURL }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await signUp(page, "connect");
  await page.goto("/settings");
  await page.getByRole("link", { name: "Manage connections" }).click();
  await expect(page).toHaveURL(/\/connect$/);
  await expect(page.getByRole("heading", { level: 1, name: "Connect your assistant" })).toBeVisible();
  await expect(page.getByLabel("Twiggy's address")).toHaveValue(`${baseURL}/mcp`);
  await page.getByRole("button", { name: "Copy address" }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(`${baseURL}/mcp`);
});

test("setup shows which dishes fit as the choices change", async ({ page }) => {
  await page.goto("/signup");
  await page.getByLabel("Your name").fill("Asha");
  await page.getByLabel("Email").fill(uniqueEmail("fit"));
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();

  const fit = page.getByRole("complementary", { name: "What this changes" });
  const row = (name: string) => fit.getByRole("listitem").filter({ hasText: name });
  await expect(row("Butter Chicken")).toContainText("Fits you");
  await page.getByRole("radio", { name: "Jain" }).check();
  await expect(row("Butter Chicken")).toContainText("Not vegetarian");
  await expect(row("Mysore Masala Dosa")).toContainText("Not Jain friendly");
  await expect(row("Idli Sambar")).toContainText("Fits you");
  await page.getByRole("checkbox", { name: "Dairy" }).check();
  await expect(row("Paneer Butter Masala")).toContainText("Has dairy");
});
