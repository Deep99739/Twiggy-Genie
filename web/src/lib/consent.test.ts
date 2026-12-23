import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { capabilityList, consentFailure, destinationText, safeRedirect, withoutOrdering } from "./consent";

const CLAUDE = {
  client_name: "Claude",
  redirect_uri: "https://claude.ai/api/mcp/auth_callback",
  redirect_host: "claude.ai",
  loopback: false,
  can: "search restaurants, manage your cart, and place orders you confirm",
  expires_at: "2026-12-22T10:10:00+00:00",
};

describe("destinationText", () => {
  it("names the host the browser is sent to", () => {
    expect(destinationText(CLAUDE)).toBe("claude.ai");
  });

  it("says a loopback redirect is a program on this computer, with its port", () => {
    const local = { ...CLAUDE, redirect_uri: "http://127.0.0.1:53682/callback", redirect_host: "127.0.0.1", loopback: true };
    expect(destinationText(local)).toBe("a program on this computer, port 53682");
    const noPort = { ...local, redirect_uri: "http://localhost/callback", redirect_host: "localhost" };
    expect(destinationText(noPort)).toBe("a program on this computer");
  });
});

describe("capabilityList", () => {
  it("splits the server's sentence into items", () => {
    expect(capabilityList(CLAUDE.can)).toEqual(["search restaurants", "manage your cart", "place orders you confirm"]);
    expect(capabilityList("search restaurants")).toEqual(["search restaurants"]);
    expect(capabilityList("search restaurants and manage your cart")).toEqual([
      "search restaurants",
      "manage your cart",
    ]);
  });

  it("takes a list as it is", () => {
    expect(capabilityList(["a", " b ", ""])).toEqual(["a", "b"]);
    expect(capabilityList(undefined)).toEqual([]);
  });
});

describe("withoutOrdering", () => {
  it("takes out placing orders and nothing else", () => {
    expect(withoutOrdering(capabilityList(CLAUDE.can))).toEqual(["search restaurants", "manage your cart"]);
  });
});

describe("consentFailure", () => {
  it("tells a different browser apart from a gone request", () => {
    expect(consentFailure(new ApiError(403, "consent_mismatch", "x"))).toEqual({ kind: "mismatch" });
    expect(consentFailure(new ApiError(404, "not_found", "This sign-in request has expired or was already answered."))).toEqual({
      kind: "gone",
      message: "This sign-in request has expired or was already answered.",
    });
    expect(consentFailure(new ApiError(401, "unauthorized", "x"))).toEqual({ kind: "signed_out" });
    expect(consentFailure(new ApiError(0, "network_error", "Offline."))).toEqual({ kind: "error", message: "Offline." });
    expect(consentFailure(new Error("boom"))).toEqual({ kind: "error", message: "Couldn't reach Twiggy. Try again." });
  });
});

describe("safeRedirect", () => {
  const local = { ...CLAUDE, redirect_uri: "http://127.0.0.1:53682/callback", redirect_host: "127.0.0.1", loopback: true };

  it("follows only http(s) to the host the page showed", () => {
    expect(safeRedirect("https://claude.ai/api/mcp/auth_callback?code=c&state=s", CLAUDE)).toBe(
      "https://claude.ai/api/mcp/auth_callback?code=c&state=s",
    );
    expect(safeRedirect("http://127.0.0.1:53682/callback?code=c", local)).toBe("http://127.0.0.1:53682/callback?code=c");
  });

  it("refuses another host, another scheme, or something that is not a URL", () => {
    expect(safeRedirect("https://evil.example/cb?code=c", CLAUDE)).toBeNull();
    expect(safeRedirect("https://claude.ai.evil.example/cb", CLAUDE)).toBeNull();
    expect(safeRedirect("javascript:alert(1)//claude.ai", CLAUDE)).toBeNull();
    expect(safeRedirect("data:text/html,claude.ai", CLAUDE)).toBeNull();
    expect(safeRedirect("http://localhost:53682/callback", local)).toBeNull();
    expect(safeRedirect("/relative", CLAUDE)).toBeNull();
    expect(safeRedirect("", CLAUDE)).toBeNull();
    expect(safeRedirect(42, CLAUDE)).toBeNull();
  });
});
