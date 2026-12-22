// The chips an empty chat opens with. The usual order comes first, then up to three
// suggestions for the time of day and the weather (GET /api/v1/suggestions).

import { pictured } from "./dishes";
import { formatRupees } from "./profile";
import type { Suggestion, Usual } from "./types";

export const MAX_SUGGESTION_CHIPS = 3;

export interface OpeningChip {
  key: string;
  /** What the chip shows. */
  label: string;
  /** What clicking it sends to Genie. */
  message: string;
  /** The dish to picture it with; null for the empty plate. */
  dish: string | null;
}

export function usualChip(usual: Usual | null | undefined): OpeningChip | null {
  if (!usual) return null;
  return {
    key: "usual",
    label: `Your usual from ${usual.restaurant_name}, ${formatRupees(usual.total_now)}`,
    // Just "my usual": Genie knows which one, and a restaurant name is not the user's words.
    message: "my usual",
    dish: pictured(usual.lines.map((l) => l.name)),
  };
}

/** One chip per suggestion headline; clicking sends "Show me <headline>". */
export function suggestionChips(suggestions: readonly Suggestion[]): OpeningChip[] {
  return suggestions
    .map((s) => ({
      headline: typeof s?.headline === "string" ? s.headline.trim() : "",
      dish: pictured((s?.dishes ?? []).map((d) => (d as { name?: unknown } | null)?.name)),
    }))
    .filter(({ headline }) => headline !== "")
    .slice(0, MAX_SUGGESTION_CHIPS)
    .map(({ headline, dish }, i) => ({ key: `suggestion-${i}`, label: headline, message: `Show me ${headline}`, dish }));
}

export function openingChips(usual: Usual | null | undefined, others: readonly OpeningChip[] = []): OpeningChip[] {
  const first = usualChip(usual);
  return first ? [first, ...others] : [...others];
}
