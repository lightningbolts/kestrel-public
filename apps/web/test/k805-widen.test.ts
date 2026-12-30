import { describe, expect, it } from "vitest";
import { widenEmptySearch } from "@/lib/assistant/widen";
import { resolveHandles } from "@/lib/assistant/resolve";

const CORRY = { person_id: "11111111-1111-4111-8111-111111111111", name: "Chris Corry", state: "WA" };

function people(calls: Record<string, unknown>[]) {
  return async (args: Record<string, unknown>) => {
    calls.push(args);
    return { total: args.state ? 0 : 1, people: args.state ? [] : [CORRY] };
  };
}

describe("a search the model filtered too far runs again without the filter (K-805)", () => {
  it("drops a wrong state when nothing matched and says so", async () => {
    const calls: Record<string, unknown>[] = [];
    const out = (await widenEmptySearch("search_people", { query: "Chris Corry", state: "pa" }, people(calls))) as Record<string, unknown>;
    expect(calls).toEqual([{ query: "Chris Corry", state: "pa" }, { query: "Chris Corry" }]);
    expect(out.people).toEqual([CORRY]);
    expect(out.widened).toMatch(/state="pa"/);
  });

  it("leaves a filtered search that found something, and an unfiltered empty one, alone", async () => {
    const calls: Record<string, unknown>[] = [];
    expect(await widenEmptySearch("search_people", { query: "Chris Corry" }, async (a) => { calls.push(a); return { people: [] }; })).toEqual({ people: [] });
    const hit = { people: [CORRY] };
    expect(await widenEmptySearch("search_people", { query: "x", state: "wa" }, async () => hit)).toBe(hit);
    expect(calls).toHaveLength(1);
  });

  it("keeps the empty result when the wider search finds nothing either", async () => {
    const empty = { bills: [] };
    expect(await widenEmptySearch("search_bills", { query: "ZZ 1", state: "ny" }, async () => ({ bills: [] }))).toEqual(empty);
  });

  it("resolves a name under a wrong state to the one real match", async () => {
    const calls: Record<string, unknown>[] = [];
    const found = await resolveHandles("get_person", { name: "Chris Corry", state: "Pennsylvania" }, (_n, a) => people(calls)(a));
    expect(found).toEqual({ kind: "ok", args: { person_id: CORRY.person_id } });
  });
});

import { withStageLabels } from "@/lib/assistant/labels";

describe("stage codes reach the model with their labels (K-805)", () => {
  it("labels a stage at any depth, by legislature", () => {
    expect(withStageLabels({ stage: "to_executive", state: "NY", bills: [{ stage: "to_executive", state: "US" }, { stage: "odd" }] })).toEqual({
      stage: "To the governor", state: "NY", stage_code: "to_executive",
      bills: [{ stage: "To the President", state: "US", stage_code: "to_executive" }, { stage: "odd" }],
    });
  });
});

import { billInQuestion, fillBillFromQuestion } from "@/lib/assistant/subjectArgs";
import { FailedCalls } from "@/lib/assistant/failures";

describe("a bill call with no bill takes the bill the question names (K-805)", () => {
  it("reads bill numbers and states from questions", () => {
    expect(billInQuestion("Who sponsored Washington HB 1960, and how did the House vote on it?")).toEqual({ bill_id: "HB 1960", state: "wa" });
    expect(billInQuestion("What does New York bill A 11560 do?")).toEqual({ bill_id: "A 11560", state: "ny" });
    expect(billInQuestion("Summarize WA SB 5001")).toEqual({ bill_id: "SB 5001", state: "wa" });
    expect(billInQuestion("Who voted for H.R. 3100?")).toEqual({ bill_id: "H.R. 3100", state: "us" });
    expect(billInQuestion("Ask about West Virginia HB 12")).toEqual({ bill_id: "HB 12", state: "wv" });
    expect(billInQuestion("Who is Chris Corry?")).toBeNull();
  });

  it("fills only an empty call, and never a tool without a bill", () => {
    const q = "Who sponsored Washington HB 1960?";
    expect(fillBillFromQuestion("get_bill", {}, q)).toEqual({ bill_id: "HB 1960", state: "wa" });
    expect(fillBillFromQuestion("get_bill", { bill_id: "SB 1" }, q)).toEqual({ bill_id: "SB 1" });
    expect(fillBillFromQuestion("get_bill", { identifier: "SB 1" }, q)).toEqual({ identifier: "SB 1" });
    expect(fillBillFromQuestion("get_person", {}, q)).toEqual({});
  });
});

describe("an answer that only plans a call gets one more turn (K-805)", () => {
  it("nudges after a fixable refusal", () => {
    const f = new FailedCalls();
    f.record("get_bill", {}, false, "bill_id is required.");
    expect(f.nudge("The tool returned an error because the bill_id argument is missing. I will call get_bill again, this time including bill_id.")).toBeTruthy();
    expect(f.nudge("I will call it again.")).toBeUndefined();
  });
});
