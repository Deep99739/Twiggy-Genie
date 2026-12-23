import type { ReactNode } from "react";
import type { Dish, Envelope, Order, Part, RestaurantHit, Turn } from "../../lib/genie-types";
import { foundDishes, lastFind, recalledDishes } from "../../lib/found-dishes";
import { groupFromResult, outsideProfileWarnings } from "../../lib/group";
import { isTrimmed } from "../../lib/results";
import { NOT_PLACED_WARNING, type PreviewStatus, claimsUnplacedOrder } from "../../lib/use-genie-chat";
import { RestaurantTiles } from "../restaurant-row";
import { Mark } from "../ui/brand";
import { ClarifyChips } from "./clarify-chips";
import { ConfirmCard } from "./confirm-card";
import { DishShelf } from "./dish-shelf";
import { GroupCard } from "./group-card";
import { ChatNotice } from "./notice";
import { OrderCard } from "./order-card";
import { ReplyText } from "./reply-text";
import { Thinking } from "./thinking";
import { ToolSteps, type TraceCall } from "./tool-trace";

export interface TurnViewProps {
  turn: Turn;
  /** The last turn: its chips can still be answered. */
  latest: boolean;
  /** This turn is still streaming. */
  live: boolean;
  /** Any turn is streaming: what sends a message or an order waits for it. */
  streaming: boolean;
  /** What the turns before it found, newest first. */
  earlier: readonly Part[];
  /** Each preview's status: only the latest turn's last one can be confirmed. */
  previews: ReadonlyMap<Part, PreviewStatus>;
  onSend: (text: string) => void;
  onPlaced: (order: Order) => void;
}

function list<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}

/** What a shelf of found dishes is called. */
function shelfLabel(name: string, result: Envelope): string {
  if (name === "get_suggestions") return "Ideas for right now";
  return result.scope === "other_cities" ? "Similar dishes near you" : "Dishes that fit your rules";
}

/** What a search, a menu or suggestions found: the dishes themselves, or the restaurants
 * when no single dish was asked for. */
function Found({ name, result, said }: { name: string; result: Envelope; said: string }) {
  const dishes = foundDishes(name, result, said);
  if (name === "search_restaurants" && dishes.length === 0) {
    return <RestaurantTiles restaurants={list<RestaurantHit>(result.restaurants)} />;
  }
  const menuId = name === "get_menu" ? (result.restaurant as { id?: unknown } | undefined)?.id : undefined;
  const about = result.about;
  return (
    <>
      {name === "get_menu" && typeof about === "string" && about && (
        <p className="max-w-[38rem] text-muted">{about}</p>
      )}
      <DishShelf
        dishes={dishes}
        label={shelfLabel(name, result)}
        menuOf={typeof menuId === "string" ? menuId : undefined}
      />
    </>
  );
}

/** The card for what a tool returned, or null: the dishes found, a blocked dish's
 * alternatives, a group order and the server's warnings about it. */
function resultCard(
  part: Extract<Part, { type: "tool_end" }>,
  { found, said, streaming, onSend }: { found: boolean; said: string; streaming: boolean; onSend: (text: string) => void },
): ReactNode {
  const { name, result } = part;
  if (isTrimmed(result)) return null; // an old turn's result, cut to {ok, code}
  if (name === "start_group_order" || name === "get_group_order") {
    const group = groupFromResult(result);
    if (group) return <GroupCard key={group.code} initial={group} disabled={streaming} onSend={onSend} />;
  }
  if (name === "lock_group_order" && result.ok) {
    const warnings = outsideProfileWarnings(result.messages);
    if (warnings.length === 0) return null;
    return warnings.map((m, i) => (
      <ChatNotice key={`${part.id}-${i}`} tone="warning">
        {m.content}
      </ChatNotice>
    ));
  }
  if (found) return <Found key={part.id} name={name} result={result} said={said} />;
  if (!result.ok && result.error?.details) {
    const alternatives = list<Dish>(result.error.details.safe_alternatives);
    if (alternatives.length > 0) return <DishShelf key={part.id} dishes={alternatives} label="Safe alternatives" />;
  }
  return null;
}

/** Notices about something the user may need to act on. */
const WARNINGS = new Set(["connection_lost", "interrupted", "outcome_unknown"]);

/** One exchange: what the user said, then Genie's reply as the stream showed it. */
export function TurnView({ turn, latest, live, streaming, earlier, previews, onSend, onPlaced }: TurnViewProps) {
  const ends = new Map<string, Extract<Part, { type: "tool_end" }>>();
  for (const part of turn.parts) if (part.type === "tool_end") ends.set(part.id, part);

  // Once the reply is whole, so that the cards move once and not at every word.
  const said = live ? "" : turn.parts.map((p) => (p.type === "text" ? p.text : "")).join(" ");
  const found = lastFind(turn.parts, said);
  const decided = turn.parts.some((p) => p.type === "preview" || p.type === "order" || p.type === "clarify");
  const recalled = found === null && !decided ? recalledDishes(earlier, said) : [];

  // Calls made one after another are drawn as one run of steps, until something else shows.
  const reply: ReactNode[] = [];
  let run: TraceCall[] = [];
  const endRun = () => {
    if (run.length > 0) reply.push(<ToolSteps key={`steps-${run[0]?.id}`} calls={run} />);
    run = [];
  };
  turn.parts.forEach((part, i) => {
    if (part.type === "tool_start") {
      const end = ends.get(part.id);
      run.push({ id: part.id, name: part.name, input: part.input, end: end && { ok: end.ok, result: end.result, ms: end.ms } });
      return;
    }
    const shown = view(part, i);
    if (shown === null) return;
    endRun();
    reply.push(shown);
  });
  endRun();

  function view(part: Part, i: number): ReactNode {
    switch (part.type) {
      case "text":
        return part.text.trim() ? <ReplyText key={i} text={part.text} /> : null;
      case "tool_end":
        return resultCard(part, { found: part.id === found, said, streaming, onSend });
      case "clarify":
        return latest && !live ? (
          <ClarifyChips key={i} chips={part.chips} disabled={streaming} onPick={onSend} />
        ) : null;
      case "preview":
        return (
          <ConfirmCard
            key={i}
            preview={part.preview}
            stage={part.stage}
            limit={part.limit}
            status={previews.get(part) ?? "earlier"}
            disabled={streaming}
            onPlaced={onPlaced}
            onRefresh={() => onSend("show me the updated order")}
          />
        );
      case "order":
        return <OrderCard key={part.order.order_id} order={part.order} />;
      case "notice":
        return (
          <ChatNotice key={i} tone={WARNINGS.has(part.code) ? "warning" : "info"}>
            {part.content}
          </ChatNotice>
        );
      case "error":
        return (
          <ChatNotice key={i} tone="error">
            {part.message}
          </ChatNotice>
        );
      default:
        return null; // usage, and a call's start (drawn in its run)
    }
  }

  // Waiting for words: nothing yet, or a call has just come back.
  const last = turn.parts.at(-1);
  const thinking = live && (last === undefined || last.type === "tool_end");

  return (
    <li className="flex flex-col gap-6">
      <div className="max-w-[84%] self-end rounded-[1.25rem_1.25rem_0.375rem_1.25rem] bg-ink px-4.5 py-2.5 font-medium text-canvas nav:max-w-[34rem]">
        <span className="sr-only">You: </span>
        <p data-testid="user-message" className="wrap-anywhere whitespace-pre-wrap">
          {turn.user_text}
        </p>
      </div>
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3.5 nav:grid-cols-[2rem_minmax(0,1fr)]">
        <Mark size={32} className="hidden nav:block" />
        <div className="flex min-w-0 flex-col gap-4 nav:pt-0.5">
          <span className="sr-only">Genie:</span>
          {reply}
          <DishShelf dishes={recalled} label="Dishes Genie mentions" />
          {thinking && <Thinking key={turn.parts.length} />}
          {!live && claimsUnplacedOrder(turn.parts) && <ChatNotice tone="warning">{NOT_PLACED_WARNING}</ChatNotice>}
        </div>
      </div>
    </li>
  );
}
