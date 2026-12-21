import { type Page, expect, test } from "@playwright/test";
import { ORDER, composer, orderCount, previewSteps, script, signUp } from "./support";

// Voice ordering with fake browser speech: a fake SpeechRecognition hears whatever the
// test puts in window.__heard, and a fake speechSynthesis records what is spoken and
// keeps "speaking" until it is cancelled. The server speaks from its own cards (the
// `speech` event, sent only when the message went with voice: true).

test.describe.configure({ timeout: 120_000 });

interface SpeechWindow {
  __heard: string;
  __spoken: string[];
  __speaking: boolean;
  __lang: string;
}

function installFakeSpeech() {
  const w = window as unknown as SpeechWindow & Record<string, unknown>;
  w.__heard = "";
  w.__spoken = [];
  w.__speaking = false;
  w.__lang = "";
  Object.defineProperty(window, "speechSynthesis", {
    configurable: true,
    value: {
      get speaking() {
        return w.__speaking;
      },
      pending: false,
      paused: false,
      getVoices: () => [],
      speak(utterance: { text: string }) {
        w.__spoken.push(utterance.text);
        w.__speaking = true;
      },
      cancel() {
        w.__speaking = false;
      },
    },
  });
  class FakeRecognition {
    lang = "";
    continuous = false;
    interimResults = false;
    maxAlternatives = 1;
    onresult: ((event: unknown) => void) | null = null;
    onend: (() => void) | null = null;
    onerror: ((event: unknown) => void) | null = null;
    start() {
      w.__lang = this.lang;
      setTimeout(() => {
        const result = Object.assign([{ transcript: w.__heard, confidence: 0.9 }], { isFinal: true });
        this.onresult?.({ resultIndex: 0, results: [result] });
        this.onend?.();
      }, 50);
    }
    stop() {}
    abort() {}
  }
  w.SpeechRecognition = FakeRecognition;
  w.webkitSpeechRecognition = FakeRecognition;
}

const mic = (page: Page) => page.getByRole("button", { name: "Speak to Genie" });
const spoken = (page: Page) => page.evaluate(() => (window as unknown as SpeechWindow).__spoken);
const speaking = (page: Page) => page.evaluate(() => (window as unknown as SpeechWindow).__speaking);

async function say(page: Page, text: string): Promise<void> {
  await page.evaluate((t) => {
    (window as unknown as SpeechWindow).__heard = t;
  }, text);
  await mic(page).click();
}

async function spokenPreview(page: Page): Promise<void> {
  await script(page, { intent: ORDER, steps: previewSteps() });
  await say(page, "one mysore masala dosa");
  // The words heard are shown in the box first, then sent.
  await expect(composer(page)).toHaveValue("one mysore masala dosa");
  await expect(page.getByTestId("user-message").last()).toHaveText("one mysore masala dosa");
  await expect(page.getByRole("region", { name: "Confirm your order" })).toBeVisible();
  await expect.poll(async () => (await spoken(page)).at(-1) ?? "").toMatch(/Say yes to place the order\.$/);
}

test("the mic button is hidden when speech is unsupported", async ({ page }) => {
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>;
    delete w.SpeechRecognition;
    delete w.webkitSpeechRecognition;
  });
  await signUp(page, "voice-none");
  await page.goto("/chat");
  await expect(composer(page)).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeVisible();
  await expect(mic(page)).toHaveCount(0);
});

test("a spoken order reaches a preview and is read back", async ({ page }) => {
  await page.addInitScript(installFakeSpeech);
  await signUp(page, "voice-preview");
  await page.goto("/chat");
  await spokenPreview(page);
  expect(await page.evaluate(() => (window as unknown as SpeechWindow).__lang)).toBe("en-IN");
  expect((await spoken(page)).at(-1)).toMatch(/^1 × Mysore Masala Dosa from Chaat Hub 1\. Total 343 rupees/);
  expect(await orderCount(page)).toBe(0);
});

test("a spoken yes places the order", async ({ page }) => {
  await page.addInitScript(installFakeSpeech);
  await signUp(page, "voice-yes");
  await page.goto("/chat");
  await spokenPreview(page);

  await say(page, "yes");
  await expect(page.getByRole("region", { name: "Order placed" })).toBeVisible({ timeout: 30_000 });
  await expect.poll(async () => (await spoken(page)).at(-1) ?? "").toMatch(/^Order placed with Chaat Hub 1\./);
  expect(await orderCount(page)).toBe(1);
});

test("speech stops when the user starts typing", async ({ page }) => {
  await page.addInitScript(installFakeSpeech);
  await signUp(page, "voice-typing");
  await page.goto("/chat");
  await spokenPreview(page);
  expect(await speaking(page)).toBe(true);

  await expect(composer(page)).toBeEnabled();
  await composer(page).pressSequentially("a");
  expect(await speaking(page)).toBe(false);
});

test("typed messages are never read aloud", async ({ page }) => {
  await page.addInitScript(installFakeSpeech);
  await signUp(page, "voice-typed");
  await page.goto("/chat");
  await script(page, { intent: ORDER, steps: previewSteps() });
  await composer(page).fill("one mysore masala dosa");
  await composer(page).press("Enter");
  await expect(page.getByRole("region", { name: "Confirm your order" })).toBeVisible();
  await expect(composer(page)).toBeEnabled({ timeout: 30_000 });
  expect(await spoken(page)).toEqual([]);
});

test("typing during the moment the words are shown means nothing is sent", async ({ page }) => {
  await page.addInitScript(installFakeSpeech);
  await signUp(page, "voice-edit");
  await page.goto("/chat");
  await say(page, "one mysore masala dosa");
  await expect(composer(page)).toHaveValue("one mysore masala dosa");
  await composer(page).press("End");
  await composer(page).pressSequentially(" please");
  await page.waitForTimeout(1500);
  await expect(page.getByTestId("user-message")).toHaveCount(0);
  await expect(composer(page)).toHaveValue("one mysore masala dosa please");
});

test("clicking the mic again cancels the pending send", async ({ page }) => {
  await page.addInitScript(installFakeSpeech);
  await signUp(page, "voice-again");
  await page.goto("/chat");
  await say(page, "one mysore masala dosa");
  await expect(composer(page)).toHaveValue("one mysore masala dosa");
  await say(page, ""); // nothing heard this time
  await page.waitForTimeout(1500);
  await expect(page.getByTestId("user-message")).toHaveCount(0);
  await expect(composer(page)).toHaveValue("one mysore masala dosa");
});

test("starting to talk stops the speech", async ({ page }) => {
  await page.addInitScript(installFakeSpeech);
  await signUp(page, "voice-talk");
  await page.goto("/chat");
  await spokenPreview(page);
  expect(await speaking(page)).toBe(true);
  await expect(mic(page)).toBeEnabled();
  await say(page, "");
  expect(await speaking(page)).toBe(false);
});

test("clicking Confirm stops the speech", async ({ page }) => {
  await page.addInitScript(installFakeSpeech);
  await signUp(page, "voice-confirm");
  await page.goto("/chat");
  await spokenPreview(page);
  expect(await speaking(page)).toBe(true);
  await page.getByRole("button", { name: "Confirm order" }).click();
  await expect(page.getByRole("region", { name: "Order placed" })).toBeVisible({ timeout: 30_000 });
  expect(await speaking(page)).toBe(false);
});
