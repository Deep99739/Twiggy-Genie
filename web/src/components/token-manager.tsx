import { type FormEvent, useEffect, useRef, useState } from "react";
import { claudeDesktopConfig, createdOn, cursorConfig, lastUsed, mcpUrl, type useTokens } from "../lib/tokens";
import type { MintedToken, TokenInfo } from "../lib/types";
import { CopyBlock, CopyField } from "./copy-field";
import { Button } from "./ui/button";
import { Checkbox } from "./ui/checkbox";
import { TextField } from "./ui/field";
import { FormError } from "./ui/notice";

type Tokens = ReturnType<typeof useTokens>;

/** Create a personal token, and see it the one time it is shown. */
export function CreateToken({ tokens }: { tokens: Tokens }) {
  const { creating, minted, create, dismissMinted } = tokens;
  const [label, setLabel] = useState("");
  const [canOrder, setCanOrder] = useState(true);

  async function onCreate(event: FormEvent) {
    event.preventDefault();
    if (await create(label, canOrder)) {
      setLabel("");
      setCanOrder(true);
    }
  }

  return (
    <>
      <form onSubmit={onCreate} className="flex max-w-120 flex-col items-start gap-4">
        <div className="w-full">
          <TextField
            label="Token name"
            value={label}
            maxLength={60}
            placeholder="My laptop"
            onChange={(e) => setLabel(e.target.value)}
            hint="So you can tell your tokens apart later."
          />
        </div>
        <Checkbox
          checked={canOrder}
          onChange={(e) => setCanOrder(e.target.checked)}
          hint="Without this, the app can find food and fill your cart, but not place or cancel orders."
        >
          Can place orders
        </Checkbox>
        <Button type="submit" variant="secondary" busy={creating}>
          Create token
        </Button>
      </form>
      {minted && <NewToken minted={minted} onDone={dismissMinted} />}
    </>
  );
}

/** Every token made so far, with when it was last used and a way to revoke it. */
export function TokenList({ tokens: { tokens, error, announcement, revoke } }: { tokens: Tokens }) {
  return (
    <>
      <FormError>{error}</FormError>
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
      {tokens === null ? (
        <p className="text-muted">Loading tokens…</p>
      ) : tokens.length === 0 ? (
        <p className="text-muted">No tokens yet.</p>
      ) : (
        <ul>
          {tokens.map((t) => (
            <TokenRow key={t.id} token={t} onRevoke={() => revoke(t)} />
          ))}
        </ul>
      )}
    </>
  );
}

function TokenRow({ token, onRevoke }: { token: TokenInfo; onRevoke(): Promise<void> }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const keepRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (confirming) keepRef.current?.focus();
  }, [confirming]);

  async function onConfirm() {
    setBusy(true);
    try {
      await onRevoke();
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 border-t border-line py-4 first:border-t-0 first:pt-0 last:pb-0">
      <div className="min-w-0">
        <p className="title-row truncate">{token.label}</p>
        <p className="text-muted">
          Created {createdOn(token.created_at)}. {lastUsed(token.last_used_at)}.
          {!token.can_order && " Can't place orders."}
        </p>
      </div>
      {confirming ? (
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-muted">Assistants using it stop working at once.</p>
          <Button ref={keepRef} variant="secondary" onClick={() => setConfirming(false)}>
            Keep
          </Button>
          <Button variant="danger" busy={busy} onClick={onConfirm}>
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
    <section aria-labelledby="new-token-heading" className="animate-reveal mt-6 grid rounded-2xl border border-line-strong p-5 grid-cols-[minmax(0,1fr)] gap-7">
      <div>
        <h3 id="new-token-heading" ref={headingRef} tabIndex={-1} className="title-section outline-none">
          Copy your token now
        </h3>
        <p className="mt-1 text-muted">
          This is the only time Twiggy shows it. Anyone with it can {minted.can_order ? "order as you" : "use your cart and see your orders"},
          so keep it out of shared files and chats.
        </p>
      </div>
      <CopyField label="New token" value={minted.token} copyLabel="Copy token" />
      <CopyBlock
        title="Claude Desktop"
        where="Add to claude_desktop_config.json, then restart Claude Desktop."
        code={claudeDesktopConfig(url, minted.token)}
      />
      <CopyBlock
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
