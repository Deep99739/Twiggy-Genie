import { type Page, expect, test } from "@playwright/test";

// The chat against the real server with scripted models. Each test makes its own veg,
// peanut-allergic Bengaluru account, then scripts the next turn with the x-genie-mock
// header (honoured only because the UI test server runs with ALLOW_MOCK_MODELS=1).
// Orders are always checked over REST, never through what the chat says.

const PASSWORD = "correct horse battery";

// Sign-ups are limited per IP and minute; a test may wait out the window once.
test.describe.configure({ timeout: 120_000 });

const ORDER = { kind: "order", has_target: true, has_constraints: false, refers_to_previous: false };
const SMALLTALK = { ...ORDER, kind: "smalltalk", has_target: false };
const VAGUE = { ...ORDER, has_target: false };

interface Mock {
  intent?: Record<string, unknown>;
  steps?: Record<string, unknown>[];
}

function uniqueEmail(tag: string): string {
  const salt = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  return `ui-chat-${tag}-${salt}@example.com`;
}

/** A signed-in, onboarded user with a Bengaluru default address, on /chat. */
async function chatUser(page: Page, tag: string): Promise<void> {
  const email = uniqueEmail(tag);
  for (let attempt = 0; ; attempt++) {
    const r = await page.request.post("/api/auth/signup", { data: { email, password: PASSWORD, name: "Asha" } });
    if (r.status() === 429 && attempt < 5) {
      await new Promise((done) => setTimeout(done, Number(r.headers()["retry-after"] ?? "5") * 1000));
      continue;
    }
    expect(r.status(), await r.text()).toBe(200);
    break;
  }
  const profile = await page.request.patch("/api/v1/profile", {
    data: { diet: "veg", city: "Bengaluru", allergens: ["peanut"] },
  });
  expect(profile.status(), await profile.text()).toBe(200);
  const address = await page.request.post("/api/v1/addresses", {
    data: { label: "Home", line: "12 MG Road", city: "Bengaluru", make_default: true },
  });
  expect(address.status(), await address.text()).toBe(200);
  await page.goto("/chat");
  await expect(page.getByRole("heading", { name: "Chat with Genie" })).toBeVisible();
}

/** Script the models for the turns that follow. */
async function script(page: Page, mock: Mock): Promise<void> {
  const header = Buffer.from(JSON.stringify(mock)).toString("base64");
  await page.setExtraHTTPHeaders({ "x-genie-mock": header });
}

function previewSteps(quantity = 1): Record<string, unknown>[] {
  const add: Record<string, unknown> = { dish_id: "D0001" };
  if (quantity !== 1) add.quantity = quantity;
  return [
    { tool_calls: [{ name: "add_to_cart", args: add }] },
    { tool_calls: [{ name: "preview_order", args: {} }] },
    { text: "Here is your order." },
  ];
}

const stopButton = (page: Page) => page.getByRole("button", { name: "Stop the reply" });
const composer = (page: Page) => page.getByRole("textbox", { name: "Message Genie" });

/** Type a message, press Enter and wait for the turn to finish. */
async function send(page: Page, text: string): Promise<void> {
  await composer(page).fill(text);
  await composer(page).press("Enter");
  await expect(page.getByTestId("user-message").last()).toHaveText(text);
  await expect(composer(page)).toBeEnabled({ timeout: 30_000 });
}

async function showPreview(page: Page, quantity = 1): Promise<void> {
  await script(page, { intent: ORDER, steps: previewSteps(quantity) });
  await send(page, "one mysore masala dosa");
  await expect(page.getByRole("region", { name: "Confirm your order" })).toBeVisible();
}

async function orderCount(page: Page): Promise<number> {
  const r = await page.request.get("/api/v1/orders");
  expect(r.status()).toBe(200);
  return (await r.json()).orders.length;
}

const orderCard = (page: Page) => page.getByRole("region", { name: "Order placed" });

test("streams a reply with an expandable tool trace", async ({ page }) => {
  await chatUser(page, "trace");
  await script(page, { intent: ORDER, steps: previewSteps() });
  await send(page, "one mysore masala dosa");

  await expect(page.getByText(/^That comes to ₹\d+\. Shall I place the order\?$/)).toBeVisible();
  const added = page.getByText("Added 1 × Mysore Masala Dosa");
  await expect(added).toBeVisible();
  await expect(page.getByText(/^Order ready to confirm: ₹\d/)).toBeVisible();

  // Each trace line opens to show the tool's input, result and duration.
  const details = page.getByTestId("tool-trace").filter({ hasText: "Added 1 × Mysore Masala Dosa" });
  await expect(details.getByTestId("trace-input")).toBeHidden();
  await added.click();
  await expect(details.getByTestId("trace-input")).toContainText('"dish_id": "D0001"');
  await expect(details.getByTestId("trace-result")).toContainText('"line_total"');
  await expect(details.getByText(/^\d+ ms$/)).toBeVisible();
  expect(await orderCount(page)).toBe(0);
});

test("clarifying chips send their text when clicked", async ({ page }) => {
  await chatUser(page, "chips");
  await script(page, { intent: VAGUE, steps: [{ text: "Here are some ideas." }] });
  await send(page, "something nice");
  await expect(page.getByText("What are you in the mood for?")).toBeVisible();

  const chips = page.getByRole("group", { name: "Suggested replies" }).getByRole("button");
  await expect(chips.first()).toBeVisible();
  const chip = (await chips.first().textContent())?.trim() ?? "";
  expect(chip).not.toBe("");
  await chips.first().click();
  await expect(page.getByTestId("user-message").last()).toHaveText(chip);
  await expect(page.getByText("Here are some ideas.")).toBeVisible();
  // The chips belonged to the question; once answered they are gone.
  await expect(page.getByRole("group", { name: "Suggested replies" })).toHaveCount(0);
});

test("Confirm places the order and shows the order card", async ({ page }) => {
  await chatUser(page, "confirm");
  await showPreview(page);
  const recorded = page.waitForResponse((r) => r.url().endsWith("/api/chat/parts") && r.status() === 200);
  await page.getByRole("button", { name: "Confirm order" }).click();

  await expect(orderCard(page)).toBeVisible();
  await expect(orderCard(page)).toContainText("Mysore Masala Dosa");
  expect(await orderCount(page)).toBe(1);
  await expect(page.getByRole("button", { name: "Confirm order" })).toHaveCount(0);

  // The order card is part of the stored conversation.
  await recorded;
  await page.reload();
  await expect(orderCard(page)).toBeVisible();
  await expect(orderCard(page)).toContainText("Mysore Masala Dosa");
  await expect(page.getByRole("button", { name: "Confirm order" })).toHaveCount(0);
});

test("double click on Confirm creates one order", async ({ page }) => {
  await chatUser(page, "double");
  await showPreview(page);
  const recorded = page.waitForResponse((r) => r.url().endsWith("/api/chat/parts") && r.status() === 200);
  await page.getByRole("button", { name: "Confirm order" }).dblclick();
  await expect(orderCard(page)).toHaveCount(1);
  expect(await orderCount(page)).toBe(1);
  await recorded;
  await page.reload();
  await expect(orderCard(page)).toHaveCount(1);
});

test("above ₹2,000 the card asks a second time before ordering", async ({ page }) => {
  await chatUser(page, "above");
  await showPreview(page, 6); // 6 × ₹343 = ₹2,058, plus delivery
  await page.getByRole("button", { name: "Confirm order" }).click();

  const card = page.getByRole("region", { name: "Confirm your order" });
  await expect(card).toContainText(/This is ₹[\d,]+, above ₹2,000\. Place the order for ₹[\d,]+\?/);
  const text = (await card.textContent()) ?? "";
  const [, first, second] = text.match(/This is (₹[\d,]+), above ₹2,000\. Place the order for (₹[\d,]+)\?/) ?? [];
  expect(first).toBe(second);
  expect(await orderCount(page)).toBe(0);

  await card.getByRole("button", { name: `Place order for ${first}` }).click();
  await expect(orderCard(page)).toBeVisible();
  await expect(orderCard(page)).toContainText(first ?? "missing");
  expect(await orderCount(page)).toBe(1);
});

test("a fast double click above ₹2,000 never skips the second confirmation", async ({ page }) => {
  await chatUser(page, "above-double");
  await showPreview(page, 6);
  await page.getByRole("button", { name: "Confirm order" }).dblclick();

  // A click that lands on the new button the moment it appears is ignored.
  const place = page.getByRole("button", { name: /^Place order for ₹/ });
  await place.waitFor();
  const box = await place.boundingBox();
  expect(box).not.toBeNull();
  if (box) await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await page.waitForTimeout(1500);
  expect(await orderCount(page)).toBe(0);
  await expect(place).toBeVisible();
  await expect(orderCard(page)).toHaveCount(0);
});

/** An above-₹2,000 preview confirmed once: the second-step button, just shown. */
async function secondStep(page: Page, tag: string) {
  await chatUser(page, tag);
  await showPreview(page, 6);
  await page.getByRole("button", { name: "Confirm order" }).click();
  const place = page.getByRole("button", { name: /^Place order for ₹/ });
  await place.waitFor();
  return place;
}

test("a press that starts before the second step is ready never places the order", async ({ page }) => {
  const place = await secondStep(page, "above-press");
  const box = await place.boundingBox();
  expect(box).not.toBeNull();
  if (!box) return;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.waitForTimeout(800);
  await expect(place).toBeEnabled();
  await page.mouse.up();
  await page.waitForTimeout(1500);
  expect(await orderCount(page)).toBe(0);
  await expect(orderCard(page)).toHaveCount(0);
});

test("keyboard Enter on the second step places the order", async ({ page }) => {
  const place = await secondStep(page, "above-enter");
  await expect(place).toBeEnabled();
  await place.focus();
  await page.keyboard.press("Enter");
  await expect(orderCard(page)).toBeVisible();
  expect(await orderCount(page)).toBe(1);
});

test("an assistive-technology click on the second step places the order", async ({ page }) => {
  // Screen readers and voice control can send a bare click (detail 0) with no pointer or
  // key events before it.
  const place = await secondStep(page, "above-at");
  await expect(place).toBeEnabled();
  await place.dispatchEvent("click");
  await expect(orderCard(page)).toBeVisible();
  expect(await orderCount(page)).toBe(1);
});

test("a claim of an order with no order is taken back, however often it is made", async ({ page }) => {
  await chatUser(page, "claim");
  const lie = { text: "Your order is placed!" };
  await script(page, { intent: SMALLTALK, steps: [lie, lie] });
  await send(page, "did it go through?");
  await expect(page.getByText("Nothing is ordered, and your cart is empty.")).toBeVisible();
  await expect(page.getByText("Your order is placed!")).toHaveCount(0);
  expect(await orderCount(page)).toBe(0);
});

test("a blocked dish shows a Blocked trace line and the alternatives", async ({ page }) => {
  await chatUser(page, "blocked");
  // D0010, Lemon Rice, has peanut: the server refuses it for this user.
  await script(page, {
    intent: ORDER,
    steps: [{ tool_calls: [{ name: "add_to_cart", args: { dish_id: "D0010" } }] }, { text: "Lemon rice has peanut." }],
  });
  await send(page, "lemon rice");
  await expect(page.getByText("Blocked: contains peanut")).toBeVisible();
  const alternatives = page.getByRole("list", { name: "Safe alternatives" });
  await expect(alternatives.getByRole("listitem").first()).toBeVisible();
  await expect(alternatives).not.toContainText("Lemon Rice");
});

test("only the latest turn's preview can be confirmed; an older one says to ask again", async ({ page }) => {
  await chatUser(page, "earlier");
  await showPreview(page);
  await script(page, { intent: SMALLTALK, steps: [{ text: "Happy to help." }] });
  await send(page, "thanks, one question first");
  await expect(page.getByText("Happy to help.")).toBeVisible();

  // A typed yes now would bind to nothing, so the card must not offer Confirm either.
  const earlier = "This preview is from earlier. Ask Genie to show it again.";
  await expect(page.getByRole("button", { name: "Confirm order" })).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Order preview" })).toContainText(earlier);
  await page.reload();
  await expect(page.getByRole("region", { name: "Order preview" })).toContainText(earlier);
  await expect(page.getByRole("button", { name: "Confirm order" })).toHaveCount(0);
  expect(await orderCount(page)).toBe(0);
});

test("typed 'yes' works the same as the button", async ({ page }) => {
  await chatUser(page, "yes");
  await showPreview(page);
  await send(page, "yes");
  await expect(orderCard(page)).toBeVisible();
  await expect(page.getByText("Order placed. I'll keep you posted here.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Confirm order" })).toHaveCount(0);
  expect(await orderCount(page)).toBe(1);
});

const chatList = (page: Page) => page.getByRole("navigation", { name: "Your chats" });

/** One plain exchange. */
async function smalltalk(page: Page, says: string, reply: string) {
  await script(page, { intent: SMALLTALK, steps: [{ text: reply }] });
  await send(page, says);
  await expect(page.getByText(reply)).toBeVisible();
}

test("New chat starts a separate one, and each can be opened again", async ({ page }) => {
  await chatUser(page, "chats");
  await smalltalk(page, "thanks a lot", "Hi there!");
  await page.reload();
  await expect(page.getByTestId("user-message")).toHaveText(["thanks a lot"]);
  await expect(page.getByText("Hi there!")).toBeVisible();

  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page).toHaveURL(/\/chat\/new$/);
  await expect(page.getByTestId("user-message")).toHaveCount(0);
  await expect(composer(page)).toBeFocused();
  await smalltalk(page, "any desserts?", "Plenty of them.");
  // It has an address of its own from its first message, and a reload stays on it.
  await expect(page).toHaveURL(/\/chat\/chat_[\w-]+$/);
  await expect(chatList(page).getByRole("link")).toHaveText(["any desserts?", "thanks a lot"]);
  await page.reload();
  await expect(page.getByTestId("user-message")).toHaveText(["any desserts?"]);

  await chatList(page).getByRole("link", { name: "thanks a lot" }).click();
  await expect(page.getByTestId("user-message")).toHaveText(["thanks a lot"]);
  await expect(chatList(page).getByRole("link", { name: "thanks a lot" })).toHaveAttribute("aria-current", "page");
  // What is said next goes to the chat on screen.
  await smalltalk(page, "back again", "Welcome back.");
  await expect(page.getByTestId("user-message")).toHaveText(["thanks a lot", "back again"]);
  await page.goBack();
  await expect(page.getByTestId("user-message")).toHaveText(["any desserts?"]);
});

test("a chat can be deleted, after a second click, and the others stay", async ({ page }) => {
  await chatUser(page, "chat-delete");
  await smalltalk(page, "first", "One.");
  await page.getByRole("button", { name: "New chat" }).click();
  await smalltalk(page, "second", "Two.");
  await page.getByRole("button", { name: "Delete chat: second" }).click();
  await page.getByRole("button", { name: "Keep" }).click();
  await expect(chatList(page).getByRole("link")).toHaveText(["second", "first"]);
  await page.getByRole("button", { name: "Delete chat: second" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(chatList(page).getByRole("link")).toHaveText(["first"]);
  await expect(page.getByTestId("user-message")).toHaveCount(0);
  await page.goto("/chat");
  await expect(page.getByTestId("user-message")).toHaveText(["first"]);
});

test("on a phone the chats are in a drawer", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await chatUser(page, "chat-drawer");
  await smalltalk(page, "thanks a lot", "Hi there!");
  await page.getByRole("button", { name: "Your chats" }).click();
  const drawer = page.getByRole("dialog", { name: "Your chats" });
  await expect(drawer.getByRole("link", { name: "thanks a lot" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Your chats" })).toBeFocused();
  await page.getByRole("button", { name: "Your chats" }).click();
  await drawer.getByRole("button", { name: "New chat" }).click();
  await expect(drawer).toHaveCount(0);
  await expect(page.getByTestId("user-message")).toHaveCount(0);
});

test("a chat that isn't yours says so, with a way on", async ({ page }) => {
  await chatUser(page, "chat-missing");
  await page.goto("/chat/chat_someone_elses");
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByRole("button", { name: "New chat" }).click();
  await smalltalk(page, "thanks a lot", "Hi there!");
});

test("dishes Genie finds can be added to the cart from the chat", async ({ page }) => {
  await chatUser(page, "shelf");
  await script(page, {
    intent: ORDER,
    steps: [{ tool_calls: [{ name: "search_restaurants", args: { query: "dosa" } }] }, { text: "Here are some dosas." }],
  });
  await send(page, "a dosa");
  await expect(page.getByText("Here are some dosas.")).toBeVisible();
  const shelf = page.getByRole("list", { name: "Dishes that fit your rules" });
  const first = shelf.getByRole("listitem").first();
  await expect(first).toContainText(/₹\d+/);
  await first.getByRole("button", { name: /^Add / }).click();
  await expect(first.getByRole("button", { name: /1 in your cart/ })).toBeVisible();
  await expect(page.getByTestId("cart-total")).toBeVisible();
});

test("Enter sends, Shift+Enter adds a line, Confirm is reachable by Tab", async ({ page }) => {
  await chatUser(page, "keys");
  await script(page, { intent: ORDER, steps: previewSteps() });
  const box = composer(page);
  await box.click();
  await page.keyboard.type("one mysore");
  await page.keyboard.press("Shift+Enter");
  await page.keyboard.type("masala dosa");
  await expect(box).toHaveValue("one mysore\nmasala dosa");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("user-message").last()).toHaveText("one mysore\nmasala dosa");
  await expect(box).toHaveValue("");
  await expect(box).toBeEnabled({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Confirm order" })).toBeVisible();

  // Keyboard only: Tab from the top of the page reaches Confirm.
  await page.getByRole("button", { name: "New chat" }).focus();
  let reached = false;
  for (let i = 0; i < 60 && !reached; i++) {
    await page.keyboard.press("Tab");
    reached = await page.getByRole("button", { name: "Confirm order" }).evaluate((el) => el === document.activeElement);
  }
  expect(reached).toBe(true);
  await page.keyboard.press("Enter");
  await expect(orderCard(page)).toBeVisible();
  expect(await orderCount(page)).toBe(1);
});

// --- failures stay notices, never a broken page -------------------------------------------

/** Let the message through to the server, but give the page only `heard` of the reply, or
 * with none, no answer at all. */
async function loseReply(page: Page, heard: string | null): Promise<void> {
  await page.route(
    "**/api/chat",
    async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      const headers = await route.request().allHeaders();
      void page.request.post("/api/chat", { headers, data: route.request().postDataJSON() }).catch(() => undefined);
      let chatId = "";
      await expect(async () => {
        const chat = await (await page.request.get("/api/chat")).json();
        expect(chat.turns.at(-1)?.status).toBe("running");
        chatId = chat.chat_id;
      }).toPass();
      if (heard === null) return route.abort();
      return route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        headers: { "x-chat-id": chatId },
        body: `data: ${JSON.stringify({ type: "text", delta: heard })}\n\n`,
      });
    },
    { times: 1 },
  );
}

async function storedTurns(page: Page): Promise<{ user_text: string; status: string }[]> {
  return (await (await page.request.get("/api/chat")).json()).turns;
}

test("a dropped connection is said, and the reply is shown when it is ready", async ({ page }) => {
  await chatUser(page, "drop");
  await script(page, { intent: SMALLTALK, steps: [{ text: "Let me look. All done.", pause_seconds: 4 }] });
  await loseReply(page, "Let me look");
  await composer(page).fill("dosa");
  await composer(page).press("Enter");
  await expect(page.getByText(/Connection lost/)).toBeVisible();
  await expect(stopButton(page)).toBeVisible();
  await expect(page.getByText("Let me look. All done.")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/Connection lost/)).toHaveCount(0);
  await expect(stopButton(page)).toHaveCount(0);
  await expect(page.getByTestId("user-message")).toHaveCount(1);
});

test("reloading in the middle of a reply shows the message at once and the reply when ready", async ({ page }) => {
  await chatUser(page, "reload");
  await script(page, { intent: SMALLTALK, steps: [{ text: "Here at last.", pause_seconds: 5 }] });
  await composer(page).fill("thanks for that");
  await composer(page).press("Enter");
  await expect(async () => expect((await storedTurns(page))[0]?.status).toBe("running")).toPass();
  await page.reload();
  await expect(page.getByTestId("user-message")).toHaveText("thanks for that");
  await expect(stopButton(page)).toBeVisible();
  await expect(page.getByText("Here at last.")).toBeVisible({ timeout: 15_000 });
  await expect(stopButton(page)).toHaveCount(0);
  // Done: the page stops asking.
  let reads = 0;
  page.on("request", (r) => {
    if (r.method() === "GET" && new URL(r.url()).pathname === "/api/chat") reads++;
  });
  await page.waitForTimeout(4500);
  expect(reads).toBe(0);
});

test("a message sent while another page's is answered stays in the box", async ({ page }) => {
  await chatUser(page, "busy");
  await script(page, { intent: SMALLTALK, steps: [{ text: "Hello there." }] });
  await composer(page).fill("thanks");
  await composer(page).press("Enter");
  await expect(page.getByText("Hello there.")).toBeVisible();
  // The same chat, from somewhere else.
  const slow = { intent: SMALLTALK, steps: [{ text: "First answer.", pause_seconds: 5 }] };
  const header = Buffer.from(JSON.stringify(slow)).toString("base64");
  const first = page.request.post("/api/chat", { data: { message: "from my phone" }, headers: { "x-genie-mock": header } });
  await expect(async () => expect((await storedTurns(page)).at(-1)?.status).toBe("running")).toPass();

  await script(page, { intent: SMALLTALK, steps: [{ text: "Second answer." }] });
  await composer(page).fill("and a coffee");
  await composer(page).press("Enter");
  await expect(page.getByText(/still answering your last message/)).toBeVisible();
  await expect(composer(page)).toHaveValue("and a coffee");
  // The page catches up with the other one, then the message can go.
  await expect(page.getByTestId("user-message")).toHaveText(["thanks", "from my phone"]);
  await expect(page.getByText("First answer.")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/still answering your last message/)).toHaveCount(0);
  await expect(composer(page)).toHaveValue("and a coffee");
  await composer(page).press("Enter");
  await expect(page.getByText("Second answer.")).toBeVisible();
  await expect(page.getByTestId("user-message")).toHaveText(["thanks", "from my phone", "and a coffee"]);
  await first;
});

test("a message that got through without the page knowing is answered once", async ({ page }) => {
  await chatUser(page, "retry");
  const steps = [{ tool_calls: [{ name: "add_to_cart", args: { dish_id: "D0001" } }] }, { text: "Added one.", pause_seconds: 3 }];
  await script(page, { intent: ORDER, steps });
  await loseReply(page, null);
  await composer(page).fill("one masala dosa");
  await composer(page).press("Enter");
  await expect(page.getByText(/Can't reach Twiggy/)).toBeVisible();
  await expect(composer(page)).toHaveValue("one masala dosa");
  await composer(page).press("Enter");
  await expect(page.getByText("Added one.")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("user-message")).toHaveCount(1);
  await expect(composer(page)).toHaveValue("");
  const cart = (await (await page.request.get("/api/v1/cart")).json()).cart;
  expect(cart.lines.map((l: { quantity: number }) => l.quantity)).toEqual([1]);
});

test("a reply that was cut off says so", async ({ page }) => {
  await chatUser(page, "cut");
  const content = "This reply was cut off. Check your cart and orders before you send it again. Reference: tw_0123456789";
  await page.route("**/api/chat", (route) =>
    route.fulfill({
      json: {
        chat_id: "chat_cut",
        turns: [{ user_text: "order it", status: "interrupted", created_at: "2026-01-01T00:00:00Z", parts: [{ type: "notice", code: "interrupted", content }] }],
      },
    }),
  );
  await page.reload();
  await expect(page.getByTestId("user-message")).toHaveText("order it");
  await expect(page.getByRole("alert")).toHaveText(content);
  await expect(composer(page)).toBeEnabled();
});

test("too many messages is a notice, not a crash", async ({ page }) => {
  await chatUser(page, "limit");
  await page.route("**/api/chat", (route) =>
    route.request().method() === "POST"
      ? route.fulfill({
          status: 429,
          contentType: "application/json",
          headers: { "retry-after": "12" },
          body: JSON.stringify({ error: { code: "rate_limited", message: "Too many messages." } }),
        })
      : route.continue(),
  );
  await composer(page).fill("dosa");
  await composer(page).press("Enter");
  await expect(page.getByText("Too many messages. Try again in 12 seconds.")).toBeVisible();
  await expect(composer(page)).toBeEnabled();
  await expect(composer(page)).toHaveValue("dosa");
  await expect(composer(page)).toHaveAttribute("maxlength", "2000");
});

// --- while Genie is answering --------------------------------------------------------------

const FIND = { tool_calls: [{ name: "search_restaurants", args: { query: "south indian" } }] };

/** Ask for something spicy; the reply shows its cards, then takes its time over the words. */
async function slowReply(page: Page): Promise<void> {
  await script(page, { intent: ORDER, steps: [FIND, { text: "Here are a few. Which one would you like?", pause_seconds: 25 }] });
  await composer(page).fill("kuch chatpata khaane ka man hai");
  await composer(page).press("Enter");
  await expect(stopButton(page)).toBeVisible();
}

test("a mood gets suggestions, and nothing goes in the cart until a dish is picked", async ({ page }) => {
  await chatUser(page, "mood");
  await script(page, { intent: ORDER, steps: [FIND, { text: "Masala Dosa or Idli Sambar. Which one?" }] });
  await composer(page).fill("kuch chatpata khaane ka man hai");
  await composer(page).press("Enter");
  await expect(page.getByText("Which one?")).toBeVisible();
  await expect(page.getByText("Your cart is empty.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Confirm order" })).toHaveCount(0);
  await page.getByRole("button", { name: /^Add / }).first().click();
  await expect(page.getByTestId("cart-total")).toBeVisible();
});

test("a reply can be stopped, and the next message goes straight through", async ({ page }) => {
  await chatUser(page, "stop");
  await slowReply(page);
  await stopButton(page).click();
  await expect(page.getByText(/You stopped this reply/)).toBeVisible({ timeout: 5_000 });
  await expect(stopButton(page)).toHaveCount(0);
  await script(page, { intent: SMALLTALK, steps: [{ text: "Hello again." }] });
  await composer(page).fill("thanks");
  await composer(page).press("Enter");
  await expect(page.getByText("Hello again.")).toBeVisible();
  // It is still there after a reload.
  await page.reload();
  await expect(page.getByText(/You stopped this reply/)).toBeVisible();
});

test("dishes, the cart and the next message can all be used while Genie answers", async ({ page }) => {
  await chatUser(page, "meanwhile");
  await slowReply(page);
  await page.getByRole("button", { name: /^Add / }).first().click();
  await expect(page.getByTestId("cart-total")).toBeVisible();
  await page.getByRole("button", { name: /^Increase / }).first().click();
  await expect(page.getByRole("button", { name: /2 in your cart/ })).toBeVisible();
  await page.getByRole("button", { name: "Review order" }).click();
  await expect(page.getByRole("button", { name: "Confirm order" })).toBeEnabled();
  await composer(page).fill("and something to drink");
  await composer(page).press("Enter"); // not lost: it waits in the box
  await expect(composer(page)).toHaveValue("and something to drink");
  await expect(stopButton(page)).toBeVisible();
});

test("a new chat can be started while Genie answers, and the reply is kept in its own", async ({ page }) => {
  await chatUser(page, "leave");
  await script(page, { intent: SMALLTALK, steps: [{ text: "Finished on my own.", pause_seconds: 5 }] });
  await composer(page).fill("take your time");
  await composer(page).press("Enter");
  await expect(stopButton(page)).toBeVisible();
  await page.getByRole("button", { name: "New chat" }).first().click();
  await expect(page.getByRole("heading", { name: "What do you feel like eating?" })).toBeVisible();
  await expect(stopButton(page)).toHaveCount(0);
  await script(page, { intent: SMALLTALK, steps: [{ text: "Hello from the new one." }] });
  await composer(page).fill("thanks");
  await composer(page).press("Enter");
  await expect(page.getByText("Hello from the new one.")).toBeVisible();
  await expect(page.getByText("Finished on my own.")).toHaveCount(0);
  await page.getByRole("link", { name: "take your time" }).click();
  await expect(page.getByText("Finished on my own.")).toBeVisible({ timeout: 15_000 });
});

test("an allergy said in the chat shows at once in the rules and on what is in the cart", async ({ page }) => {
  await chatUser(page, "nuts");
  expect((await page.request.post("/api/v1/cart/items", { data: { dish_id: "D0004" } })).status()).toBe(200);
  await page.goto("/chat");
  await expect(page.getByTestId("cart-total")).toBeVisible();
  await script(page, {
    intent: { ...ORDER, kind: "question", declared_allergens: ["cashew"] },
    steps: [{ text: "That one has nuts in it. Shall I take it out?" }],
  });
  await composer(page).fill("wait im allergic to cashews is this ok??");
  await composer(page).press("Enter");
  await expect(page.getByText("Shall I take it out?")).toBeVisible();
  await expect(page.getByRole("link", { name: /Your rules: .*tree nuts/ })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Your cart" })).toContainText("which you're allergic to");
});
