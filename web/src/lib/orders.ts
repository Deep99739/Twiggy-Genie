// The Orders page's data: the most recent orders, newest first.

import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "./api";
import type { OrderSummary, OrdersEnvelope } from "./types";

export const ORDERS_SHOWN = 20; // the API's most per request

export async function loadOrders(): Promise<OrderSummary[]> {
  return (await api<OrdersEnvelope>(`/api/v1/orders?limit=${ORDERS_SHOWN}`)).orders;
}

export function useOrders() {
  const [orders, setOrders] = useState<OrderSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setOrders(await loadOrders());
    } catch (e) {
      setError(errorMessage(e, "Couldn't load your orders."));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return { orders, error, reload: load };
}
