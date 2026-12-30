// K-820: the K-817 run after K-819 failed "What bills are on my lists?" on a made-up workspace
// next to a real list_id, and "What bills has Chris Corry sponsored?" on a made-up state.
import { describe, expect, it } from "vitest";
import { resolveList } from "@/lib/assistant/resolve";
import { widenEmptySearch } from "@/lib/assistant/widen";

const L1 = "01a2005f-ce6f-7858-8dfc-c260c82e928f";
const SPONSOR = "01a2015f-b3b0-7028-9be9-aaa83e090010";

describe("a list's own workspace replaces one the model named (K-820)", () => {
  it("finds the list's workspace when the named one is dropped", async () => {
    const search = async () => ({ workspaces: [{ workspace: "acme", name: "Acme Strategies", lists: [{ list_id: L1, name: "Housing", client: null, bills: 31 }] }] });
    expect(await resolveList("get_list", { workspace: undefined, list_id: L1 }, search)).toEqual({ kind: "ok", args: { workspace: "acme", list_id: L1 } });
  });
});

describe("a sponsor's bills under a made-up state are widened (K-820)", () => {
  it("drops the state when the sponsor's bills are empty under it", async () => {
    const out = await widenEmptySearch("find_bills", { sponsor: SPONSOR, states: ["pa"] }, async (a) => ({ bills: a.states ? [] : [{ identifier: "HB 1234" }] })) as Record<string, unknown>;
    expect(out.bills).toEqual([{ identifier: "HB 1234" }]);
    expect(out.widened).toMatch(/states=\["pa"\]/);
  });

  it("leaves a state filter with no sponsor alone", async () => {
    const empty = { bills: [] };
    expect(await widenEmptySearch("find_bills", { states: ["pa"], query: "zz" }, async () => empty)).toBe(empty);
  });
});
