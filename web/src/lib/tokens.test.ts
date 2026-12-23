import { afterEach, describe, expect, it, vi } from "vitest";
import { claudeDesktopConfig, createToken, cursorConfig, lastUsed, listTokens, mcpUrl, revokeToken } from "./tokens";

function stubFetch(...bodies: unknown[]) {
  const fetchMock = vi.fn(async () => {
    const body = bodies.shift();
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function call(fetchMock: ReturnType<typeof stubFetch>, i = 0): [string, RequestInit] {
  return fetchMock.mock.calls[i] as unknown as [string, RequestInit];
}

afterEach(() => vi.unstubAllGlobals());

describe("connector snippets", () => {
  it("is the MCP endpoint of the page's own origin", () => {
    expect(mcpUrl("https://twiggy.example.com")).toBe("https://twiggy.example.com/mcp");
  });

  it("builds Claude Desktop's mcp-remote config as valid JSON whatever the token holds", () => {
    const token = 'twg_a"b\\c';
    const parsed = JSON.parse(claudeDesktopConfig("https://t.example/mcp", token));
    expect(parsed.mcpServers.twiggy).toEqual({
      command: "npx",
      args: ["mcp-remote", "https://t.example/mcp", "--header", `Authorization: Bearer ${token}`],
    });
  });

  it("builds Cursor's config with the bearer header", () => {
    const parsed = JSON.parse(cursorConfig("https://t.example/mcp", "twg_x"));
    expect(parsed.mcpServers.twiggy).toEqual({
      url: "https://t.example/mcp",
      headers: { Authorization: "Bearer twg_x" },
    });
  });
});

describe("lastUsed", () => {
  const now = Date.parse("2026-12-22T12:00:00Z");
  it("says never, just now, minutes, hours, then the date", () => {
    expect(lastUsed(null, now)).toBe("Never used");
    expect(lastUsed("2026-12-22T11:59:50Z", now)).toBe("Used just now");
    expect(lastUsed("2026-12-22T11:55:00Z", now)).toBe("Used 5 minutes ago");
    expect(lastUsed("2026-12-22T09:00:00Z", now)).toBe("Used 3 hours ago");
    expect(lastUsed("2026-12-01T09:00:00Z", now)).toMatch(/^Used 1 Dec 2026$/);
  });
});

describe("token requests", () => {
  it("lists the tokens", async () => {
    const fetchMock = stubFetch({ tokens: [{ id: "tok_1", label: "Cursor" }] });
    expect(await listTokens()).toEqual([{ id: "tok_1", label: "Cursor" }]);
    expect(call(fetchMock)[0]).toBe("/api/v1/tokens");
  });

  it("creates one with a trimmed label, or none, and says whether it can order", async () => {
    const fetchMock = stubFetch({ id: "tok_1", token: "twg_x", label: "Cursor" }, { id: "tok_2" });
    expect((await createToken("  Cursor  ", true)).token).toBe("twg_x");
    expect(call(fetchMock, 0)[1].body).toBe(JSON.stringify({ label: "Cursor", can_order: true }));
    await createToken("   ", false);
    expect(call(fetchMock, 1)[1].body).toBe(JSON.stringify({ label: null, can_order: false }));
  });

  it("revokes by id, escaped", async () => {
    const fetchMock = stubFetch({ id: "tok/1", revoked: true });
    await revokeToken("tok/1");
    const [path, init] = call(fetchMock);
    expect(path).toBe("/api/v1/tokens/tok%2F1");
    expect(init.method).toBe("DELETE");
  });
});
