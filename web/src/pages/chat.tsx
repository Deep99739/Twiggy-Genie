import { History, SquarePen } from "lucide-react";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router";
import { useFrame } from "../components/app-layout";
import { CartPanel } from "../components/cart-panel";
import { ChatDrawer, ChatList } from "../components/chat-list";
import { TurnView } from "../components/chat/message";
import { ChatNotice } from "../components/chat/notice";
import { Composer } from "../components/composer";
import { OpeningChips } from "../components/opening-chips";
import { Mark } from "../components/ui/brand";
import { Button, IconButton } from "../components/ui/button";
import { LoadError } from "../components/ui/notice";
import { api } from "../lib/api";
import { takeAsk } from "../lib/ask";
import { useAuth } from "../lib/auth";
import { useCartReview } from "../lib/cart-review";
import { chatPath, NEW_CHAT, useChats } from "../lib/chats";
import type { Order, Part, Turn } from "../lib/genie-types";
import { useLive } from "../lib/live";
import { openingChips, suggestionChips } from "../lib/opening-chips";
import { sessionStore } from "../lib/status-lines";
import { useTitle } from "../lib/title";
import type { Profile, ProfileEnvelope } from "../lib/types";
import { previewStatuses, useGenieChat } from "../lib/use-genie-chat";
import { useStatusLines } from "../lib/use-order-tracking";
import { useSuggestions } from "../lib/use-suggestions";
import { useUsual } from "../lib/use-usual";
import { useVoiceComposer } from "../lib/use-voice-composer";

const NOTHING: readonly Part[] = [];
const START_GROUP = "Start a group order";

/** Ordering by asking: the conversation, with earlier ones on one side and the live cart on
 * the other. */
export function ChatPage() {
  useTitle("Order");
  const { chatId: wanted } = useParams();
  const navigate = useNavigate();
  const { profile, profileSaved } = useFrame();
  // A new chat gets an address of its own once the server has named it.
  const onStarted = useCallback(
    (id: string) => {
      if (wanted === NEW_CHAT) navigate(chatPath(id), { replace: true });
    },
    [wanted, navigate],
  );
  const chat = useGenieChat(wanted, onStarted);
  const live = useLive();
  const { user } = useAuth();
  const input = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLLIElement>(null);
  const { send, append, streaming, chatId, startNew, stop } = chat;
  const { chats, remove } = useChats(`${chatId} ${streaming}`);
  const [listing, setListing] = useState(false);
  const blocked = streaming || chat.loading;
  const status = useStatusLines(user?.user_id ?? "", chat.turns, chat.loading, live.orders);
  const { usual } = useUsual();
  const suggestions = useSuggestions();
  const opening = useMemo(() => openingChips(usual, suggestionChips(suggestions)), [usual, suggestions]);
  const composer = useVoiceComposer(send, blocked);
  const previews = useMemo(() => previewStatuses(chat.turns), [chat.turns]);
  const earlier = useEarlierFinds(chat.turns, streaming);
  const review = useCartReview(live.cart);
  useProfileGenieChanged(chat.turns, streaming, profileSaved);
  useReviewOnArrival(live.cart !== null, review.start);
  useAskFromHome(!chat.loading, startNew, composer.submit);

  useEffect(() => {
    if (chat.turns.length > 0) end.current?.scrollIntoView({ block: "end" });
  }, [chat.turns, status.lines.length, streaming]);

  // Back to the box once a reply finishes, if the focus was on something that has gone.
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

  function onNew() {
    setListing(false);
    startNew(); // at once: the address follows a moment later
    navigate(chatPath());
    input.current?.focus();
  }

  async function onDelete(id: string) {
    await remove(id);
    if (id === chatId) navigate(chatPath());
  }

  const list = { chats, current: chatId, waiting: streaming, onNew, onDelete };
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
    <div className="wrap-wide flex flex-1 flex-col max-nav:bg-canvas nav:grid nav:h-[calc(100dvh-4rem-1px)] nav:min-h-[36rem] nav:flex-none nav:grid-cols-[minmax(0,1fr)_21rem] nav:gap-5 nav:py-5 xl:grid-cols-[15rem_minmax(0,1fr)_22rem]">
      <div className="hidden min-h-0 flex-col xl:flex">
        <ChatList {...list} />
      </div>
      {listing && <ChatDrawer {...list} onClose={() => setListing(false)} />}
      {/* On wide screens the conversation scrolls inside its panel, with the message box
          always at the foot. On a phone the page scrolls, and the cart comes after it. */}
      <div className="max-nav:contents nav:flex nav:min-h-0 nav:flex-col nav:overflow-clip nav:rounded-card nav:border nav:border-line nav:bg-canvas nav:shadow-panel">
        <div className="flex min-h-14 shrink-0 items-center justify-between gap-3 nav:border-b nav:border-line nav:px-5">
          <h1 className="flex items-center gap-2.5 font-semibold">
            <Mark size={24} className="nav:hidden" />
            Chat with Genie
          </h1>
          <div className="-mr-3 flex items-center xl:hidden">
            {started && (
              <Button variant="quiet" onClick={onNew}>
                <SquarePen aria-hidden="true" size={18} strokeWidth={1.75} />
                <span className="max-[24rem]:sr-only">New chat</span>
              </Button>
            )}
            {chats.length > 0 && (
              <IconButton aria-label="Your chats" aria-haspopup="dialog" onClick={() => setListing(true)}>
                <History aria-hidden="true" size={20} strokeWidth={1.75} />
              </IconButton>
            )}
          </div>
        </div>

        <div className="max-nav:contents nav:flex nav:min-h-0 nav:flex-1 nav:flex-col nav:overflow-y-auto nav:overscroll-contain nav:px-6 nav:*:mx-auto nav:*:w-full nav:*:max-w-[46rem]">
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
                  earlier={earlier[i] ?? NOTHING}
                  previews={previews}
                  onSend={composer.submit}
                  onPlaced={onPlaced}
                />
                {linesAfter(i + 1)}
              </Fragment>
            ))}
            <li ref={end} aria-hidden="true" className="-mt-9 h-px max-nav:scroll-mb-60 nav:scroll-mb-9" />
          </ol>
        </div>

        <div className="chat-foot relative z-10 bg-canvas max-nav:sticky max-nav:bottom-[calc(3.75rem+env(safe-area-inset-bottom))] max-nav:order-2 max-nav:mt-auto max-nav:pt-1 max-nav:pb-3 nav:shrink-0 nav:px-6 nav:pt-1 nav:pb-5">
          <div className="mx-auto flex w-full flex-col gap-2 nav:max-w-[48rem]">
            {chat.problem && <ChatNotice tone="warning">{chat.problem}</ChatNotice>}
            <Composer
              composer={composer}
              loading={chat.loading}
              streaming={streaming}
              stopping={chat.stopping}
              onStop={() => void stop()}
              inputRef={input}
              profile={profile}
            />
          </div>
        </div>
      </div>
      <CartPanel
        cart={live.cart}
        orders={live.orders}
        connected={live.connected}
        review={review}
        allergies={profile?.allergens ?? []}
        asking={[...previews.values()].includes("active")}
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

/** A request typed on the home page starts a chat of its own. */
function useAskFromHome(ready: boolean, startNew: () => void, submit: (text: string) => void): void {
  useEffect(() => {
    if (!ready) return;
    const ask = takeAsk(sessionStore());
    if (!ask) return;
    startNew();
    submit(ask);
  }, [ready, startNew, submit]);
}

/** For each turn, what the turns before it found, newest first. Read again when a turn starts
 * or ends, not at every word of one. */
function useEarlierFinds(turns: Turn[], streaming: boolean): (readonly Part[])[] {
  const now = useRef(turns);
  now.current = turns;
  return useMemo(() => {
    let before: readonly Part[] = NOTHING;
    return now.current.map((turn) => {
      const mine = before;
      before = [...turn.parts.filter((p) => p.type === "tool_end").reverse(), ...before];
      return mine;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [turns.length, streaming]);
}

/** "I'm allergic to eggs" said in the chat changes the profile: show the rules as they are now. */
function useProfileGenieChanged(turns: Turn[], streaming: boolean, saved: (profile: Profile) => void) {
  const changes = turns.flatMap((t) => t.parts).filter((p) => p.type === "notice" && p.code === "allergens_added").length;
  const seen = useRef<number | null>(null);
  useEffect(() => {
    const before = seen.current;
    seen.current = changes;
    if (before === null || changes <= before || !streaming) return;
    let current = true;
    api<ProfileEnvelope>("/api/v1/profile")
      .then((r) => current && saved(r.profile))
      .catch(() => undefined); // the server holds every order to it either way
    return () => {
      current = false;
    };
  }, [changes, streaming, saved]);
}
