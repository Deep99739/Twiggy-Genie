import type { ReactNode } from "react";
import type { Dish, Envelope, Order, Part, RestaurantHit, Turn } from "../../lib/genie-types";
import { groupFromResult, outsideProfileWarnings } from "../../lib/group";
import { isTrimmed } from "../../lib/results";
import { NOT_PLACED_WARNING, type PreviewStatus, claimsUnplacedOrder } from "../../lib/use-genie-chat";
import { RestaurantTiles } from "../restaurant-row";
import { Mark } from "../ui/brand";
import { ClarifyChips } from "./clarify-chips";
import { ConfirmCard } from "./confirm-card";
import { DishList } from "./dish-card";
import { GroupCard } from "./group-card";
import { ChatNotice } from "./notice";
import { OrderCard } from "./order-card";
import { ReplyText } from "./reply-text";
import { type TraceCall, ToolTrace } from "./tool-trace";

const MENU_DISHES_SHOWN = 6;

export interface TurnViewProps {
  turn: Turn;
  /** The last turn: its chips can still be answered. */
  latest: boolean;
  /** This turn is still streaming. */
  live: boolean;
  /** Any turn is streaming (cards wait for it). */
  streaming: boolean;
  /** Each preview's status: only the latest turn's last one can be confirmed. */
  previews: ReadonlyMap<Part, PreviewStatus>;
  onSend: (text: string) => void;
  onPlaced: (order: Order) => void;
}

function list<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}

interface ResultCardsProps {
  name: string;
  result: Envelope;
  /** A turn is streaming: cards that send wait for it. */
  streaming: boolean;
  onSend: (text: string) => void;
}

/** Cards for what a tool returned: restaurants, menu dishes, a blocked dish's alternatives,
 * a group order and the server's warnings about it. */
function ResultCards({ name, result, streaming, onSend }: ResultCardsProps) {
  if (isTrimmed(result)) return null; // an old turn's result, cut to {ok, code}
  if (name === "start_group_order" || name === "get_group_order") {
    const group = groupFromResult(result);
    if (group) return <GroupCard key={group.code} initial={group} disabled={streaming} onSend={onSend} />;
  }
  if (name === "lock_group_order" && result.ok) {
    return (
      <>
        {outsideProfileWarnings(result.messages).map((m, i) => (
          <ChatNotice key={i} tone="warning">
            {m.content}
          </ChatNotice>
        ))}
      </>
    );
  }
  if (name === "search_restaurants" && result.ok) {
    return <RestaurantTiles restaurants={list<RestaurantHit>(result.restaurants)} />;
  }
  if (name === "get_menu" && result.ok) {
    const dishes = list<Dish>(result.dishes).filter((d) => d.compatible);
    const restaurantId = (result.restaurant as { id?: unknown } | undefined)?.id;
    const about = (result.untrusted_content as { about?: unknown } | undefined)?.about;
    return (
      <div className="flex flex-col gap-3">
        {/* Restaurant-written text: plain text only, never markup or a link. */}
        {typeof about === "string" && about && (
          <p className="max-w-[38rem] text-muted">
            <span className="font-semibold">From the restaurant: </span>
            {about}
          </p>
        )}
        <DishList
          dishes={dishes.slice(0, MENU_DISHES_SHOWN)}
          label="Dishes that fit your diet"
          menu={typeof restaurantId === "string" ? { restaurantId, more: dishes.length - MENU_DISHES_SHOWN } : undefined}
        />
      </div>
    );
  }
  if (!result.ok && result.error?.details) {
    const alternatives = list<Dish>(result.error.details.safe_alternatives);
    return <DishList dishes={alternatives} label="Safe alternatives" />;
  }
  return null;
}

/** One exchange: what the user said, then Genie's reply as the stream showed it. */
export function TurnView({ turn, latest, live, streaming, previews, onSend, onPlaced }: TurnViewProps) {
  const ends = new Map<string, Extract<Part, { type: "tool_end" }>>();
  for (const part of turn.parts) if (part.type === "tool_end") ends.set(part.id, part);

  const reply: ReactNode[] = turn.parts.map((part, i) => {
    switch (part.type) {
      case "text":
        return <ReplyText key={i} text={part.text} />;
      case "tool_start": {
        const end = ends.get(part.id);
        const call: TraceCall = {
          id: part.id,
          name: part.name,
          input: part.input,
          end: end && { ok: end.ok, result: end.result, ms: end.ms },
        };
        return <ToolTrace key={i} call={call} />;
      }
      case "tool_end":
        return <ResultCards key={i} name={part.name} result={part.result} streaming={streaming} onSend={onSend} />;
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
          <ChatNotice key={i} tone={part.code === "connection_lost" || part.code === "refused" ? "warning" : "info"}>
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
        return null; // usage
    }
  });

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
        <div className="flex min-w-0 flex-col gap-4 nav:pt-1">
        <span className="sr-only">Genie:</span>
        {reply}
        {live && turn.parts.length === 0 && <p className="text-muted">Genie is thinking…</p>}
        {!live && claimsUnplacedOrder(turn.parts) && <ChatNotice tone="warning">{NOT_PLACED_WARNING}</ChatNotice>}
        </div>
      </div>
    </li>
  );
}
