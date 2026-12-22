import { useNavigate } from "react-router";
import { PageHeading } from "../components/app-layout";
import { ProfileForm } from "../components/profile-form";
import { LoadError } from "../components/ui/notice";
import { DishPhoto } from "../components/ui/dish-photo";
import { useAuth } from "../lib/auth";
import { fitProblem, splitDishName } from "../lib/dishes";
import { SAMPLE_DISHES } from "../lib/showcase";
import type { Allergen, Diet } from "../lib/types";
import { useProfile } from "../lib/use-profile";

export function OnboardingPage() {
  const { refresh } = useAuth();
  const navigate = useNavigate();
  const { profile, error, reload } = useProfile();

  return (
    <div className="wrap pt-8 pb-20 nav:pt-10">
      <PageHeading title="What can you eat?" lede="Twiggy follows this on every order. You can change it later in Settings." />
      {error && <LoadError onRetry={reload}>{error}</LoadError>}
      {profile && (
        <ProfileForm
          profile={profile}
          mode="onboarding"
          onSaved={async () => {
            await refresh();
            navigate("/chat", { replace: true });
          }}
          beside={(diet, allergens) => <WhatThisChanges diet={diet} allergens={allergens} />}
        />
      )}
    </div>
  );
}

/** Six real dishes checked against the choices as they are made. */
function WhatThisChanges({ diet, allergens }: { diet: Diet | null; allergens: ReadonlySet<Allergen> }) {
  return (
    <aside aria-labelledby="fit-title" className="card nav:sticky nav:top-6">
      <h2 id="fit-title" className="title-section mb-6">
        What this changes
      </h2>
      <ul className="grid grid-cols-2 gap-x-4 gap-y-7">
        {SAMPLE_DISHES.map((dish) => {
          const problem = fitProblem(dish, diet, allergens);
          // Before there is a diet, nothing can be said to fit; the space is kept.
          const verdict = problem ?? (diet === null ? "\u00a0" : "Fits you");
          return (
            <li key={dish.dish_id} className="flex flex-col items-center text-center">
              <DishPhoto
                name={dish.name}
                className={`mb-3 size-28 rounded-2xl transition-[opacity,scale,filter] duration-250 ease-out-strong ${problem ? "scale-[.9] opacity-40 grayscale" : ""}`}
              />
              <span className="font-semibold">{splitDishName(dish.name).base}</span>
              <span className={problem ? "text-danger" : "text-ok"}>{verdict}</span>
            </li>
          );
        })}
      </ul>
    </aside>
  );
}
