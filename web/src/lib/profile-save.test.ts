import { afterEach, describe, expect, it, vi } from "vitest";
import { checkProfile, saveProfile } from "./profile-save";
import type { Profile } from "./types";

const PROFILE: Profile = {
  diet: "veg",
  allergens: ["peanut"],
  city: "Pune",
  budget: null,
  default_address: { address_id: "adr_1", label: "Home", line: "Centre", city: "Pune" },
} as unknown as Profile;

function stubFetch(...bodies: unknown[]) {
  const fetchMock = vi.fn(async () => {
    const body = bodies.shift();
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const sent = (fetchMock: ReturnType<typeof stubFetch>, i: number) => {
  const [path, init] = fetchMock.mock.calls[i] as unknown as [string, RequestInit];
  return { path, method: init.method, body: JSON.parse(String(init.body)) };
};

afterEach(() => vi.unstubAllGlobals());

describe("checkProfile", () => {
  it("needs a diet and a budget in whole rupees", () => {
    expect(checkProfile(null, "abc")).toEqual({
      fieldErrors: {
        diet: "Choose how you eat. Genie filters every menu by it.",
        budget: "Enter the budget as whole rupees, like 400, or leave it empty.",
      },
      valid: null,
    });
    expect(checkProfile("veg", " 400 ")).toEqual({ fieldErrors: {}, valid: { diet: "veg", budget: 400 } });
    expect(checkProfile("jain", "")).toEqual({ fieldErrors: {}, valid: { diet: "jain", budget: null } });
  });
});

describe("saveProfile", () => {
  it("saves the profile with allergens in the shown order, and leaves an untouched line alone", async () => {
    const fetchMock = stubFetch({ ok: true, profile: PROFILE, messages: [] });
    const out = await saveProfile({
      city: "Pune",
      diet: "veg",
      allergens: new Set(["peanut", "dairy"]),
      budget: null,
      line: "Centre",
      savedLine: "Centre",
      onboarding: false,
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(sent(fetchMock, 0)).toEqual({
      path: "/api/v1/profile",
      method: "PATCH",
      body: { city: "Pune", diet: "veg", allergens: ["dairy", "peanut"], budget: null },
    });
    expect(out).toEqual({ profile: PROFILE, messages: [], shownLine: "Centre" });
  });

  it("adds a newly typed line as the default address", async () => {
    const address = { address_id: "adr_2", label: "Home", line: "12 FC Road", city: "Pune" };
    const fetchMock = stubFetch(
      { ok: true, profile: PROFILE, messages: [{ code: "a", severity: "info", content: "saved" }] },
      { ok: true, address, messages: [{ code: "b", severity: "info", content: "added" }] },
    );
    const out = await saveProfile({
      city: "Pune",
      diet: "veg",
      allergens: new Set(),
      budget: 500,
      line: " 12 FC Road ",
      savedLine: "Centre",
      onboarding: false,
    });
    expect(sent(fetchMock, 1)).toEqual({
      path: "/api/v1/addresses",
      method: "POST",
      body: { label: "Home", line: "12 FC Road", city: "Pune", make_default: true },
    });
    expect(out.profile.default_address).toEqual(address);
    expect(out.messages.map((m) => m.code)).toEqual(["a", "b"]);
    expect(out.shownLine).toBe("12 FC Road");
  });

  it("notes a default address left in another city", async () => {
    const elsewhere = { ...PROFILE, city: "Delhi" };
    stubFetch({ ok: true, profile: elsewhere, messages: [] });
    const out = await saveProfile({
      city: "Delhi",
      diet: "veg",
      allergens: new Set(),
      budget: null,
      line: "",
      savedLine: "",
      onboarding: true,
    });
    expect(out.messages).toEqual([
      {
        code: "address_in_other_city",
        severity: "info",
        content: "Your default address is in Pune. Enter an address line in Delhi to deliver there.",
      },
    ]);
    expect(out.shownLine).toBe(""); // onboarding shows what was typed
  });
});
