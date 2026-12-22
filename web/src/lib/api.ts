// The one way the web app talks to the server: JSON in and out, same-origin cookies.
//
// Cookie-authenticated writes must say Content-Type: application/json (the server's
// CSRF rule); a DELETE without a body sends X-Requested-With: fetch instead.

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  /** The parsed error body (the auth shape or the /api/v1 envelope), if any. */
  readonly body: unknown;

  constructor(status: number, code: string, message: string, body: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

export interface ApiInit {
  method?: string;
  body?: unknown;
  /** A group guest's request: it has no session, so a 401 never ends one. */
  guest?: boolean;
}

const OFFLINE = "Can't reach Twiggy. Check your connection and try again.";
const SERVER_DOWN = "Twiggy couldn't answer just now. Try again in a moment.";
const SESSION_ENDED = "Your session has ended. Log in again.";

let onUnauthorized: (() => void) | null = null;

/** Called when a signed-in request answers 401 (the session ended elsewhere). */
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorized = handler;
}

/** For requests made without `api` (the chat stream): the session ended. */
export function reportUnauthorized(): void {
  onUnauthorized?.();
}

/** What to show for a failed call: the server's own message, else `fallback`. */
export function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** The user-facing message for a failed response (what `api` throws with). */
export function failureMessage(status: number, body: unknown, retryAfter: string | null): string {
  return messageFor(status, errorFields(body).message, retryAfter);
}

function errorFields(body: unknown): { code?: string; message?: string } {
  if (typeof body !== "object" || body === null || !("error" in body)) return {};
  const error = (body as { error: unknown }).error;
  if (typeof error !== "object" || error === null) return {};
  const { code, message } = error as { code?: unknown; message?: unknown };
  return {
    code: typeof code === "string" ? code : undefined,
    message: typeof message === "string" ? message : undefined,
  };
}

function messageFor(status: number, serverMessage: string | undefined, retryAfter: string | null) {
  if (status === 429) {
    const seconds = Number(retryAfter);
    return Number.isFinite(seconds) && seconds > 0
      ? `Too many attempts. Try again in ${seconds} seconds.`
      : "Too many attempts. Try again in a minute.";
  }
  if (status >= 500) return SERVER_DOWN;
  if (serverMessage) return serverMessage;
  if (status === 401) return SESSION_ENDED;
  return SERVER_DOWN;
}

export async function api<T>(path: string, init: ApiInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers({ Accept: "application/json" });
  let body: string | undefined;
  if (init.body !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(init.body);
  } else if (method !== "GET" && method !== "HEAD") {
    headers.set("X-Requested-With", "fetch");
  }

  let response: Response;
  try {
    response = await fetch(path, { method, headers, body, credentials: "same-origin" });
  } catch {
    throw new ApiError(0, "network_error", OFFLINE);
  }

  const contentType = response.headers.get("content-type") ?? "";
  let parsed: unknown = null;
  if (contentType.includes("application/json")) {
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
  }

  const envelopeFailed =
    typeof parsed === "object" && parsed !== null && (parsed as { ok?: unknown }).ok === false;
  if (!response.ok || envelopeFailed) {
    const status = response.ok ? 409 : response.status;
    const fields = errorFields(parsed);
    if (status === 401 && !init.guest && !path.startsWith("/api/auth/")) onUnauthorized?.();
    throw new ApiError(
      status,
      fields.code ?? "http_error",
      messageFor(status, fields.message, response.headers.get("retry-after")),
      parsed,
    );
  }
  if (parsed === null && contentType.includes("application/json") === false) {
    throw new ApiError(response.status, "not_json", SERVER_DOWN);
  }
  return parsed as T;
}
