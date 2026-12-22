import {
  BookOpen,
  ChevronDown,
  CircleAlert,
  type LucideIcon,
  MapPin,
  ReceiptText,
  RotateCcw,
  Search,
  ShoppingBag,
  Sparkles,
  Users,
  Wrench,
} from "lucide-react";
import type { Envelope } from "../../lib/genie-types";
import { type TraceState, toolLabel } from "./labels";

export interface TraceCall {
  id: string;
  name: string;
  input: Record<string, unknown>;
  /** Absent while the call is running. */
  end?: { ok: boolean; result: Envelope; ms: number };
}

const ICONS: Record<string, LucideIcon> = {
  search_restaurants: Search,
  get_menu: BookOpen,
  get_suggestions: Sparkles,
  add_to_cart: ShoppingBag,
  update_cart_item: ShoppingBag,
  view_cart: ShoppingBag,
  preview_order: ReceiptText,
  place_order: ReceiptText,
  list_orders: ReceiptText,
  reorder: RotateCcw,
  track_order: MapPin,
  start_group_order: Users,
  get_group_order: Users,
  lock_group_order: Users,
};

/** The calls Genie made one after another, as steps down a line. */
export function ToolSteps({ calls }: { calls: readonly TraceCall[] }) {
  return (
    <div className="grid min-w-0 justify-items-start">
      {calls.map((call, i) => (
        <ToolTrace key={call.id} call={call} joined={i < calls.length - 1} />
      ))}
    </div>
  );
}

/** One tool call as a line of plain words; opening it shows the input, result and time. */
function ToolTrace({ call, joined }: { call: TraceCall; joined: boolean }) {
  const state: TraceState = !call.end ? "running" : call.end.ok ? "done" : "error";
  const label = toolLabel(call.name, call.input, state, call.end?.result);
  const Icon = state === "error" ? CircleAlert : (ICONS[call.name] ?? Wrench);
  return (
    <details data-testid="tool-trace" className="group relative w-full min-w-0">
      {joined && <span aria-hidden="true" className="absolute top-8 bottom-0 left-3.5 w-px bg-line-strong" />}
      <summary
        className={`inline-flex min-h-9 items-center gap-3 rounded-lg pr-1 text-[0.9375rem] select-none [&::-webkit-details-marker]:hidden ${state === "error" ? "text-danger" : "text-muted hover:text-ink"}`}
        aria-busy={state === "running" || undefined}
      >
        <span
          aria-hidden="true"
          className={`relative grid size-7 shrink-0 place-items-center rounded-full ${state === "error" ? "bg-danger-soft" : state === "done" ? "bg-ok-soft text-ok" : "bg-cream text-ink"}`}
        >
          <Icon size={14} strokeWidth={2} />
          {state === "running" && (
            <span className="absolute inset-0 animate-spin rounded-full border-2 border-tomato border-r-transparent border-b-transparent" />
          )}
        </span>
        {label}
        <ChevronDown
          aria-hidden="true"
          size={16}
          className="shrink-0 transition-transform duration-150 ease-out-strong group-open:rotate-180"
        />
      </summary>
      <div className="mt-1 mb-3 ml-10 flex flex-col gap-3 rounded-control border border-line bg-soft p-4 text-sm">
        <p className="font-mono text-muted">{call.name}</p>
        <div>
          <p className="font-semibold">Input</p>
          <pre data-testid="trace-input" className="overflow-x-auto whitespace-pre-wrap break-all font-mono">
            {JSON.stringify(call.input, null, 2)}
          </pre>
        </div>
        {call.end && (
          <>
            <div>
              <p className="font-semibold">Result</p>
              <pre data-testid="trace-result" className="max-h-64 overflow-auto whitespace-pre-wrap break-all font-mono">
                {JSON.stringify(call.end.result, null, 2)}
              </pre>
            </div>
            <p className="text-muted">{call.end.ms} ms</p>
          </>
        )}
      </div>
    </details>
  );
}
