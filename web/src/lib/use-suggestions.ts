import { useEffect, useState } from "react";
import { api } from "./api";
import type { Suggestion, SuggestionsEnvelope } from "./types";

/** Suggestions for right now from GET /api/v1/suggestions; empty when they could not be
 * loaded (they are a shortcut, never in the way). */
export function useSuggestions(): Suggestion[] {
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);

  useEffect(() => {
    let live = true;
    api<SuggestionsEnvelope>("/api/v1/suggestions")
      .then((r) => live && setSuggestions(Array.isArray(r.suggestions) ? r.suggestions : []))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);

  return suggestions;
}
