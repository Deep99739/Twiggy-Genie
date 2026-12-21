import { type Page, expect, test } from "@playwright/test";
import { ORDER, orderDosa, script, signUp } from "./support";

// The chips an empty chat opens with: the usual first, then up to three suggestions for
// the time of day (the UI test server runs with the weather lookup off). The headlines
// are read from the page's own GET /api/v1/suggestions response, since they depend on the hour.

test.describe.configure({ timeout: 120_000 });

const chips = (page: Page) => page.getByRole("group", { name: "Ways to start" }).getByRole("button");

/** Open the chat and return the headlines from the very response the page rendered, so a
 * meal slot changing between two requests cannot make the test disagree with itself. */
async function openChat(page: Page): Promise<string[]> {
  const [response] = await Promise.all([
    page.waitForResponse((r) => new URL(r.url()).pathname === "/api/v1/suggestions"),
    page.goto("/chat"),
  ]);
  expect(response.status()).toBe(200);
  const body = (await response.json()) as { suggestions: { headline: string }[] };
  return body.suggestions.map((s) => s.headline).slice(0, 3);
}

test("opening chips appear and clicking one starts a search", async ({ page }) => {
  await signUp(page, "suggest");
  const expected = await openChat(page);
  expect(expected.length).toBeGreaterThan(0);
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
  const expected = await openChat(page);
  await expect(chips(page)).toHaveText(["Your usual from Chaat Hub 1 · ₹343", ...expected]);

  await script(page, { intent: ORDER, steps: [{ text: "Your usual, coming up." }] });
  await chips(page).first().click();
  await expect(page.getByTestId("user-message").last()).toHaveText("my usual");
});
