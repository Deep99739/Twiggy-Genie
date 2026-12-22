import type { OpeningChip } from "../lib/opening-chips";
import { DishPhoto } from "./ui/dish-photo";

/** Ways to start an empty chat, each a photo and what it asks for; clicking one sends it. */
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
    <div role="group" aria-label="Ways to start" className="grid grid-cols-2 gap-3 sm:flex sm:gap-4">
      {chips.map((chip) => (
        <button
          key={chip.key}
          type="button"
          disabled={disabled}
          onClick={() => onPick(chip.message)}
          className="group flex min-w-0 flex-col overflow-clip rounded-2xl border border-line bg-canvas text-left transition-[transform,border-color,box-shadow] duration-200 ease-out-strong hover:border-line-strong hover:shadow-lift active:scale-[.98] max-sm:last:odd:col-span-2 disabled:cursor-wait sm:max-w-64 sm:flex-1"
        >
          <span className="block w-full overflow-clip">
            <DishPhoto
              name={chip.dish}
              size="large"
              className="aspect-[4/3] w-full max-sm:group-last:group-odd:aspect-[8/3] transition-transform duration-500 ease-out-strong [@media(hover:hover)_and_(pointer:fine)]:group-enabled:group-hover:scale-[1.03]"
            />
          </span>
          <span className="title-row p-3.5">{chip.label}</span>
        </button>
      ))}
    </div>
  );
}
