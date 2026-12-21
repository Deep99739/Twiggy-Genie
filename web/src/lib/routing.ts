import type { Me } from "./types";

/** Which part of the app a route belongs to. */
export type Area = "public" | "onboarding" | "app";

export interface AuthState {
  loading: boolean;
  user: Me | null;
}

/**
 * Where a visitor in `area` must go instead, or null to stay.
 *
 * Signed-out visitors go to /login. A signed-in user who has not saved a profile yet
 * goes to /onboarding. Signed-in users never see the login and sign-up pages.
 */
export function redirectFor(area: Area, { loading, user }: AuthState): string | null {
  if (loading) return null;
  if (area === "public") {
    if (!user) return null;
    return user.onboarded ? "/chat" : "/onboarding";
  }
  if (!user) return "/login";
  if (area === "onboarding") return user.onboarded ? "/chat" : null;
  return user.onboarded ? null : "/onboarding";
}
