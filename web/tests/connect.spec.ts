import { expect, test } from "@playwright/test";
import { createAccount, signUp } from "./support";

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
  await createAccount(page, "fit");
  await page.goto("/onboarding");

  const fit = page.getByRole("complementary", { name: "What this changes" });
  const row = (name: string) => fit.getByRole("listitem").filter({ hasText: name });
  // Nothing is said to fit before there is a diet to fit.
  await expect(row("Butter Chicken")).toBeVisible();
  await expect(fit.getByText("Fits you")).toHaveCount(0);
  await page.getByRole("radio", { name: "Non-vegetarian" }).check();
  await expect(row("Butter Chicken")).toContainText("Fits you");
  await page.getByRole("radio", { name: "Jain" }).check();
  await expect(row("Butter Chicken")).toContainText("Not vegetarian");
  await expect(row("Mysore Masala Dosa")).toContainText("Not Jain friendly");
  await expect(row("Idli Sambar")).toContainText("Fits you");
  await page.getByRole("checkbox", { name: "Dairy" }).check();
  await expect(row("Paneer Butter Masala")).toContainText("Has dairy");
});

test("a token can be made that cannot place orders", async ({ page }) => {
  await signUp(page, "token-reader");
  await page.goto("/connect");
  const canOrder = page.getByRole("checkbox", { name: "Can place orders" });
  await expect(canOrder).toBeChecked();
  await page.getByLabel("Token name").fill("Reader");
  await canOrder.uncheck();
  await page.getByRole("button", { name: "Create token" }).click();
  await expect(page.getByLabel("New token", { exact: true })).toHaveValue(/^twg_/);
  const token = await page.getByLabel("New token", { exact: true }).inputValue();
  await expect(canOrder).toBeChecked(); // back to the default for the next one

  await page.getByLabel("Token name").fill("Laptop");
  await page.getByRole("button", { name: "Create token" }).click();
  const list = page.getByRole("region", { name: "Your tokens" });
  await expect(list.getByRole("listitem").filter({ hasText: "Reader" })).toContainText("Can't place orders.");
  await expect(list.getByRole("listitem").filter({ hasText: "Laptop" })).toBeVisible();
  await expect(list.getByRole("listitem").filter({ hasText: "Laptop" })).not.toContainText("Can't place orders.");

  const refused = await page.request.post("/api/v1/orders", {
    headers: { authorization: `Bearer ${token}` },
    data: { confirmation_id: "cnf_any" },
  });
  expect((await refused.json()).error.code).toBe("token_cannot_order");
});
