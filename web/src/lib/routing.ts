import type { Me } from "./types";

/** Which part of the app a route belongs to. "consent" is the pages that ask for a yes
 * (the OAuth consent page, approving an assistant's order): any signed-in user may answer
 * them, onboarded or not. */
export type Area = "public" | "onboarding" | "app" | "consent";

export interface AuthState {
  loading: boolean;
  user: Me | null;
}

const CONSENT_PATH = "/authorize";
const APPROVE_PATH = "/approve/";

/**
 * Where a visitor in `area` must go instead, or null to stay.
 *
 * Signed-out visitors go to /login. A signed-in user who has not saved a profile yet
 * goes to /onboarding. Signed-in users never see the login and sign-up pages: they go on
 * to `from`, the page that sent them to log in (see `afterSignIn`), so the login page's
 * own redirect and this one always agree.
 */
export function redirectFor(area: Area, { loading, user }: AuthState, from?: unknown): string | null {
  if (loading) return null;
  if (area === "public") return user ? afterSignIn(user, from) : null;
  if (!user) return "/login";
  if (area === "consent") return null;
  if (area === "onboarding") return user.onboarded ? "/chat" : null;
  return user.onboarded ? null : "/onboarding";
}

/** The page to come back to after logging in, when a signed-out visitor is sent to /login
 * from a signed-in page (with its query: a consent request lives in it). */
export function returnPath(area: Area, to: string, pathname: string, search: string): string | undefined {
  if (to !== "/login" || (area !== "app" && area !== "consent")) return undefined;
  return pathname + search;
}

/** A path on this site: "/x", never "//host" or "/\\host" (browsers read both as another host). */
function ours(from: unknown): from is string {
  return typeof from === "string" && from.startsWith("/") && !from.startsWith("//") && !from.startsWith("/\\");
}

function asksForAYes(path: string): boolean {
  return path === CONSENT_PATH || path.startsWith(`${CONSENT_PATH}?`) || path.startsWith(APPROVE_PATH);
}

/** Where to go after signing in: back to the page that sent you here, if it was ours. A
 * page that asks for a yes comes first, even before onboarding. */
export function afterSignIn(me: Me, from: unknown): string {
  if (ours(from) && asksForAYes(from)) return from;
  if (!me.onboarded) return "/onboarding";
  return ours(from) ? from : "/chat";
}
