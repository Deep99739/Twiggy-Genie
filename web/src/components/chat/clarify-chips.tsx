/** Genie's suggested answers to its one question; clicking one sends it as the reply. */
export function ClarifyChips({ chips, disabled, onPick }: { chips: string[]; disabled: boolean; onPick: (chip: string) => void }) {
  if (chips.length === 0) return null;
  return (
    <div role="group" aria-label="Suggested replies" className="flex flex-wrap gap-2">
      {chips.map((chip) => (
        <button
          key={chip}
          type="button"
          disabled={disabled}
          onClick={() => onPick(chip)}
          className="min-h-9 rounded-full border border-line bg-surface px-3 text-sm hover:border-ink/40 disabled:text-muted"
        >
          {chip}
        </button>
      ))}
    </div>
  );
}
