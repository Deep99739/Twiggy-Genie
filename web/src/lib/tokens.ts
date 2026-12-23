// Settings → Connect an AI assistant: personal tokens, and the config snippets that use them.

import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "./api";
import type { MintedToken, TokenInfo } from "./types";

/** The MCP endpoint of the server this page came from. */
export function mcpUrl(origin: string = window.location.origin): string {
  return `${origin}/mcp`;
}

/** Claude Desktop runs remote servers through mcp-remote. JSON.stringify escapes every
 * value, so whatever the token or URL holds, the snippet stays valid JSON. */
export function claudeDesktopConfig(url: string, token: string): string {
  const server = { command: "npx", args: ["mcp-remote", url, "--header", `Authorization: Bearer ${token}`] };
  return JSON.stringify({ mcpServers: { twiggy: server } }, null, 2);
}

export function cursorConfig(url: string, token: string): string {
  const server = { url, headers: { Authorization: `Bearer ${token}` } };
  return JSON.stringify({ mcpServers: { twiggy: server } }, null, 2);
}

const DATE = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric" });
const RELATIVE = new Intl.RelativeTimeFormat("en", { numeric: "auto" });

export function createdOn(at: string): string {
  return DATE.format(new Date(at));
}

export function lastUsed(at: string | null, now: number = Date.now()): string {
  if (!at) return "Never used";
  const minutes = Math.round((Date.parse(at) - now) / 60_000);
  if (minutes > -1) return "Used just now";
  if (minutes > -60) return `Used ${RELATIVE.format(minutes, "minute")}`;
  if (minutes > -60 * 24) return `Used ${RELATIVE.format(Math.round(minutes / 60), "hour")}`;
  return `Used ${DATE.format(new Date(at))}`;
}

export async function listTokens(): Promise<TokenInfo[]> {
  return (await api<{ tokens: TokenInfo[] }>("/api/v1/tokens")).tokens;
}

export function createToken(label: string, canOrder: boolean): Promise<MintedToken> {
  return api<MintedToken>("/api/v1/tokens", {
    method: "POST",
    body: { label: label.trim() || null, can_order: canOrder },
  });
}

export async function revokeToken(id: string): Promise<void> {
  await api(`/api/v1/tokens/${encodeURIComponent(id)}`, { method: "DELETE" });
}

/** The token list and its create and revoke actions, with what to announce after each. */
export function useTokens() {
  const [tokens, setTokens] = useState<TokenInfo[] | null>(null);
  const [creating, setCreating] = useState(false);
  // The new token lives only here, in memory, until "Done" or leaving the page.
  const [minted, setMinted] = useState<MintedToken | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");

  const load = useCallback(async () => {
    try {
      setTokens(await listTokens());
    } catch (e) {
      setError(errorMessage(e, "Couldn't load your tokens."));
      setTokens([]);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  /** Resolves true once the token is created (the caller clears its form). */
  const create = useCallback(
    async (label: string, canOrder: boolean): Promise<boolean> => {
      setError(null);
      setCreating(true);
      try {
        const created = await createToken(label, canOrder);
        setMinted(created);
        setAnnouncement(`Token ${created.label} created. Copy it now; it is shown only once.`);
        await load();
        return true;
      } catch (e) {
        setError(errorMessage(e, "Couldn't create a token. Try again."));
        return false;
      } finally {
        setCreating(false);
      }
    },
    [load],
  );

  const revoke = useCallback(
    async (token: TokenInfo) => {
      setError(null);
      try {
        await revokeToken(token.id);
        setMinted((current) => (current?.id === token.id ? null : current));
        setAnnouncement(`Token ${token.label} revoked. Assistants using it are disconnected.`);
        await load();
      } catch (e) {
        setError(errorMessage(e, "Couldn't revoke that token. Try again."));
      }
    },
    [load],
  );

  return { tokens, creating, minted, error, announcement, create, revoke, dismissMinted: () => setMinted(null) };
}
