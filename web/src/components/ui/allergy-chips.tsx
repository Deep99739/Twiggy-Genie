import { ALLERGENS } from "../../lib/profile";
import type { Allergen } from "../../lib/types";

interface AllergyChipsProps {
  chosen: ReadonlySet<Allergen>;
  onChange: (value: Allergen, on: boolean) => void;
  hint: string;
}

/** The allergy checkboxes, as chips that fill in when chosen. */
export function AllergyChips({ chosen, onChange, hint }: AllergyChipsProps) {
  return (
    <fieldset>
      <legend className="title-section">Allergies</legend>
      <p className="mt-1 text-muted">{hint}</p>
      <div className="mt-4 flex flex-wrap gap-2">
        {ALLERGENS.map((a) => (
          <label
            key={a.value}
            className="inline-flex min-h-11 cursor-pointer items-center rounded-full border border-line-strong px-4 font-medium transition-[transform,background-color,color] duration-150 ease-out-strong select-none active:scale-[.97] has-checked:border-ink has-checked:bg-ink has-checked:text-canvas has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-ink [@media(hover:hover)_and_(pointer:fine)]:not-has-checked:hover:bg-soft"
          >
            <input
              type="checkbox"
              checked={chosen.has(a.value)}
              onChange={(e) => onChange(a.value, e.target.checked)}
              className="mr-2.5 size-4 cursor-pointer appearance-none rounded-[5px] border-[1.5px] border-muted bg-center bg-no-repeat outline-none checked:border-canvas checked:bg-canvas checked:bg-[url('data:image/svg+xml,%3Csvg%20xmlns=%22http://www.w3.org/2000/svg%22%20viewBox=%220%200%2016%2016%22%3E%3Cpath%20d=%22M4%208.5l2.5%202.5L12%205.5%22%20fill=%22none%22%20stroke=%22%233a1410%22%20stroke-width=%222.2%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22/%3E%3C/svg%3E')]"
            />
            {a.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
