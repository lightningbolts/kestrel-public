import { describe, expect, it } from "vitest";
import { resolveHandles } from "@/lib/assistant/resolve";

const BILL_A = "01a2008d-b4f2-7431-aba9-97324594eec6";
const BILL_B = "01a2198a-9dfe-71b5-a779-b5dcc71ef0c4";
const PERSON = "0b9a3f7e-1c2d-4e5f-8a9b-0c1d2e3f4a5b";

function fakeSearch(calls: unknown[]) {
  return async (name: string, args: Record<string, unknown>) => {
    calls.push({ name, args });
    if (name === "search_bills") {
      const all = [
        { bill_id: BILL_A, identifier: "HB 1960", state: "wa", session: "2025-2026", title: "Renewable energy" },
        { bill_id: BILL_B, identifier: "HB 1960", state: "wa", session: "2023-2024", title: "School staffing" },
        { bill_id: "01a2198a-0000-71b5-a779-b5dcc71ef0c4", identifier: "HB 1960", state: "tx", session: "89", title: "Other" },
      ];
      return { bills: all.filter((b) => !args.state || b.state === args.state) };
    }
    if (String(args.query).toLowerCase().includes("smith")) {
      return { people: [
        { person_id: PERSON, name: "Pat Smith", party: "Democratic", state: "wa", chamber: "House", district: "1" },
        { person_id: BILL_B, name: "Lee Smith", party: "Republican", state: "wa", chamber: "Senate", district: "9" },
      ] };
    }
    return { people: [{ person_id: PERSON, name: "Chris Corry", party: "Republican", state: "wa", chamber: "House", district: "14" }] };
  };
}

describe("names and bill numbers resolve to ids before a lookup (K-803)", () => {
  it("leaves a real id alone and makes no search", async () => {
    const calls: unknown[] = [];
    expect(await resolveHandles("get_bill", { bill_id: BILL_A }, fakeSearch(calls))).toEqual({ kind: "ok", args: { bill_id: BILL_A } });
    expect(calls).toEqual([]);
  });

  it("takes the newest session's bill for a number with its state", async () => {
    const calls: unknown[] = [];
    const r = await resolveHandles("get_bill", { bill_id: "WA HB 1960" }, fakeSearch(calls));
    expect(r).toEqual({ kind: "ok", args: { bill_id: BILL_A } });
    expect(calls).toEqual([{ name: "search_bills", args: { query: "HB 1960", state: "wa", limit: 10 } }]);
  });

  it("accepts a plain-language argument name and a separate state", async () => {
    const r = await resolveHandles("get_vote", { bill: "hb1960", state: "WA" }, fakeSearch([]));
    expect(r).toEqual({ kind: "ok", args: { bill_id: BILL_A } });
  });

  it("returns a short list when the same number exists in several states", async () => {
    const r = await resolveHandles("get_bill", { bill_id: "HB 1960" }, fakeSearch([]));
    expect(r.kind).toBe("choose");
    if (r.kind !== "choose") return;
    expect(r.candidates.map((c) => c.state)).toEqual(["wa", "wa", "tx"]);
  });

  it("resolves a legislator by name", async () => {
    expect(await resolveHandles("get_person", { name: "Chris Corry" }, fakeSearch([]))).toEqual({ kind: "ok", args: { person_id: PERSON } });
    expect(await resolveHandles("get_person_votes", { person_id: "chris corry", limit: 5 }, fakeSearch([]))).toEqual({
      kind: "ok", args: { person_id: PERSON, limit: 5 },
    });
  });

  it("asks which one for an ambiguous name", async () => {
    const r = await resolveHandles("get_person", { person_id: "Smith" }, fakeSearch([]));
    expect(r.kind).toBe("choose");
    if (r.kind !== "choose") return;
    expect(r.candidates.map((c) => c.name)).toEqual(["Pat Smith", "Lee Smith"]);
  });

  it("does not touch tools that take no bill or person", async () => {
    const calls: unknown[] = [];
    expect(await resolveHandles("find_bills", { query: "energy" }, fakeSearch(calls))).toEqual({ kind: "ok", args: { query: "energy" } });
    expect(calls).toEqual([]);
  });

  it("reads a spelled-out state, before the number or as its own argument (K-804)", async () => {
    const calls: { name: string; args: Record<string, unknown> }[] = [];
    expect(await resolveHandles("get_bill", { bill_id: "Washington HB 1960" }, fakeSearch(calls))).toEqual({ kind: "ok", args: { bill_id: BILL_A } });
    expect(await resolveHandles("get_bill", { bill: "HB 1960", state: "Washington" }, fakeSearch(calls))).toEqual({ kind: "ok", args: { bill_id: BILL_A } });
    expect(calls.map((c) => c.args)).toEqual([{ query: "HB 1960", state: "wa", limit: 10 }, { query: "HB 1960", state: "wa", limit: 10 }]);
  });
});
