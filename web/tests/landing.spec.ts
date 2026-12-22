import { type Locator, type Page, expect, test } from "@playwright/test";
import {
  ORDER,
  PASSWORD,
  composer,
  createAccount,
  orderDosa,
  previewSteps,
  script,
  signUp,
  submitSignUp,
  tooWide,
  uniqueEmail,
} from "./support";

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
  await expect(page.getByText("Contains dairy and gluten")).toBeVisible();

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
  // Its request is typed out in the box, as an example: the box itself stays empty. The
  // typing starts once the photo has loaded, which the clock here does not hurry.
  await expect(page.locator(".home-example")).toContainText("Ch");
  await page.clock.runFor(3000);
  await expect(page.getByText("Chicken biryani under ₹250").first()).toBeVisible();
  await expect(page.getByRole("textbox", { name: "What do you feel like eating?" })).toHaveValue("");
  await page.clock.runFor(3500);
  await expect(page.getByRole("button", { name: "Show Mysore Masala Dosa" })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Pause motion" }).click();
  await page.clock.runFor(20_000);
  await expect(page.getByRole("button", { name: "Show Mysore Masala Dosa" })).toHaveAttribute("aria-pressed", "true");

  // Playing goes on to the next, until somebody uses the box.
  await page.getByRole("button", { name: "Play motion" }).click();
  await page.getByRole("textbox", { name: "What do you feel like eating?" }).focus();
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
  await submitSignUp(page);
  await page.getByRole("radio", { name: "Vegetarian", exact: true }).check();
  await page.getByRole("button", { name: "Save and start ordering" }).click();

  await expect(page).toHaveURL(/\/chat$/);
  await expect(page.getByTestId("user-message")).toHaveText(["a crisp dosa under ₹300"]);
  await expect(page.getByText("Here are a few dosas.")).toBeVisible();
  await page.reload();
  await expect(page.getByText("Here are a few dosas.")).toBeVisible();
  await expect(page.getByTestId("user-message")).toHaveCount(1);
});

test("an empty request asks for words instead of sending the plate on show", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Find food" }).click();
  await expect(page.getByRole("textbox", { name: "What do you feel like eating?" })).toBeFocused();
  await expect(page).toHaveURL(/\/$/);
});

test("signed in, the home page opens Twiggy", async ({ page }) => {
  await signUp(page, "home-in");
  await page.goto("/");
  await page.getByRole("link", { name: "Open Twiggy" }).click();
  await expect(page).toHaveURL(/\/chat$/);
});

test("the home page shows who is signed in, and logging out there brings back Log in", async ({ page }) => {
  const email = await signUp(page, "home-out");
  for (const width of [320, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    await page.goto("/");
    await expect(page.getByRole("button", { name: "Account: Asha" })).toBeInViewport({ ratio: 1 });
    await expect(page.getByRole("link", { name: "Open Twiggy" })).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  }
  await page.getByRole("button", { name: "Account: Asha" }).click();
  await expect(page.getByText(email)).toBeVisible();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("button", { name: "Account: Asha" })).toHaveCount(0);
  await page.getByRole("banner").getByRole("link", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/login$/);
});

test("an address that is not a page says so", async ({ page }) => {
  await page.goto("/no-such-page");
  await expect(page.getByRole("heading", { name: "This page isn't here" })).toBeVisible();
  await page.getByRole("link", { name: "Go to the home page" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Order food by asking" })).toBeVisible();
});

test("no page is wider than the screen", async ({ page, browser }) => {
  // A visitor who has not set up yet sees /onboarding; everybody else is sent on.
  const visitor = await browser.newContext();
  const fresh = await visitor.newPage();
  await createAccount(fresh, "width-new");

  await signUp(page, "width");
  await orderDosa(page);
  const { orders } = await (await page.request.get("/api/v1/orders")).json();
  const group = await page.request.post("/api/groups", { data: { restaurant_id: "R001" } });
  expect(group.status(), await group.text()).toBe(200);
  const { code } = (await group.json()).group;
  await page.goto("/chat");
  await expect(page.getByRole("heading", { name: "What do you feel like eating?" })).toBeVisible();
  await script(page, { intent: ORDER, steps: previewSteps() });
  await composer(page).fill("a dosa please");
  await composer(page).press("Enter");
  await expect(page.getByRole("button", { name: "Confirm order" })).toBeVisible();

  // Each page, with something that is only there once it has loaded.
  const pages: [Page, string, Locator][] = [
    [page, "/", page.getByRole("heading", { name: "Every order is checked against your rules" })],
    [page, "/chat", page.getByRole("button", { name: "Confirm order" })],
    [page, "/restaurants", page.getByRole("list", { name: "Restaurants" })],
    [page, "/restaurants/R001", page.getByTestId("dish-D0001")],
    [page, "/orders", page.getByRole("link", { name: /Mysore Masala Dosa/ })],
    [page, `/orders/${orders[0].order_id}`, page.getByRole("complementary", { name: "Order summary" })],
    [page, "/settings", page.getByRole("heading", { name: "What you eat" })],
    [page, "/connect", page.getByLabel("Twiggy's address")],
    [page, "/safety", page.getByRole("heading", { name: "What Twiggy stopped for you" })],
    [page, `/g/${code}`, page.getByRole("button", { name: "Join" })],
    [fresh, "/onboarding", fresh.getByRole("complementary", { name: "What this changes" })],
  ];
  for (const [tab, path, loaded] of pages) {
    await tab.goto(path);
    for (const width of [320, 390, 768, 1024, 1440]) {
      await tab.setViewportSize({ width, height: 800 });
      await expect(loaded.first()).toBeVisible();
      expect(await tooWide(tab), `${path} at ${width}px`).toEqual([]);
    }
  }
  await visitor.close();
});
