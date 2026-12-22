import { useEffect, useState } from "react";

/** What to say after this many seconds without a word from Genie. The server moves on to
 * another model after 20 seconds, which is what the last line describes. */
const WAITS: readonly { after: number; text: string }[] = [
  { after: 0, text: "Genie is thinking…" },
  { after: 7, text: "Still working on it…" },
  { after: 15, text: "The AI model is slow right now. If it doesn't answer, another one takes over." },
];

/** Shown while Genie works and there is nothing else moving on screen. */
export function Thinking() {
  const [step, setStep] = useState(0);
  useEffect(() => {
    const timers = WAITS.slice(1).map(({ after }, i) => setTimeout(() => setStep(i + 1), after * 1000));
    return () => timers.forEach(clearTimeout);
  }, []);
  return (
    <p className="flex min-h-8 items-center gap-3 text-muted">
      <span aria-hidden="true" className="thinking-dots flex shrink-0 gap-1.5">
        <span />
        <span />
        <span />
      </span>
      {WAITS[step]?.text}
    </p>
  );
}
