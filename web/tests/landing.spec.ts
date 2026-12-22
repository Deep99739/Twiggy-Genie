import { expect, test } from "@playwright/test";
import { ORDER, PASSWORD, script, signUp, uniqueEmail } from "./support";

// The public home page: its own controls, and the request typed there reaching the chat
// after signing in.

test("a visitor can pick a plate and try the rules", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Order food by asking" })).toBeVisible();
  await expect(page.getByText("no real food is delivered")).toBeVisible();
  // The page's own styles must win over the resets, whatever order the build puts them in.
  const headline = page.getByRole("heading", { level: 1 });
  expect(await headline.evaluate((h) => parseFloat(getComputedStyle(h).fontSize))).toBeGreaterThan(50);

  await page.getByRole("button", { name: "Show Gulab Jamun" }).click();
  await expect(page.getByRole("button", { name: "Show Gulab Jamun" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("₹100 in Pune")).toBeVisible();
  await expect(page.getByRole("heading", { level: 3, name: /Gulab Jamun/ })).toContainText("₹100");

  const rules = page.getByRole("group", { name: "Rules" });
  await expect(rules.getByRole("button", { name: "Vegetarian" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("5 of these can be ordered.")).toBeVisible();
  await rules.getByRole("button", { name: "No dairy" }).click();
  await expect(page.getByText("3 of these can be ordered.")).toBeVisible();
  await expect(page.getByRole("listitem").filter({ hasText: "Gulab Jamun" })).toContainText("Has dairy");
});

test("plates change on their own until paused, and never with reduced motion", async ({ page }) => {
  await page.clock.install();
  await page.goto("/");
  const first = page.getByRole("button", { name: "Show Hyderabadi Chicken Biryani" });
  await expect(first).toHaveAttribute("aria-pressed", "true");
  await page.clock.runFor(5100);
  await expect(page.getByRole("button", { name: "Show Mysore Masala Dosa" })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Pause motion" }).click();
  await page.clock.runFor(20_000);
  await expect(page.getByRole("button", { name: "Show Mysore Masala Dosa" })).toHaveAttribute("aria-pressed", "true");

  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.reload();
  await expect(page.getByRole("button", { name: "Play motion" })).toBeVisible();
  await page.clock.runFor(20_000);
  await expect(first).toHaveAttribute("aria-pressed", "true");
});

test("a request typed on the home page is sent once, after signing up", async ({ page }) => {
  await script(page, { intent: ORDER, steps: [{ text: "Here are a few dosas." }] });
  await page.goto("/");
  await page.getByRole("textbox", { name: "What do you feel like eating?" }).fill("a crisp dosa under ₹300");
  await page.getByRole("button", { name: "Find food" }).click();

  await expect(page).toHaveURL(/\/login$/);
  await page.getByRole("link", { name: "Create an account" }).click();
  await page.getByLabel("Your name").fill("Asha Rao");
  await page.getByLabel("Email").fill(uniqueEmail("ask"));
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("radio", { name: "Vegetarian", exact: true }).check();
  await page.getByRole("button", { name: "Save and start ordering" }).click();

  await expect(page).toHaveURL(/\/chat$/);
  await expect(page.getByTestId("user-message")).toHaveText(["a crisp dosa under ₹300"]);
  await expect(page.getByText("Here are a few dosas.")).toBeVisible();
  await page.reload();
  await expect(page.getByText("Here are a few dosas.")).toBeVisible();
  await expect(page.getByTestId("user-message")).toHaveCount(1);
});

test("signed in, the home page opens Twiggy", async ({ page }) => {
  await signUp(page, "home-in");
  await page.goto("/");
  await page.getByRole("link", { name: "Open Twiggy" }).click();
  await expect(page).toHaveURL(/\/chat$/);
});

test("an address that is not a page says so", async ({ page }) => {
  await page.goto("/no-such-page");
  await expect(page.getByRole("heading", { name: "This page isn't here" })).toBeVisible();
  await page.getByRole("link", { name: "Go to the home page" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Order food by asking" })).toBeVisible();
});

test("no page is wider than the screen", async ({ page }) => {
  await signUp(page, "width");
  for (const width of [320, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 800 });
    for (const path of ["/", "/chat", "/restaurants", "/restaurants/R001", "/orders", "/settings", "/connect", "/safety"]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 })).toBeAttached();
      const over = await page.evaluate(() => {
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
      expect(over, `${path} at ${width}px`).toEqual([]);
    }
  }
});
