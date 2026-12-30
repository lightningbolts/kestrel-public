// K-1229 (decision 0997): multi-pass recovery for straggler states and universal actor nouns.
import { describe, expect, it } from "vitest";
import { compareLaw } from "@/lib/topics/law/run";
import { coversOf } from "@/lib/topics/law/scope";

const key = { provider: "gemini" as const, model: "m", key: "k" };

describe("K-1229: straggler recovery retries and universal actor nouns", () => {
  it("recovers a straggler state that fails twice before succeeding on the second recovery pass", async () => {
    const waits: number[] = [];
    const attempts: Record<string, number> = {};
    const fetch = (async (_url: string, init: RequestInit) => {
      const body = JSON.parse(String(init.body)) as { step: string; state?: string; states?: string[] };
      if (body.step === "plan") return Response.json({ status: "done" });
      if (body.step === "states") {
        return Response.json({
          status: "states",
          states: Object.fromEntries((body.states ?? []).map((s) => {
            attempts[s] = (attempts[s] ?? 0) + 1;
            return [s, s === "co" ? { status: "failed", kind: "provider_error" } : { status: "done" }];
          })),
        });
      }
      const s = body.state!;
      attempts[s] = (attempts[s] ?? 0) + 1;
      // Fail once more on the first recovery pass, then succeed on the second recovery pass.
      return Response.json(attempts[s] <= 2 ? { status: "failed", kind: "provider_error" } : { status: "done" });
    }) as unknown as typeof globalThis.fetch;

    const result = await compareLaw({
      q: "AI",
      states: ["ca", "co", "tx"],
      key,
      fewer: true,
      signal: new AbortController().signal,
      fetch,
      wait: async (ms) => { waits.push(ms); },
    });

    expect(result).toEqual({ ended: "done", read: ["ca", "tx", "co"], failed: [] });
    expect(attempts.co).toBe(3);
    expect(waits).toEqual([3_000]);
  });

  it("stops recovery passes immediately when aborted during backoff", async () => {
    const ctrl = new AbortController();
    let singleCalls = 0;
    const fetch = (async (_url: string, init: RequestInit) => {
      const body = JSON.parse(String(init.body)) as { step: string; state?: string };
      if (body.step === "plan") return Response.json({ status: "done" });
      singleCalls += 1;
      return Response.json({ status: "failed", kind: "provider_error" });
    }) as unknown as typeof globalThis.fetch;

    const result = await compareLaw({
      q: "energy",
      states: ["me"],
      key,
      signal: ctrl.signal,
      fetch,
      wait: async () => { ctrl.abort(); },
    });

    expect(result.ended).toBe("stopped");
    expect(result.failed).toEqual(["me"]);
    expect(singleCalls).toBe(2);
  });

  it("treats universal actor phrases like applicant, purchaser, and person/corporation/entity as general (all) without promoting businesses", () => {
    expect(coversOf({ covers: "some", who: "any purchaser", limit: "Any purchaser" }, ["Any purchaser may claim the credit."])).toEqual({ scope: "all" });
    expect(coversOf({ covers: "some", who: "an applicant", limit: "An applicant" }, ["An applicant shall obtain a certificate."])).toEqual({ scope: "all" });
    expect(coversOf({ covers: "some", who: "any person, corporation, or other entity", limit: "any person, corporation, or other entity" }, ["No person, corporation, or other entity may build without a permit."])).toEqual({ scope: "all" });
    // Still keeps truly narrow subsets narrow, including businesses and school districts.
    expect(coversOf({ covers: "some", who: "businesses", limit: "businesses" }, ["Only businesses must file."])).toMatchObject({ scope: "some", who: "businesses" });
    expect(coversOf({ covers: "some", who: "school districts", limit: "school districts" }, ["Only school districts must comply."])).toMatchObject({ scope: "some", who: "school districts" });
  });
});
