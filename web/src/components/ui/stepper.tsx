import { Minus, Plus } from "lucide-react";
import { IconButton } from "./button";

interface StepperProps {
  /** What is being counted, for the buttons' names. */
  name: string;
  quantity: number;
  min?: number;
  max: number;
  /** A change is on its way. The buttons still work: what is tapped meanwhile follows it. */
  busy?: boolean;
  onChange: (quantity: number) => void;
  /** The verbs the buttons are named with. */
  verbs?: { less: string; more: string };
}

/** One fewer, how many, one more. */
export function Stepper({ name, quantity, min = 0, max, busy = false, onChange, verbs = { less: "Decrease", more: "Increase" } }: StepperProps) {
  return (
    <div className="inline-flex items-center rounded-full border border-line-strong bg-canvas" aria-busy={busy || undefined}>
      <IconButton aria-label={`${verbs.less} ${name}`} disabled={quantity <= min} onClick={() => onChange(quantity - 1)}>
        <Minus aria-hidden="true" size={16} strokeWidth={2.25} />
      </IconButton>
      <output aria-label={`Quantity of ${name}`} tabIndex={-1} className="rounded-md tabular min-w-6 text-center font-semibold">
        {quantity}
      </output>
      <IconButton aria-label={`${verbs.more} ${name}`} disabled={quantity >= max} onClick={() => onChange(quantity + 1)}>
        <Plus aria-hidden="true" size={16} strokeWidth={2.25} />
      </IconButton>
    </div>
  );
}
