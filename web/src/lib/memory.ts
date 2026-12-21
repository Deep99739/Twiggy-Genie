import type { Usual } from "./types";

/** "1 × Mysore Masala Dosa, 2 × Idli Sambar". */
export function usualBasket(usual: Usual): string {
  return usual.lines.map((line) => `${line.quantity} × ${line.name}`).join(", ");
}

export function timesOrdered(count: number): string {
  return count === 2 ? "ordered twice" : `ordered ${count} times`;
}
