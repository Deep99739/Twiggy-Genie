// The square food-type marks printed on Indian food packs: a dot for vegetarian food, a
// triangle for non-vegetarian. Egg gets an amber ring, so no two differ by colour alone.
const MARKS: Record<string, { colour: string; label: string }> = {
  veg: { colour: "var(--color-mark-veg)", label: "Vegetarian" },
  jain: { colour: "var(--color-mark-veg)", label: "Jain" },
  egg: { colour: "var(--color-mark-egg)", label: "Contains egg" },
  eggetarian: { colour: "var(--color-mark-egg)", label: "Eggetarian" },
  nonveg: { colour: "var(--color-mark-nonveg)", label: "Not vegetarian" },
};

/** The mark for a dish's or a diet's type. `labelled` reads it aloud, for places where the
 * type is not also written next to it. */
export function DietMark({ type, size = 16, labelled = false }: { type: string; size?: number; labelled?: boolean }) {
  const mark = MARKS[type];
  if (!mark) return labelled ? <span className="font-normal text-muted">{type}</span> : null;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 18 18"
      className="shrink-0"
      {...(labelled ? { role: "img", "aria-label": mark.label } : { "aria-hidden": true })}
    >
      <rect x="1" y="1" width="16" height="16" rx="3" fill="#fff" stroke={mark.colour} strokeWidth="1.8" />
      {type === "nonveg" && <path d="M9 4.6 13.4 12.6H4.6Z" fill={mark.colour} />}
      {type.startsWith("egg") && <circle cx="9" cy="9" r="3.4" fill="none" stroke={mark.colour} strokeWidth="2" />}
      {(type === "veg" || type === "jain") && <circle cx="9" cy="9" r="4" fill={mark.colour} />}
    </svg>
  );
}
