import type { Diet } from "../../lib/types";

// The square food-type marks printed on Indian food packs: a dot for vegetarian food,
// a triangle for non-vegetarian. Egg gets the dot in amber. Decorative: the diet's
// name is always written next to it.
const COLOURS: Record<Diet, string> = {
  veg: "var(--color-mark-veg)",
  jain: "var(--color-mark-veg)",
  eggetarian: "var(--color-mark-egg)",
  nonveg: "var(--color-mark-nonveg)",
};

export function DietMark({ diet, size = 18 }: { diet: Diet; size?: number }) {
  const colour = COLOURS[diet];
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 18 18" className="shrink-0">
      <rect x="1" y="1" width="16" height="16" rx="2" fill="#fff" stroke={colour} strokeWidth="1.6" />
      {diet === "nonveg" ? <path d="M9 4.6 13.4 12.6H4.6Z" fill={colour} /> : <circle cx="9" cy="9" r="4" fill={colour} />}
    </svg>
  );
}
