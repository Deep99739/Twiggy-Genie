import { type FormEvent, Fragment, type KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { PageHeading } from "../components/app-layout";
import { CartPanel } from "../components/cart-panel";
import { OpeningChips } from "../components/opening-chips";
import { TurnView } from "../components/chat/message";
import { MicButton } from "../components/chat/mic-button";
import { Button } from "../components/ui/button";
import { FormError } from "../components/ui/notice";
import { ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import type { Order } from "../lib/genie-types";
import { openingChips, suggestionChips } from "../lib/opening-chips";
import { MAX_MESSAGE_CHARS, activePreview, useGenieChat } from "../lib/use-genie-chat";
import { useLive } from "../lib/use-live";
import { LiveOrders, useStatusLines } from "../lib/use-order-tracking";
import { useSuggestions } from "../lib/use-suggestions";
import { useUsual } from "../lib/use-usual";
import { HEARD_SHOWN_MS, useVoice } from "../lib/use-voice";

export function ChatPage() {
  const chat = useGenieChat();
  const live = useLive();
  const [draft, setDraft] = useState("");
  const [resetError, setResetError] = useState<string | null>(null);
  const [resetting, setResetting] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const { send, append, streaming } = chat;
  const blocked = streaming || chat.loading;
  const { user } = useAuth();
  const status = useStatusLines(user?.user_id ?? "", chat.turns, chat.loading, live.orders);
  const liveOrders = useMemo(() => new Map(live.orders.map((o) => [o.order_id, o])), [live.orders]);
  const { usual } = useUsual();
  const suggestions = useSuggestions();
  const opening = useMemo(() => openingChips(usual, suggestionChips(suggestions)), [usual, suggestions]);
  const heardTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [chat.turns, status.lines.length]);

  // Back to the box once a reply finishes (it is disabled while one streams).
  const wasStreaming = useRef(false);
  useEffect(() => {
    if (wasStreaming.current && !streaming && document.activeElement === document.body) input.current?.focus();
    wasStreaming.current = streaming;
  }, [streaming]);

  const speakRef = useRef<(text: string) => void>(() => undefined);
  const submit = useCallback(
    (text: string, spoken = false) => {
      if (!text.trim() || blocked) return;
      setDraft("");
      void send(text, { voice: spoken }).then((said) => {
        if (said) speakRef.current(said);
      });
    },
    [send, blocked],
  );

  // Words heard are shown in the box for a moment, then sent as a spoken message.
  const onHeard = useCallback(
    (text: string) => {
      setDraft(text);
      if (heardTimer.current) clearTimeout(heardTimer.current);
      heardTimer.current = setTimeout(() => {
        heardTimer.current = null;
        submit(text, true);
      }, HEARD_SHOWN_MS);
    },
    [submit],
  );
  const voice = useVoice(onHeard);
  useEffect(() => {
    speakRef.current = voice.speak;
  }, [voice.speak]);
  useEffect(
    () => () => {
      if (heardTimer.current) clearTimeout(heardTimer.current);
    },
    [],
  );

  function onDraftChange(text: string) {
    voice.cancelSpeech(); // typing stops Genie talking
    if (heardTimer.current) {
      clearTimeout(heardTimer.current); // and the heard words wait to be sent by hand
      heardTimer.current = null;
    }
    setDraft(text);
  }

  const onPlaced = useCallback((order: Order) => append({ type: "order", order }), [append]);

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    submit(draft);
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit(draft);
    }
  }

  async function onReset() {
    setResetting(true);
    setResetError(null);
    try {
      await chat.reset();
      status.clear();
    } catch (e) {
      setResetError(e instanceof ApiError ? e.message : "Couldn't clear the chat.");
    } finally {
      setResetting(false);
    }
  }

  const preview = activePreview(chat.turns);
  const lastIndex = chat.turns.length - 1;
  /** Status lines sit after the turns there were when they arrived. */
  const linesAfter = (count: number) =>
    status.lines
      .filter((l) => Math.min(l.after, chat.turns.length) === count)
      .map((l) => (
        <li key={`${l.order_id}-${l.status}`} data-testid="status-line" className="text-sm text-muted">
          {l.text}
        </li>
      ));

  return (
    <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
      <div className="flex max-w-[48rem] min-w-0 flex-1 flex-col">
        <PageHeading title="Chat with Genie" lede="Tell Genie what you feel like eating. Nothing is ordered until you confirm.">
          <Button variant="secondary" onClick={onReset} busy={resetting} disabled={blocked || chat.turns.length === 0}>
            New chat
          </Button>
        </PageHeading>
        <FormError>{resetError}</FormError>
        {chat.loadError && (
          <div className="mb-4 flex flex-col items-start gap-2">
            <FormError>{chat.loadError}</FormError>
            <Button variant="secondary" onClick={chat.reload}>
              Try again
            </Button>
          </div>
        )}
        {chat.loading && <p className="text-sm text-muted">Loading the conversation…</p>}
        {!chat.loading && chat.turns.length === 0 && !chat.loadError && (
          <div className="flex flex-col gap-3">
            <OpeningChips chips={opening} disabled={blocked} onPick={submit} />
            <p className="text-sm text-muted">Try “a light veg dinner under ₹300” or “my usual dosa”.</p>
          </div>
        )}

        <ol role="log" aria-label="Conversation" aria-live="polite" className="flex flex-col gap-6 pb-6">
          <LiveOrders value={liveOrders}>
            {linesAfter(0)}
            {chat.turns.map((turn, i) => (
              <Fragment key={turn.key}>
                <TurnView
                  turn={turn}
                  latest={i === lastIndex}
                  live={streaming && i === lastIndex}
                  streaming={streaming}
                  activePreview={preview}
                  onSend={submit}
                  onPlaced={onPlaced}
                />
                {linesAfter(i + 1)}
              </Fragment>
            ))}
          </LiveOrders>
        </ol>
        <div ref={end} />

        <form onSubmit={onSubmit} className="sticky bottom-0 flex items-end gap-2 border-t border-line bg-canvas py-3">
          <label htmlFor="genie-message" className="sr-only">
            Message Genie
          </label>
          <textarea
            id="genie-message"
            ref={input}
            rows={2}
            value={draft}
            maxLength={MAX_MESSAGE_CHARS}
            disabled={blocked}
            onChange={(e) => onDraftChange(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Message Genie (Enter to send, Shift+Enter for a new line)"
            className="min-h-11 flex-1 resize-y rounded-control border border-line bg-surface px-3 py-2 text-base disabled:bg-canvas"
          />
          {voice.supported && (
            <MicButton listening={voice.listening} disabled={blocked} onStart={voice.start} onStop={voice.stop} />
          )}
          <Button type="submit" busy={streaming} disabled={blocked || !draft.trim()}>
            Send
          </Button>
        </form>
        {voice.supported && (
          <p role="status" className="min-h-5 text-sm text-muted">
            {voice.listening ? "Listening…" : voice.error}
          </p>
        )}
      </div>
      <div className="lg:sticky lg:top-6 lg:w-80 lg:shrink-0">
        <CartPanel cart={live.cart} orders={live.orders} connected={live.connected} onCart={live.offerCart} />
      </div>
    </div>
  );
}
