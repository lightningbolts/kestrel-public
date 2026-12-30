import { describe, expect, it } from "vitest";
import { handleArgumentNames, resolveCommittee } from "@/lib/assistant/resolve";

const FIN = { committee_id: "01a1ffa4-6264-7740-a576-b98dd74fd106", name: "Finance", chamber: "House of Representatives", state: "WA", active: true };
const OLD = { committee_id: "22222222-2222-4222-8222-222222222222", name: "Finance (old)", chamber: "House of Representatives", state: "WA", active: false };

function find(calls: Record<string, unknown>[], rows: unknown[] = [FIN]) {
  return async (_name: string, args: Record<string, unknown>) => { calls.push(args); return { committees: rows }; };
}

describe("a committee named in place of its id (K-807)", () => {
  it("reads a state and chamber from the name and resolves the one match", async () => {
    const calls: Record<string, unknown>[] = [];
    expect(await resolveCommittee("get_hearings", { committee_id: "Washington House Finance" }, find(calls))).toEqual({
      kind: "ok", args: { committee_id: FIN.committee_id },
    });
    expect(calls).toEqual([{ query: "House Finance", state: "wa" }]);
  });

  it("takes a committee alias and state, and drops get_committee's state", async () => {
    const calls: Record<string, unknown>[] = [];
    expect(await resolveCommittee("get_committee", { committee: "House Finance", state: "WA" }, find(calls))).toEqual({
      kind: "ok", args: { committee_id: FIN.committee_id },
    });
    expect(calls).toEqual([{ query: "House Finance", state: "wa" }]);
  });

  it("prefers the one active committee, and offers a choice otherwise", async () => {
    expect(await resolveCommittee("get_committee", { committee_id: "Finance" }, find([], [OLD, FIN]))).toEqual({
      kind: "ok", args: { committee_id: FIN.committee_id },
    });
    const two = await resolveCommittee("get_committee", { committee_id: "Finance" }, find([], [FIN, { ...FIN, committee_id: "33333333-3333-4333-8333-333333333333", state: "OR" }]));
    expect(two).toMatchObject({ kind: "choose", field: "committee_id", query: "Finance" });
  });

  it("leaves ids, empty filters, and other tools alone; says when nothing matched", async () => {
    const calls: Record<string, unknown>[] = [];
    expect(await resolveCommittee("get_hearings", { state: "wa" }, find(calls))).toEqual({ kind: "ok", args: { state: "wa" } });
    expect(await resolveCommittee("get_committee", { committee_id: FIN.committee_id }, find(calls))).toEqual({ kind: "ok", args: { committee_id: FIN.committee_id } });
    expect(await resolveCommittee("get_bill", { bill_id: "x" }, find(calls))).toEqual({ kind: "ok", args: { bill_id: "x" } });
    expect(calls).toHaveLength(0);
    expect(await resolveCommittee("get_committee", { committee_id: "Nothing" }, find([], []))).toEqual({ kind: "none", field: "committee_id", query: "Nothing" });
    expect(handleArgumentNames("get_hearings")).toContain("committee");
  });
});
