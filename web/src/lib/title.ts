import { useEffect } from "react";

/** The browser tab's title while a page is open: "Orders, Twiggy". */
export function useTitle(page: string): void {
  useEffect(() => {
    const before = document.title;
    document.title = page ? `${page}, Twiggy` : "Twiggy";
    return () => {
      document.title = before;
    };
  }, [page]);
}
