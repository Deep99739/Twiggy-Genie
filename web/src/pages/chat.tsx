import { SquarePen } from "lucide-react";
import { Fragment, useCallback, useEffect, useMemo, useRef } from "react";
import { useLocation, useNavigate } from "react-router";
import { CartPanel } from "../components/cart-panel";
import { TurnView } from "../components/chat/message";
import { Composer } from "../components/composer";
import { OpeningChips } from "../components/opening-chips";
import { Mark } from "../components/ui/brand";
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

  /** Status lines sit after the turns there were when they arrived. */
  const linesAfter = (count: number) =>
    status.lines
      .filter((l) => Math.min(l.after, chat.turns.length) === count)
      .map((l) => (
        <li key={`${l.order_id}-${l.status}`} data-testid="status-line" className="rounded-control bg-soft px-4 py-2.5 text-[0.9375rem]">
          {l.text}
        </li>
      ));

  return (
    <div className="wrap flex flex-1 flex-col max-nav:bg-canvas nav:grid nav:h-[calc(100dvh-4rem-1px)] nav:min-h-[36rem] nav:flex-none nav:grid-cols-[minmax(0,1fr)_23rem] nav:gap-5 nav:py-5">
      {/* On wide screens the conversation scrolls inside its panel, with the message box
          always at the foot. On a phone the page scrolls, and the cart comes after it. */}
      <div className="max-nav:contents nav:flex nav:min-h-0 nav:flex-col nav:overflow-clip nav:rounded-card nav:border nav:border-line nav:bg-canvas nav:shadow-panel">
        <div className="flex min-h-14 shrink-0 items-center justify-between gap-3 nav:border-b nav:border-line nav:px-5">
          <h1 className="flex items-center gap-2.5 font-semibold">
            <Mark size={24} className="nav:hidden" />
            Chat with Genie
          </h1>
          {started && (
            <Button variant="quiet" className="-mr-3" onClick={newChat.reset} busy={newChat.resetting} disabled={blocked}>
              {!newChat.resetting && <SquarePen aria-hidden="true" size={18} strokeWidth={1.75} />}
              New chat
            </Button>
          )}
        </div>

        <div className="max-nav:contents nav:flex nav:min-h-0 nav:flex-1 nav:flex-col nav:overflow-y-auto nav:overscroll-contain nav:px-5">
          {newChat.error && (
            <div className="py-3">
              <FormError>{newChat.error}</FormError>
            </div>
          )}
          {chat.loadError && (
            <div className="py-5">
              <LoadError onRetry={chat.reload}>{chat.loadError}</LoadError>
            </div>
          )}
          {chat.loading && <p className="py-6 text-muted">Loading the conversation…</p>}
          {starting && (
            <div className="my-auto flex flex-col gap-7 py-8">
              <div>
                <h2 className="text-[2rem] leading-[1.1] font-[650] tracking-[-0.03em] nav:text-[2.5rem]">What do you feel like eating?</h2>
                <p className="mt-3 text-muted">Try “a light veg dinner under ₹300” or “my usual dosa”.</p>
              </div>
              <OpeningChips chips={opening} disabled={blocked} onPick={composer.submit} />
              <p className="text-muted">
                Ordering with friends?{" "}
                <button type="button" className="link min-h-11 text-ink" onClick={() => composer.submit(START_GROUP)}>
                  {START_GROUP}
                </button>
              </p>
            </div>
          )}

          <ol
            role="log"
            aria-label="Conversation"
            aria-live="polite"
            onClickCapture={composer.interrupt}
            className={started ? "flex flex-col gap-9 pt-6 pb-8" : "sr-only"}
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
            <li ref={end} aria-hidden="true" className="-mt-9 h-px max-nav:scroll-mb-44" />
          </ol>
        </div>

        <div className="z-10 bg-canvas max-nav:sticky max-nav:bottom-[calc(3.75rem+env(safe-area-inset-bottom))] max-nav:order-2 max-nav:mt-auto max-nav:pt-1 max-nav:pb-3 nav:shrink-0 nav:px-5 nav:pt-1 nav:pb-5">
          <Composer composer={composer} blocked={blocked} streaming={streaming} inputRef={input} />
        </div>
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
        className="max-nav:order-1 max-nav:mb-6 nav:min-h-0"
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
