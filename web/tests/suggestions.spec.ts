import { type Page, expect, test } from "@playwright/test";
import { ORDER, orderDosa, script, signUp } from "./support";

// The chips an empty chat opens with: the usual first, then up to three suggestions for
// the time of day (the UI test server runs with the weather lookup off). The headlines
// are read from GET /api/v1/suggestions, since they depend on the hour.

test.describe.configure({ timeout: 120_000 });

const chips = (page: Page) => page.getByRole("group", { name: "Ways to start" }).getByRole("button");

async function headlines(page: Page): Promise<string[]> {
  const r = await page.request.get("/api/v1/suggestions");
  expect(r.status(), await r.text()).toBe(200);
  const body = (await r.json()) as { suggestions: { headline: string }[] };
  return body.suggestions.map((s) => s.headline).slice(0, 3);
}

test("opening chips appear and clicking one starts a search", async ({ page }) => {
  await signUp(page, "suggest");
  const expected = await headlines(page);
  expect(expected.length).toBeGreaterThan(0);

  await page.goto("/chat");
  await expect(chips(page)).toHaveText(expected);

  await script(page, { intent: ORDER, steps: [{ text: "Here are a few picks." }] });
  await chips(page).first().click();
  await expect(page.getByTestId("user-message").last()).toHaveText(`Show me ${expected[0]}`);
  await expect(page.getByText("Here are a few picks.")).toBeVisible();
  // The chips are for an empty chat only.
  await expect(chips(page)).toHaveCount(0);
});

test("the usual comes first and sends just 'my usual'", async ({ page }) => {
  await signUp(page, "suggest-usual");
  await orderDosa(page);
  await orderDosa(page);
  const expected = await headlines(page);

  await page.goto("/chat");
  await expect(chips(page)).toHaveText(["Your usual from Chaat Hub 1 · ₹343", ...expected]);

  await script(page, { intent: ORDER, steps: [{ text: "Your usual, coming up." }] });
  await chips(page).first().click();
  await expect(page.getByTestId("user-message").last()).toHaveText("my usual");
});
