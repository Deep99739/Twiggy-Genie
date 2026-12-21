import type { OpeningChip } from "../lib/opening-chips";

/** Ways to start an empty chat; clicking one sends its message. */
export function OpeningChips({
  chips,
  disabled,
  onPick,
}: {
  chips: readonly OpeningChip[];
  disabled: boolean;
  onPick: (message: string) => void;
}) {
  if (chips.length === 0) return null;
  return (
    <div role="group" aria-label="Ways to start" className="flex flex-wrap gap-2">
      {chips.map((chip) => (
        <button
          key={chip.key}
          type="button"
          disabled={disabled}
          onClick={() => onPick(chip.message)}
          className="min-h-9 rounded-full border border-line bg-surface px-3 text-sm hover:border-ink/40 disabled:text-muted"
        >
          {chip.label}
        </button>
      ))}
    </div>
  );
}
