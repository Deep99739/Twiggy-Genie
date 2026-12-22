import { Fragment, useCallback, useEffect, useMemo, useRef } from "react";
import { useLocation, useNavigate } from "react-router";
import { CartPanel } from "../components/cart-panel";
import { TurnView } from "../components/chat/message";
import { Composer } from "../components/composer";
import { OpeningChips } from "../components/opening-chips";
import { Button } from "../components/ui/button";
import { FormError, LoadError } from "../components/ui/notice";
import { takeAsk } from "../lib/ask";
import { useAuth } from "../lib/auth";
import { useCartReview } from "../lib/cart-review";
import type { Order } from "../lib/genie-types";
import { useLive } from "../lib/live";
import { openingChips, suggestionChips } from "../lib/opening-chips";
import { sessionStore } from "../lib/status-lines";
import { useTitle } from "../lib/title";
import { previewStatuses, useChatReset, useGenieChat } from "../lib/use-genie-chat";
import { useStatusLines } from "../lib/use-order-tracking";
import { useSuggestions } from "../lib/use-suggestions";
import { useUsual } from "../lib/use-usual";
import { useVoiceComposer } from "../lib/use-voice-composer";

const START_GROUP = "Start a group order";

/** Ordering by asking: the conversation, with the live cart beside it. */
export function ChatPage() {
  useTitle("Order");
  const chat = useGenieChat();
  const live = useLive();
  const navigate = useNavigate();
  const { user } = useAuth();
  const input = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLLIElement>(null);
  const { send, append, streaming } = chat;
  const blocked = streaming || chat.loading;
  const status = useStatusLines(user?.user_id ?? "", chat.turns, chat.loading, live.orders);
  const { usual } = useUsual();
  const suggestions = useSuggestions();
  const opening = useMemo(() => openingChips(usual, suggestionChips(suggestions)), [usual, suggestions]);
  const composer = useVoiceComposer(send, blocked);
  const newChat = useChatReset(chat.reset, status.clear);
  const previews = useMemo(() => previewStatuses(chat.turns), [chat.turns]);
  const review = useCartReview(live.cart);
  useReviewOnArrival(live.cart !== null, review.start);
  useAskFromHome(!chat.loading && !chat.loadError, composer.submit);

  useEffect(() => {
    if (chat.turns.length > 0) end.current?.scrollIntoView({ block: "end" });
  }, [chat.turns, status.lines.length]);

  // Back to the box once a reply finishes (it is disabled while one streams).
  const wasStreaming = useRef(false);
  useEffect(() => {
    if (wasStreaming.current && !streaming && document.activeElement === document.body) input.current?.focus();
    wasStreaming.current = streaming;
  }, [streaming]);

  const onPlaced = useCallback((order: Order) => append({ type: "order", order }), [append]);
  const onCartPlaced = useCallback(
    (order: Order) => navigate(`/orders/${encodeURIComponent(order.order_id)}`),
    [navigate],
  );

  const lastIndex = chat.turns.length - 1;
  const started = chat.turns.length > 0;
  const starting = !started && !chat.loading && !chat.loadError;
  const beside = started || (live.cart !== null && live.cart.lines.length > 0);

  /** Status lines sit after the turns there were when they arrived. */
  const linesAfter = (count: number) =>
    status.lines
      .filter((l) => Math.min(l.after, chat.turns.length) === count)
      .map((l) => (
        <li key={`${l.order_id}-${l.status}`} data-testid="status-line" className="text-muted">
          {l.text}
        </li>
      ));

  return (
    <div
      className={`wrap flex flex-1 flex-col ${beside ? "nav:grid nav:grid-cols-[minmax(0,1fr)_24rem] nav:items-start nav:gap-10" : ""}`}
    >
      <h1 className="sr-only">Chat with Genie</h1>
      <div
        className={
          started
            ? "max-nav:contents nav:flex nav:min-h-[calc(100dvh-4.5rem)] nav:flex-col"
            : "mx-auto flex w-full max-w-[52rem] flex-col gap-8 pt-8 pb-10 nav:pt-[9vh] nav:pb-16"
        }
      >
        {starting && (
          <h2 className="text-center text-4xl leading-[1.1] font-[650] tracking-[-0.03em] nav:text-5xl">
            What do you feel like eating?
          </h2>
        )}
        {started && (
          <div className="flex justify-end pt-3">
            <Button variant="quiet" className="-mr-3" onClick={newChat.reset} busy={newChat.resetting} disabled={blocked}>
              New chat
            </Button>
          </div>
        )}
        {newChat.error && <FormError>{newChat.error}</FormError>}
        {chat.loadError && <LoadError onRetry={chat.reload}>{chat.loadError}</LoadError>}
        {chat.loading && <p className="text-muted">Loading the conversation…</p>}

        <ol
          role="log"
          aria-label="Conversation"
          aria-live="polite"
          onClickCapture={composer.interrupt}
          className={started ? "flex flex-col gap-10 pt-2 pb-8 nav:flex-1" : "sr-only"}
        >
          {linesAfter(0)}
          {chat.turns.map((turn, i) => (
            <Fragment key={turn.key}>
              <TurnView
                turn={turn}
                latest={i === lastIndex}
                live={streaming && i === lastIndex}
                streaming={streaming}
                previews={previews}
                onSend={composer.submit}
                onPlaced={onPlaced}
              />
              {linesAfter(i + 1)}
            </Fragment>
          ))}
          <li ref={end} aria-hidden="true" className="-mt-10 h-px scroll-mb-44" />
        </ol>

        <div
          className={
            started
              ? "z-10 bg-canvas pt-1 pb-3 max-nav:sticky max-nav:bottom-[calc(3.75rem+env(safe-area-inset-bottom))] max-nav:order-2 max-nav:mt-auto nav:sticky nav:bottom-0 nav:pb-7"
              : "mx-auto w-full max-w-[44rem]"
          }
        >
          <Composer composer={composer} blocked={blocked} streaming={streaming} inputRef={input} />
        </div>

        {starting && (
          <>
            <OpeningChips chips={opening} disabled={blocked} onPick={composer.submit} />
            <div className="grid gap-1 text-center text-muted">
              <p>Try “a light veg dinner under ₹300” or “my usual dosa”.</p>
              <p>
                Ordering with friends?{" "}
                <button type="button" className="link min-h-11 text-ink" onClick={() => composer.submit(START_GROUP)}>
                  {START_GROUP}
                </button>
              </p>
            </div>
          </>
        )}
      </div>
      <CartPanel
        cart={live.cart}
        orders={live.orders}
        connected={live.connected}
        review={review}
        asking={[...previews.values()].includes("active")}
        waiting={streaming}
        onCart={live.offerCart}
        onPlaced={onCartPlaced}
        className={
          beside
            ? "max-nav:order-1 max-nav:mb-6 max-nav:has-[.plate-served]:mt-28 nav:sticky nav:top-6 nav:mt-16 nav:has-[.plate-served]:mt-32"
            : "mx-auto w-full max-w-[24rem] pb-12"
        }
      />
    </div>
  );
}

/** "Review order" on a menu leads here with `{ review: true }`: open the review once. */
function useReviewOnArrival(ready: boolean, start: () => Promise<void>): void {
  const location = useLocation();
  const navigate = useNavigate();
  const wanted = (location.state as { review?: unknown } | null)?.review === true;
  useEffect(() => {
    if (!wanted || !ready) return;
    navigate(location.pathname, { replace: true, state: null });
    void start();
  }, [wanted, ready, start, navigate, location.pathname]);
}

/** A request typed on the home page is sent once the conversation has loaded. */
function useAskFromHome(ready: boolean, submit: (text: string) => void): void {
  useEffect(() => {
    if (!ready) return;
    const ask = takeAsk(sessionStore());
    if (ask) submit(ask);
  }, [ready, submit]);
}
