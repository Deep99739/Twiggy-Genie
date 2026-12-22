import { Check, Copy, KeyRound } from "lucide-react";
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { claudeDesktopConfig, createdOn, cursorConfig, lastUsed, mcpUrl, useTokens } from "../lib/tokens";
import type { MintedToken, TokenInfo } from "../lib/types";
import { Button } from "./ui/button";
import { TextField } from "./ui/field";
import { FormError } from "./ui/notice";

/** Settings → Connect an AI assistant: create, list and revoke personal tokens. */
export function TokenManager() {
  const { tokens, creating, minted, error, announcement, create, revoke, dismissMinted } = useTokens();
  const [label, setLabel] = useState("");

  async function onCreate(event: FormEvent) {
    event.preventDefault();
    if (await create(label)) setLabel("");
  }

  return (
    <div className="flex flex-col gap-8">
      <form onSubmit={onCreate} className="flex flex-wrap items-end gap-3">
        <div className="min-w-[14rem] flex-1 sm:max-w-[22rem]">
          <TextField
            label="Token name"
            value={label}
            maxLength={60}
            placeholder="Claude Desktop"
            onChange={(e) => setLabel(e.target.value)}
            hint="So you can tell your tokens apart later."
          />
        </div>
        <Button type="submit" busy={creating} className="mb-[1.6rem]">
          <KeyRound aria-hidden="true" size={17} strokeWidth={1.8} />
          Create token
        </Button>
      </form>

      {minted && <NewToken minted={minted} onDone={dismissMinted} />}

      <FormError>{error}</FormError>
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>

      <div>
        <h3 className="mb-3 text-sm font-semibold">Your tokens</h3>
        {tokens === null ? (
          <p className="text-sm text-muted">Loading tokens…</p>
        ) : tokens.length === 0 ? (
          <p className="rounded-control border border-dashed border-line px-4 py-5 text-sm text-muted">
            No tokens yet. Create one to connect Claude Desktop, Cursor or another MCP client.
          </p>
        ) : (
          <ul className="divide-y divide-line rounded-panel border border-line bg-surface">
            {tokens.map((t) => (
              <TokenRow key={t.id} token={t} onRevoke={() => revoke(t)} />
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function TokenRow({ token, onRevoke }: { token: TokenInfo; onRevoke(): Promise<void> }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const keepRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (confirming) keepRef.current?.focus();
  }, [confirming]);

  return (
    <li className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 px-4 py-3.5">
      <div className="min-w-0">
        <p className="truncate text-sm font-semibold">{token.label}</p>
        <p className="text-xs text-muted">
          Created {createdOn(token.created_at)}. {lastUsed(token.last_used_at)}.
        </p>
      </div>
      {confirming ? (
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-xs text-muted">Assistants using it stop working at once.</p>
          <Button ref={keepRef} variant="secondary" onClick={() => setConfirming(false)}>
            Keep
          </Button>
          <Button
            variant="danger"
            busy={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await onRevoke();
              } finally {
                setBusy(false);
              }
            }}
          >
            Revoke token
          </Button>
        </div>
      ) : (
        <Button variant="secondary" onClick={() => setConfirming(true)}>
          Revoke<span className="sr-only"> {token.label}</span>
        </Button>
      )}
    </li>
  );
}

function NewToken({ minted, onDone }: { minted: MintedToken; onDone(): void }) {
  const url = mcpUrl();
  const headingRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => headingRef.current?.focus(), []);

  return (
    <section
      aria-labelledby="new-token-heading"
      className="animate-reveal flex flex-col gap-5 rounded-panel border-2 border-accent bg-surface p-5 sm:p-6"
    >
      <div>
        <h3 id="new-token-heading" ref={headingRef} tabIndex={-1} className="text-lg font-bold outline-none">
          Copy your token now
        </h3>
        <p className="mt-1 text-sm text-muted">
          This is the only time Twiggy shows it. Anyone with it can order as you, so keep it out of
          shared files and chats.
        </p>
      </div>

      <CopyRow label="New token" value={minted.token} copyLabel="Copy token" />
      <CopyRow label="MCP server URL" value={url} copyLabel="Copy URL" />

      <Snippet
        title="Claude Desktop"
        where="Add to claude_desktop_config.json, then restart Claude Desktop."
        code={claudeDesktopConfig(url, minted.token)}
      />
      <Snippet
        title="Cursor"
        where="Add to ~/.cursor/mcp.json, or the project's .cursor/mcp.json."
        code={cursorConfig(url, minted.token)}
      />

      <div>
        <Button variant="secondary" onClick={onDone}>
          Done, I've saved it
        </Button>
      </div>
    </section>
  );
}

const COPY_FAILED = "Couldn't copy — select and copy manually";

type CopyState = "idle" | "copied" | "failed";

function useCopy(): [CopyState, (text: string) => Promise<void>] {
  const [state, setState] = useState<CopyState>("idle");
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const copy = useCallback(async (text: string) => {
    window.clearTimeout(timer.current);
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // Denied permission, an insecure origin or no clipboard API: say so, don't throw.
      setState("failed");
      return;
    }
    setState("copied");
    timer.current = window.setTimeout(() => setState("idle"), 2000);
  }, []);
  return [state, copy];
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [state, copy] = useCopy();
  const copied = state === "copied";
  return (
    <div className="flex shrink-0 flex-col items-end gap-1">
      <Button variant="secondary" onClick={() => copy(text)}>
        {copied ? <Check aria-hidden="true" size={16} /> : <Copy aria-hidden="true" size={16} />}
        {copied ? "Copied" : label}
      </Button>
      {state === "failed" && (
        <p role="alert" className="text-xs font-medium text-danger">
          {COPY_FAILED}
        </p>
      )}
    </div>
  );
}

function CopyRow({ label, value, copyLabel }: { label: string; value: string; copyLabel: string }) {
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-sm font-semibold" aria-hidden="true">
        {label}
      </span>
      <div className="flex gap-2">
        <input
          readOnly
          aria-label={label}
          value={value}
          onFocus={(e) => e.currentTarget.select()}
          className="min-w-0 flex-1 rounded-control border border-line bg-canvas px-3 py-2.5 font-mono text-sm"
        />
        <CopyButton text={value} label={copyLabel} />
      </div>
    </div>
  );
}

function Snippet({ title, where, code }: { title: string; where: string; code: string }) {
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-end justify-between gap-3">
        <div>
          <h4 className="text-sm font-semibold">{title}</h4>
          <p className="text-xs text-muted">{where}</p>
        </div>
        <CopyButton text={code} label={`Copy ${title} config`} />
      </div>
      <pre
        aria-label={`${title} config`}
        tabIndex={0}
        className="overflow-x-auto rounded-control bg-primary-strong p-4 font-mono text-xs leading-relaxed text-surface/90"
      >
        <code>{code}</code>
      </pre>
    </div>
  );
}
