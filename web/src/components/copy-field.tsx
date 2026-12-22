import { Check, Copy } from "lucide-react";
import { useId } from "react";
import { useCopy } from "../lib/use-group";
import { Button } from "./ui/button";

/** A value to copy, in a box that also lets it be selected by hand. */
export function CopyField({ label, value, copyLabel, mono = true }: { label: string; value: string; copyLabel: string; mono?: boolean }) {
  const id = useId();
  const { state, copy } = useCopy();
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-2">
      <label htmlFor={id} className="font-semibold">
        {label}
      </label>
      <div className="flex flex-wrap items-center gap-2 rounded-control bg-soft p-1.5 pl-4">
        <input
          id={id}
          readOnly
          value={value}
          onFocus={(e) => e.currentTarget.select()}
          className={`min-h-11 min-w-0 flex-[1_1_10rem] bg-transparent ${mono ? "font-mono text-sm" : ""}`}
        />
        <CopyButton state={state} label={copyLabel} onCopy={() => copy(value)} />
      </div>
      <CopyFailed state={state} />
      <p aria-live="polite" className="sr-only">
        {state === "copied" && "Copied"}
      </p>
    </div>
  );
}

type CopyState = ReturnType<typeof useCopy>["state"];

function CopyButton({ state, label, onCopy }: { state: CopyState; label: string; onCopy: () => void }) {
  const copied = state === "copied";
  return (
    <Button variant="secondary" onClick={onCopy}>
      {copied ? <Check aria-hidden="true" size={16} /> : <Copy aria-hidden="true" size={16} />}
      {copied ? "Copied" : label}
    </Button>
  );
}

function CopyFailed({ state }: { state: CopyState }) {
  if (state !== "failed") return null;
  return (
    <p role="alert" className="text-danger">
      Couldn't copy. Select the text and copy it yourself.
    </p>
  );
}

/** A block of config to paste, with where it goes. */
export function CopyBlock({ title, where, code }: { title: string; where: string; code: string }) {
  const { state, copy } = useCopy();
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h4 className="title-row">{title}</h4>
          <p className="text-muted">{where}</p>
        </div>
        <CopyButton state={state} label={`Copy ${title} config`} onCopy={() => copy(code)} />
      </div>
      <CopyFailed state={state} />
      <pre
        role="region"
        aria-label={`${title} config`}
        tabIndex={0}
        className="overflow-x-auto rounded-control bg-soft p-4 font-mono text-sm leading-relaxed"
      >
        <code>{code}</code>
      </pre>
    </div>
  );
}
