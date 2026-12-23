import { describe, expect, it } from "vitest";
import { afterSignIn, redirectFor, returnPath } from "./routing";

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

  it("sends a signed-in user on the login page back where they came from", () => {
    expect(redirectFor("public", { loading: false, user: onboarded }, "/authorize?request=abc")).toBe(
      "/authorize?request=abc",
    );
    expect(redirectFor("public", { loading: false, user: onboarded }, "/orders")).toBe("/orders");
    expect(redirectFor("public", { loading: false, user: newUser }, "/orders")).toBe("/onboarding");
  });

  it("lets any signed-in user answer a consent request, onboarded or not", () => {
    expect(redirectFor("consent", { loading: false, user: null })).toBe("/login");
    expect(redirectFor("consent", { loading: false, user: newUser })).toBeNull();
    expect(redirectFor("consent", { loading: false, user: onboarded })).toBeNull();
  });
});

describe("returnPath", () => {
  it("brings a signed-out visitor back to the app page or consent request they opened", () => {
    expect(returnPath("app", "/login", "/orders", "")).toBe("/orders");
    expect(returnPath("consent", "/login", "/authorize", "?request=abc")).toBe("/authorize?request=abc");
    expect(returnPath("consent", "/login", "/approve/cnf_1", "")).toBe("/approve/cnf_1");
    expect(returnPath("app", "/onboarding", "/orders", "")).toBeUndefined();
    expect(returnPath("public", "/chat", "/login", "")).toBeUndefined();
  });
});

describe("afterSignIn", () => {
  it("goes back to the page that sent you, if it was ours", () => {
    expect(afterSignIn(onboarded, "/orders")).toBe("/orders");
    expect(afterSignIn(onboarded, "//evil.example")).toBe("/chat");
    expect(afterSignIn(onboarded, "https://evil.example")).toBe("/chat");
    expect(afterSignIn(onboarded, "/\\evil.example")).toBe("/chat");
    expect(afterSignIn(newUser, "/\\evil.example/authorize?request=x")).toBe("/onboarding");
    expect(afterSignIn(onboarded, undefined)).toBe("/chat");
  });

  it("sends a new user to onboarding, except back to a consent request", () => {
    expect(afterSignIn(newUser, "/orders")).toBe("/onboarding");
    expect(afterSignIn(newUser, "/authorize?request=abc")).toBe("/authorize?request=abc");
    expect(afterSignIn(onboarded, "/approve/cnf_1")).toBe("/approve/cnf_1");
    expect(afterSignIn(newUser, "/approve/cnf_1")).toBe("/approve/cnf_1");
  });
});
