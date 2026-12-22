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
          className="min-h-11 rounded-full border border-line-strong px-4 font-medium transition-[transform,background-color] duration-150 ease-out-strong hover:bg-soft active:scale-[.97] disabled:text-muted"
        >
          {chip}
        </button>
      ))}
    </div>
  );
}
