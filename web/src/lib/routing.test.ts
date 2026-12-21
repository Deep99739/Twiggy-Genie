import { describe, expect, it } from "vitest";
import { redirectFor } from "./routing";

const newUser = { user_id: "usr_1", email: "a@example.com", name: "A", onboarded: false };
const onboarded = { ...newUser, onboarded: true };

describe("redirectFor", () => {
  it("waits while the session is loading", () => {
    expect(redirectFor("app", { loading: true, user: null })).toBeNull();
    expect(redirectFor("public", { loading: true, user: null })).toBeNull();
  });

  it("sends signed-out visitors to /login from every signed-in area", () => {
    expect(redirectFor("app", { loading: false, user: null })).toBe("/login");
    expect(redirectFor("onboarding", { loading: false, user: null })).toBe("/login");
    expect(redirectFor("public", { loading: false, user: null })).toBeNull();
  });

  it("sends a user who has not onboarded to /onboarding", () => {
    expect(redirectFor("app", { loading: false, user: newUser })).toBe("/onboarding");
    expect(redirectFor("public", { loading: false, user: newUser })).toBe("/onboarding");
    expect(redirectFor("onboarding", { loading: false, user: newUser })).toBeNull();
  });

  it("lets an onboarded user into the app and away from the sign-in pages", () => {
    expect(redirectFor("app", { loading: false, user: onboarded })).toBeNull();
    expect(redirectFor("public", { loading: false, user: onboarded })).toBe("/chat");
    expect(redirectFor("onboarding", { loading: false, user: onboarded })).toBe("/chat");
  });
});
