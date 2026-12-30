// K-917 (decision 0818): the caught-up line's cutoff rules are a port of the worker's
// services/ingest/src/kestrel_ingest/insights/cutoffs.py, and the split into near (3 days or
// fewer, design spec section 11) and missed follows compute.py's `_cutoff_panel`.
import { describe, expect, it } from "vitest";
import {
  CUTOFF_WARN_DAYS,
  cutoffApplies,
  cutoffBinds,
  cutoffCleared,
  cutoffDay,
  cutoffTriage,
  daysLeftText,
  reviewHref,
  type CutoffFacts,
  type SessionCutoff,
  type TrackedBill,
} from "@/lib/data/triage";

const H = "house";
const S = "senate";
const facts = (stage: string, extra: Partial<CutoffFacts> = {}): CutoffFacts => ({
  stage,
  origin: H,
  passed: [],
  referred: [],
  ...extra,
});

describe("cutoff applicability, as cutoffs.py", () => {
  it("binds origin cutoffs to bills from that chamber and opposite cutoffs to the other's", () => {
    const f = facts("in_committee");
    expect(cutoffApplies("policy_committee_origin", H, f)).toBe(true);
    expect(cutoffApplies("policy_committee_origin", S, f)).toBe(false);
    expect(cutoffApplies("policy_committee_opposite", S, f)).toBe(true);
    expect(cutoffApplies("policy_committee_opposite", H, f)).toBe(false);
    // A cutoff that names no chamber binds either way; so does a bill with no origin.
    expect(cutoffApplies("floor_origin", null, f)).toBe(true);
    expect(cutoffApplies("floor_opposite", H, facts("in_committee", { origin: null }))).toBe(true);
  });

  it("binds nothing for a closed bill or an `other` cutoff", () => {
    for (const stage of ["enacted", "vetoed", "dead"]) expect(cutoffApplies("floor_origin", H, facts(stage))).toBe(false);
    expect(cutoffApplies("other", H, facts("in_committee"))).toBe(false);
  });

  it("clears a cutoff once the stage that clears it is reached", () => {
    expect(cutoffCleared("floor_origin", H, facts("passed_origin"))).toBe(true);
    expect(cutoffCleared("floor_origin", H, facts("passed_committee"))).toBe(false);
    expect(cutoffCleared("floor_opposite", S, facts("passed_origin"))).toBe(false);
    expect(cutoffCleared("sine_die", null, facts("passed_both"))).toBe(true);
  });

  it("clears the policy cutoff on a committee passage, and exempts a bill sent to a fiscal committee", () => {
    expect(cutoffBinds("policy_committee_origin", H, facts("in_committee"))).toBe(true);
    expect(cutoffBinds("policy_committee_origin", H, facts("in_committee", { passed: [{ chamber: H, kind: "policy" }] }))).toBe(false);
    // Referred to Appropriations: the policy cutoff excludes the fiscal committees.
    expect(cutoffBinds("policy_committee_origin", H, facts("in_committee", { referred: [{ chamber: H, kind: "fiscal" }] }))).toBe(false);
    // A passage in the other chamber does not count for this one.
    expect(cutoffBinds("policy_committee_origin", H, facts("in_committee", { passed: [{ chamber: S, kind: "policy" }] }))).toBe(true);
  });

  it("binds the fiscal cutoff only to bills in a fiscal committee", () => {
    const policyOnly = facts("passed_committee", { passed: [{ chamber: H, kind: "policy" }] });
    expect(cutoffBinds("fiscal_committee_origin", H, policyOnly)).toBe(false);
    const inFiscal = facts("passed_committee", {
      passed: [{ chamber: H, kind: "policy" }],
      referred: [{ chamber: H, kind: "fiscal" }],
    });
    expect(cutoffBinds("fiscal_committee_origin", H, inFiscal)).toBe(true);
    expect(
      cutoffBinds("fiscal_committee_origin", H, { ...inFiscal, passed: [...inFiscal.passed, { chamber: H, kind: "fiscal" }] }),
    ).toBe(false);
  });

  it("reads an opposite cutoff with no chamber in every chamber but the origin", () => {
    const f = facts("in_second_chamber", { passed: [{ chamber: H, kind: "policy" }] });
    expect(cutoffBinds("policy_committee_opposite", null, f)).toBe(true);
    expect(cutoffBinds("policy_committee_opposite", null, { ...f, passed: [...f.passed, { chamber: S, kind: "policy" }] })).toBe(false);
  });
});

describe("near and missed cutoffs", () => {
  const bill = (id: string, inSession = true): TrackedBill => ({ billId: id, identifier: id.toUpperCase(), sessionId: "s1", inSession });
  const cutoff = (kind: string, chamber: string | null, on: string, daysLeft: number, extra: Partial<SessionCutoff> = {}): SessionCutoff => ({
    sessionId: "s1",
    kind,
    chamber,
    chamberName: chamber === H ? "House" : "Senate",
    on,
    label: `${kind} cutoff`,
    exemptNote: null,
    daysLeft,
    live: true,
    ...extra,
  });

  it("warns at 3 days or fewer, never at 4", () => {
    expect(CUTOFF_WARN_DAYS).toBe(3);
    const f = new Map([["hb1", facts("passed_origin")], ["hb2", facts("passed_origin")]]);
    const three = cutoffTriage([bill("hb1")], [cutoff("floor_opposite", S, "2027-02-13", 3)], f);
    expect(three.near.map((c) => c.billId)).toEqual(["hb1"]);
    const four = cutoffTriage([bill("hb1")], [cutoff("floor_opposite", S, "2027-02-14", 4)], f);
    expect(four.near).toEqual([]);
    const today = cutoffTriage([bill("hb2")], [cutoff("floor_opposite", S, "2027-02-10", 0)], f);
    expect(today.near.map((c) => c.daysLeft)).toEqual([0]);
  });

  it("lists a bill that missed a live cutoff once, under the latest, and not as near a later one", () => {
    const f = new Map([["hb1", facts("in_committee")]]);
    const { near, missed } = cutoffTriage(
      [bill("hb1")],
      [
        cutoff("policy_committee_origin", H, "2027-02-01", -9, { exemptNote: "Budget bills are exempt." }),
        cutoff("fiscal_committee_origin", H, "2027-02-05", -5),
        cutoff("floor_origin", H, "2027-02-12", 2),
      ],
      new Map([["hb1", { ...f.get("hb1")!, referred: [{ chamber: H, kind: "fiscal" }] }]]),
    );
    // Referred to a fiscal committee: exempt from the policy cutoff, bound by the fiscal one.
    expect(missed).toHaveLength(1);
    expect(missed[0]).toMatchObject({ billId: "hb1", on: "2027-02-05" });
    expect(near).toEqual([]);
  });

  it("ignores a missed cutoff of a session no longer live, and a bill out of session", () => {
    const f = new Map([["hb1", facts("in_committee")], ["hb2", facts("in_committee")]]);
    const dead = cutoff("policy_committee_origin", H, "2026-02-01", -370, { live: false });
    expect(cutoffTriage([bill("hb1")], [dead], f).missed).toEqual([]);
    const past = cutoff("policy_committee_origin", H, "2027-02-01", -9);
    expect(cutoffTriage([bill("hb2", false)], [past], f).missed).toEqual([]);
  });

  it("keeps the soonest near cutoff per bill, and only bills of the cutoff's session", () => {
    const f = new Map([["hb1", facts("passed_committee")], ["hb9", facts("passed_committee")]]);
    const other: TrackedBill = { ...bill("hb9"), sessionId: "s2" };
    const { near } = cutoffTriage(
      [bill("hb1"), other],
      [cutoff("floor_origin", H, "2027-02-11", 1), cutoff("floor_opposite", null, "2027-02-12", 2)],
      f,
    );
    expect(near.map((c) => [c.billId, c.on])).toEqual([["hb1", "2027-02-11"]]);
  });

  it("says the day as the spec does", () => {
    expect(cutoffDay("2027-02-14")).toBe("February 14");
    expect(cutoffDay("2025-02-14", { weekday: true })).toBe("Friday, February 14");
    expect(daysLeftText(0)).toBe("today");
    expect(daysLeftText(1)).toBe("1 day");
    expect(daysLeftText(3)).toBe("3 days");
  });
});

describe("the review link", () => {
  it("opens the exact pair from the position's version to the newest", () => {
    const href = reviewHref("acme", { billId: "b1", clientId: "c1", fromId: "v1", toId: "v3" });
    expect(href).toBe("/w/acme/bills/b1?tab=text&from=v1&to=v3&review=c1#diff");
    expect(reviewHref("acme", { billId: "b1", clientId: null, fromId: null, toId: "v3" })).toBe(
      "/w/acme/bills/b1?tab=text&review=workspace#diff",
    );
  });
});
