import { ButtonLink } from "../components/ui/button";
import { Plate } from "../components/ui/plate";
import { useTitle } from "../lib/title";

/** Any address that is not a page. */
export function NotFoundPage() {
  useTitle("Page not found");
  return (
    <div className="wrap flex flex-1 flex-col items-center gap-3 pb-24 text-center">
      <Plate name={null} size="large" className="mt-[5vh] mb-5 size-[18rem] drop-shadow-[0_18px_20px_#3a141026]" />
      <h1 className="title-page">This page isn't here</h1>
      <p className="text-muted">This plate is empty. The link may be old or mistyped.</p>
      <ButtonLink to="/" className="mt-4">
        Go to the home page
      </ButtonLink>
    </div>
  );
}
