import { Fragment } from "react";
import { type Run, replyBlocks } from "../../lib/reply-text";

function Runs({ runs }: { runs: readonly Run[] }) {
  return runs.map((run, i) => (run.bold ? <strong key={i} className="font-semibold">{run.text}</strong> : <Fragment key={i}>{run.text}</Fragment>));
}

/** What Genie wrote, with its bold words and lists. Plain text only: no markup, no links. */
export function ReplyText({ text }: { text: string }) {
  return (
    <div className="grid max-w-[38rem] gap-3 text-[1.0625rem] leading-relaxed">
      {replyBlocks(text).map((block, i) => {
        if (block.kind === "text") {
          return (
            <p key={i} className="whitespace-pre-wrap">
              <Runs runs={block.runs} />
            </p>
          );
        }
        const items = block.items.map((runs, n) => (
          <li key={n}>
            <Runs runs={runs} />
          </li>
        ));
        return block.start === null ? (
          <ul key={i} className="list-disc space-y-1 pl-5 marker:text-muted">
            {items}
          </ul>
        ) : (
          <ol key={i} start={block.start} className="list-decimal space-y-1 pl-6 marker:text-muted">
            {items}
          </ol>
        );
      })}
    </div>
  );
}
