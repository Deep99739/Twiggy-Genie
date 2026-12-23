import { type Page, expect, test } from "@playwright/test";
import { orderDosa, signUp } from "./support";

// One order's own page: live steps with their times, cancelling, and orders that are not there.

test.describe.configure({ timeout: 120_000 });

async function openOrder(page: Page): Promise<string> {
  await orderDosa(page);
  await page.goto("/orders");
  await page.getByRole("link", { name: /Mysore Masala Dosa/ }).click();
  await expect(page).toHaveURL(/\/orders\/ord_/);
  return new URL(page.url()).pathname.split("/").pop() ?? "";
}

test("follows an order until it is delivered", async ({ page }) => {
  await signUp(page, "page-track");
  await openOrder(page);
  const steps = page.getByRole("group", { name: "Order progress" });
  await expect(steps.getByRole("listitem", { name: "Placed, reached" })).toContainText(/\d{1,2}:\d{2}/);
  await expect(page.getByRole("complementary", { name: "Order summary" })).toContainText("₹343");
  await expect(page.getByRole("complementary", { name: "Order summary" })).toContainText("You placed this on Twiggy.");
  await expect(steps.getByRole("listitem", { name: "Delivered, reached" })).toBeVisible({ timeout: 90_000 });
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Your order was delivered");
  await expect(page.getByRole("button", { name: "Cancel order" })).toHaveCount(0);
});

test("cancelling asks first", async ({ page }) => {
  await signUp(page, "page-cancel");
  const id = await openOrder(page);
  await page.getByRole("button", { name: "Cancel order" }).click();
  await page.getByRole("button", { name: "Yes, cancel" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Your order was cancelled");
  const { order } = await (await page.request.get(`/api/v1/orders/${id}`)).json();
  expect(order.status).toBe("CANCELLED");
});

test("an unknown order, or somebody else's, is not shown", async ({ page, browser }) => {
  await signUp(page, "page-mine");
  const id = await openOrder(page);
  await page.goto("/orders/ord_nope");
  await expect(page.getByRole("heading", { level: 1, name: "Order not found" })).toBeVisible();

  const other = await browser.newContext();
  try {
    const theirs = await other.newPage();
    await signUp(theirs, "page-theirs");
    await theirs.goto(`/orders/${id}`);
    await expect(theirs.getByRole("heading", { level: 1, name: "Order not found" })).toBeVisible();
    await expect(theirs.getByText("Mysore Masala Dosa")).toHaveCount(0);
  } finally {
    await other.close();
  }
});

test("a chat order links to its page", async ({ page }) => {
  await signUp(page, "page-link");
  await orderDosa(page);
  await page.goto("/chat");
  await page.getByRole("complementary", { name: "Your cart" }).getByRole("link", { name: /Chaat Hub 1/ }).click();
  await expect(page).toHaveURL(/\/orders\/ord_/);
});
