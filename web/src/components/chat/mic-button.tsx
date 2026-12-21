import { Mic, Square } from "lucide-react";

/** Click to talk to Genie; click again to stop listening. */
export function MicButton({
  listening,
  disabled,
  onStart,
  onStop,
}: {
  listening: boolean;
  disabled: boolean;
  onStart: () => void;
  onStop: () => void;
}) {
  return (
    <button
      type="button"
      aria-label={listening ? "Stop listening" : "Speak to Genie"}
      aria-pressed={listening}
      disabled={disabled && !listening}
      onClick={listening ? onStop : onStart}
      className={`inline-flex size-11 shrink-0 items-center justify-center rounded-control border border-line ${
        listening ? "bg-danger text-surface" : "bg-surface text-ink hover:border-ink/40"
      } disabled:text-muted`}
    >
      {listening ? <Square aria-hidden="true" size={16} /> : <Mic aria-hidden="true" size={18} />}
    </button>
  );
}
