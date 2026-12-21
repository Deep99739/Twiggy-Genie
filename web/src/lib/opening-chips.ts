// The chips an empty chat opens with. The usual order comes first; other sources (the
// time-of-day suggestions) pass their own chips to `openingChips` after it.

import { formatRupees } from "./profile";
import type { Usual } from "./types";

export interface OpeningChip {
  key: string;
  /** What the chip shows. */
  label: string;
  /** What clicking it sends to Genie. */
  message: string;
}

export function usualChip(usual: Usual | null | undefined): OpeningChip | null {
  if (!usual) return null;
  return {
    key: "usual",
    label: `Your usual from ${usual.restaurant_name} · ${formatRupees(usual.total_now)}`,
    message: `my usual from ${usual.restaurant_name}`,
  };
}

export function openingChips(usual: Usual | null | undefined, others: readonly OpeningChip[] = []): OpeningChip[] {
  const first = usualChip(usual);
  return first ? [first, ...others] : [...others];
}
