import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { approvalProblem, loadApproval, sendApproval, setApproveOnSite } from "./approval";

function stubFetch(body: unknown) {
  const fetchMock = vi.fn(
    async () => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function sent(fetchMock: ReturnType<typeof stubFetch>) {
  const [path, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
  return { path, method: init.method, body: init.body === undefined ? undefined : JSON.parse(String(init.body)) };
}

afterEach(() => vi.unstubAllGlobals());

describe("approval requests", () => {
  it("reads one by its id, escaped", async () => {
    const fetchMock = stubFetch({ ok: true, approval: { state: "waiting" }, messages: [] });
    expect((await loadApproval("cnf/1")).approval.state).toBe("waiting");
    expect(sent(fetchMock)).toEqual({ path: "/api/v1/approvals/cnf%2F1", method: "GET", body: undefined });
  });

  it("approves with a JSON POST, which another site cannot send", async () => {
    const fetchMock = stubFetch({ ok: true, approval: { state: "approved" }, messages: [] });
    await sendApproval("cnf_1");
    expect(sent(fetchMock)).toEqual({ path: "/api/v1/approvals/cnf_1", method: "POST", body: {} });
  });

  it("saves the setting and returns the saved profile", async () => {
    const fetchMock = stubFetch({ ok: true, profile: { approve_on_site: true }, messages: [] });
    expect(await setApproveOnSite(true)).toEqual({ approve_on_site: true });
    expect(sent(fetchMock)).toEqual({ path: "/api/v1/profile", method: "PATCH", body: { approve_on_site: true } });
  });
});

describe("approvalProblem", () => {
  it("says why in its own words, never the assistant's instructions", () => {
    const told = "Call preview_order again to get a new confirmation_id.";
    for (const code of [
      "not_found",
      "confirmation_expired",
      "confirmation_superseded",
      "quote_stale",
      "restaurant_closed",
      "allergen_conflict",
      "diet_conflict",
      "over_spend_limit",
      "cart_limit_exceeded",
    ]) {
      const problem = approvalProblem(new ApiError(409, code, told));
      expect(problem.retry, code).toBe(false);
      expect(problem.text, code).not.toContain("preview_order");
    }
  });

  it("offers to try again when the order is not the trouble", () => {
    expect(approvalProblem(new ApiError(0, "network_error", "Can't reach Twiggy."))).toEqual({
      title: "Couldn't load this order",
      text: "Can't reach Twiggy.",
      retry: true,
    });
    expect(approvalProblem(new Error("boom")).retry).toBe(true);
  });
});
