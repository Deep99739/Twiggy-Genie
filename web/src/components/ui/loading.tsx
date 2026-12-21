/** Shown while the session is being checked: the page frame, nothing that can jump. */
export function LoadingScreen() {
  return (
    <div className="grid min-h-dvh place-items-center" aria-busy="true">
      <span className="sr-only">Loading</span>
      <span aria-hidden="true" className="size-6 animate-spin rounded-full border-[3px] border-primary border-r-transparent" />
    </div>
  );
}
