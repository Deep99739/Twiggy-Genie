import { PageHeading } from "../components/app-layout";
import { DishPhoto } from "../components/ui/dish-photo";
import { PHOTO_CREDITS, licenceUrl } from "../lib/photo-credits";

/** Who took each dish's photo, and under which licence. */
export function PhotosPage() {
  return (
    <div className="wrap pt-8 pb-20 nav:pt-10">
      <PageHeading
        title="Photo credits"
        lede="The dish photos come from people who share their work freely. Each is cropped, made smaller and lightly colour corrected. They show the dish, not a restaurant's own plate."
      />
      <ul className="grid gap-3 sm:grid-cols-2 nav:grid-cols-3">
        {PHOTO_CREDITS.map((c) => (
          <li key={c.dish} className="panel flex items-center gap-4 p-3">
            <DishPhoto name={c.dish} lazy className="size-18 rounded-xl" />
            <div className="min-w-0">
              <p className="font-semibold">{c.dish}</p>
              <p className="truncate text-[0.9375rem] text-muted">{c.author}</p>
              <p className="text-[0.9375rem] text-muted">
                <a href={c.source} target="_blank" rel="noreferrer" className="link">
                  Original<span className="sr-only"> photo of {c.dish}</span>
                </a>
                ,{" "}
                <a href={licenceUrl(c.licence)} target="_blank" rel="noreferrer" className="link">
                  {c.licence}
                </a>
              </p>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
