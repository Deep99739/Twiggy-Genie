import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, errorMessage, setUnauthorizedHandler } from "./api";

function reply(status: number, body: unknown, headers: Record<string, string> = {}) {
  const text = typeof body === "string" ? body : JSON.stringify(body);
  return new Response(text, {
    status,
    headers: { "content-type": typeof body === "string" ? "text/html" : "application/json", ...headers },
  });
}

function stubFetch(response: Response | Error) {
  const fetchMock = vi.fn(async () => {
    if (response instanceof Error) throw response;
    return response;
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

/** The ApiError a call rejects with (fails the test if it resolves or throws anything else). */
async function failure(call: Promise<unknown>): Promise<ApiError> {
  const error = await call.then(
    () => null,
    (e: unknown) => e,
  );
  if (!(error instanceof ApiError)) throw new Error(`expected an ApiError, got ${String(error)}`);
  return error;
}

afterEach(() => {
  vi.unstubAllGlobals();
  setUnauthorizedHandler(null);
});

describe("api", () => {
  it("sends JSON with same-origin cookies and returns the parsed body", async () => {
    const fetchMock = stubFetch(reply(200, { ok: true, profile: { diet: "veg" } }));
    const body = await api<{ profile: { diet: string } }>("/api/v1/profile", {
      method: "PATCH",
      body: { diet: "veg" },
    });
    expect(body.profile.diet).toBe("veg");
    const [path, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(path).toBe("/api/v1/profile");
    expect(init.method).toBe("PATCH");
    expect(init.credentials).toBe("same-origin");
    expect(new Headers(init.headers).get("content-type")).toBe("application/json");
    expect(init.body).toBe(JSON.stringify({ diet: "veg" }));
  });

  it("marks a bodiless DELETE so the server's CSRF rule accepts it", async () => {
    const fetchMock = stubFetch(reply(200, { id: "tok_1", revoked: true }));
    await api("/api/v1/tokens/tok_1", { method: "DELETE" });
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(new Headers(init.headers).get("x-requested-with")).toBe("fetch");
    expect(init.body).toBeUndefined();
  });

  it("throws ApiError with the auth error shape", async () => {
    stubFetch(reply(401, { error: { code: "invalid_credentials", message: "Invalid email or password" } }));
    const error = await failure(api("/api/auth/login", { method: "POST", body: {} }));
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(401);
    expect(error.code).toBe("invalid_credentials");
    expect(error.message).toBe("Invalid email or password");
  });

  it("throws ApiError with the /api/v1 envelope, keeping the field path", async () => {
    stubFetch(
      reply(400, {
        ok: false,
        error: {
          code: "invalid_input",
          message: "budget must be a whole, non-negative number of rupees or null.",
          severity: "recoverable",
          details: { path: "budget" },
        },
        messages: [],
      }),
    );
    const error = await failure(api("/api/v1/profile", { method: "PATCH", body: { budget: -1 } }));
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(400);
    expect(error.code).toBe("invalid_input");
    expect(error.message).toMatch(/budget/);
    expect(error.body).toMatchObject({ ok: false });
  });

  it("gives a plain message when the server answers with no JSON", async () => {
    stubFetch(reply(502, "<html>Bad gateway</html>"));
    const error = await failure(api("/api/v1/orders"));
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(502);
    expect(error.message).toBe("Twiggy couldn't answer just now. Try again in a moment.");
  });

  it("reports a rate limit with its wait", async () => {
    stubFetch(reply(429, { error: { code: "rate_limited", message: "Too many login attempts; retry later." } }, { "retry-after": "42" }));
    const error = await failure(api("/api/auth/login", { method: "POST", body: {} }));
    expect(error.status).toBe(429);
    expect(error.message).toBe("Too many attempts. Try again in 42 seconds.");
  });

  it("turns a network failure into status 0", async () => {
    stubFetch(new TypeError("Failed to fetch"));
    const error = await failure(api("/api/auth/me"));
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(0);
    expect(error.message).toBe("Can't reach Twiggy. Check your connection and try again.");
  });

  it("calls the unauthorized handler on a 401 outside /api/auth", async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    stubFetch(reply(401, { ok: false, error: { code: "unauthorized", message: "Log in." }, messages: [] }));
    await api("/api/v1/profile").catch(() => undefined);
    expect(onUnauthorized).toHaveBeenCalledOnce();

    onUnauthorized.mockClear();
    stubFetch(reply(401, { error: { code: "invalid_credentials", message: "Invalid email or password" } }));
    await api("/api/auth/login", { method: "POST", body: {} }).catch(() => undefined);
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it("leaves the session alone on a guest request's 401 (a group guest has no session)", async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    stubFetch(reply(401, { ok: false, error: { code: "unauthorized", message: "Join first." }, messages: [] }));
    const error = await failure(api("/api/groups/ABC/menu", { guest: true }));
    expect(error.status).toBe(401);
    expect(error.message).toBe("Join first.");
    expect(onUnauthorized).not.toHaveBeenCalled();
  });
});

describe("errorMessage", () => {
  it("shows the server's message for an ApiError, the fallback for anything else", () => {
    expect(errorMessage(new ApiError(409, "quote_stale", "The cart changed."), "Try again.")).toBe("The cart changed.");
    expect(errorMessage(new Error("boom"), "Try again.")).toBe("Try again.");
    expect(errorMessage("nope", "Try again.")).toBe("Try again.");
  });
});
