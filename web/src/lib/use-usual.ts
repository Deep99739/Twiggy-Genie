import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import type { OrdersEnvelope, Usual } from "./types";

/** The signed-in user's usual order from GET /api/v1/orders; null when there is none,
 * memory is off, or it could not be loaded (it is a shortcut, never in the way). */
export function useUsual() {
  const [usual, setUsual] = useState<Usual | null>(null);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(async () => {
    try {
      setUsual((await api<OrdersEnvelope>("/api/v1/orders?limit=1")).usual ?? null);
    } catch {
      setUsual(null);
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return { usual, loaded, reload: load };
}
