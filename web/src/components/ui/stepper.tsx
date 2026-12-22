import { IconButton } from "./button";

interface StepperProps {
  /** What is being counted, for the buttons' names. */
  name: string;
  quantity: number;
  min?: number;
  max: number;
  busy?: boolean;
  onChange: (quantity: number) => void;
  /** The verbs the buttons are named with. */
  verbs?: { less: string; more: string };
}

/** One fewer, how many, one more. */
export function Stepper({ name, quantity, min = 0, max, busy = false, onChange, verbs = { less: "Decrease", more: "Increase" } }: StepperProps) {
  return (
    <div className="flex items-center gap-1" aria-busy={busy || undefined}>
      <IconButton aria-label={`${verbs.less} ${name}`} disabled={busy || quantity <= min} onClick={() => onChange(quantity - 1)}>
        −
      </IconButton>
      <output aria-label={`Quantity of ${name}`} tabIndex={-1} className="rounded-md tabular min-w-7 text-center font-semibold">
        {quantity}
      </output>
      <IconButton aria-label={`${verbs.more} ${name}`} disabled={busy || quantity >= max} onClick={() => onChange(quantity + 1)}>
        +
      </IconButton>
    </div>
  );
}
