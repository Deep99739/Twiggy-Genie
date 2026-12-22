import type { OpeningChip } from "../lib/opening-chips";
import { Plate } from "./ui/plate";

/** Ways to start an empty chat, each on a plate; clicking one sends its message. */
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
    <div role="group" aria-label="Ways to start" className={`grid gap-x-4 gap-y-7 nav:flex nav:justify-center nav:gap-6 ${chips.length === 3 ? "grid-cols-3" : "grid-cols-2"}`}>
      {chips.map((chip) => (
        <button
          key={chip.key}
          type="button"
          disabled={disabled}
          onClick={() => onPick(chip.message)}
          className="group flex min-w-0 flex-col items-center gap-3 rounded-card pb-2 text-center title-row disabled:cursor-wait nav:w-48"
        >
          <Plate
            name={chip.dish}
            size="large"
            sizes="11rem"
            className="aspect-square h-auto w-full max-w-44 transition-transform duration-300 ease-out-strong group-active:scale-[.97] [@media(hover:hover)_and_(pointer:fine)]:group-enabled:group-hover:rotate-12"
          />
          {chip.label}
        </button>
      ))}
    </div>
  );
}
