// A client guest's dashboard counts only the bills the guest can open (K-102, decision 0147).
// The insights job counts a client as a holder of a bill when the client has a position on it and
// any live list tracks it (decision 0143), so the firm's Acme view counts a bill the firm tracks on
// an internal list with Support set for Acme. Row-level security hides that bill from Acme's guest,
// so their counts leave it out. Rows are written here as the superuser, standing in for the job,
// in the shape 0143 gives them: HB 1 is on Acme's list, HB 3 has only Acme's position.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { billPage } from "@/lib/data/billPage";
import { billRows, billsBehind, insights, PANELS, visibleRow } from "@/lib/data/insights";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { readFields, setPosition } from "@/lib/data/positions";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k102-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let acme: string;
let listed: string; // HB 1, on Acme's list
let positionOnly: string; // HB 3, on the firm's internal list, Support for Acme
const COUNTED = "2027-02-20T18:40:00+00:00";
const SRC = JSON.stringify([{ adapter: "wa-wslws", as_of: "2027-02-20T18:30:00+00:00" }]);

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive");
  guest = await makeUser(t, "Gus");
  const wsId = await makeWorkspace(owner.id, slug, "Holder firm");
  listed = core.bills[0]!.id;
  positionOnly = core.bills[2]!.id;
  await inWorkspace(owner.id, slug, async (tx) => {
    acme = await addClient(tx, "Acme");
    const own = await createList(tx, "Acme bills", acme);
    const internal = await createList(tx, "Firm watch", null);
    await addBills(tx, own, core.jurisdictionId, "HB 1");
    await addBills(tx, internal, core.jurisdictionId, "HB 3");
    const support = readFields({ grade: "support" })!;
    expect(await setPosition(tx, listed, acme, support)).toBe("saved");
    expect(await setPosition(tx, positionOnly, acme, support)).toBe("saved");
  });
  await addMember(guest.id, wsId, "guest", acme);
  const bills = [listed, positionOnly];
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where id = $1", [wsId]);
    await c.query(
      `insert into app.ws_pipeline (workspace_id, client_id, stage, position, bill_count, moved_this_week, refreshed_at,
                                    bill_ids, moved_bill_ids)
       values ($1, $2, 'in_committee', 'support', 2, 2, $3, $4::uuid[], $4::uuid[])`,
      [wsId, acme, COUNTED, bills],
    );
    const rows: Record<string, unknown[]> = {
      pipeline: [],
      this_week: [
        { kind: "cutoff", on: "2027-02-24", label: "House policy committee cutoff", url: null, bill_ids: bills },
        { kind: "cutoff", on: "2027-02-25", label: "Senate policy committee cutoff", url: null, bill_ids: [positionOnly] },
        ...bills.map((id, n) => ({
          kind: "hearing",
          at: `2027-02-2${2 + n}T17:00:00+00:00`,
          status: "scheduled",
          location: null,
          committee: "Labor",
          bill_id: id,
          identifier: n ? "HB 3" : "HB 1",
          title: "Bill",
          position: "support",
        })),
      ],
      movers: bills.map((id, n) => ({
        bill_id: id,
        identifier: n ? "HB 3" : "HB 1",
        title: "Bill",
        position: "support",
        value: 0.5,
        change: 0.2,
        as_of: "2027-02-20",
      })),
      scoreboard: [{ position: "support", bill_ids: bills, moved_bill_ids: bills }],
      stale: bills.map((id, n) => ({
        bill_id: id,
        identifier: n ? "HB 3" : "HB 1",
        title: "Bill",
        position: "support",
        stage: "in_committee",
        last_action_on: "2027-01-20",
        days: 31,
      })),
      states: [{ abbr: "wa", name: "Washington", position: "support", bill_ids: bills, moved_bill_ids: [] }],
    };
    for (const panel of PANELS) {
      await c.query(
        `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
         values ($1, $2, $3, $4::jsonb, $5::jsonb, $6)`,
        [wsId, acme, panel, JSON.stringify(rows[panel] ?? []), SRC, COUNTED],
      );
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

describe("a client guest's counts", () => {
  it("count only the bill on the guest's client list, and open it", async () => {
    const view = await inWorkspace(guest.id, slug, (tx) => insights(tx));
    expect(view.billCount).toBe(1);
    expect(view.pipeline.map((c) => [c.billIds, c.movedBillIds])).toEqual([[[listed], [listed]]]);
    expect(view.scoreboard).toEqual([{ position: "support", bill_ids: [listed], moved_bill_ids: [listed] }]);
    expect(view.movers.map((m) => m.bill_id)).toEqual([listed]);
    expect(view.stale.map((s) => s.bill_id)).toEqual([listed]);
    expect(view.states.map((s) => s.billIds)).toEqual([[listed]]);
    const week = view.thisWeek.map((r) => (r.kind === "cutoff" ? [r.label, r.bill_ids] : [r.kind, r.bill_id]));
    // The Senate cutoff counted only the position-only bill, so it is gone.
    expect(week).toEqual([
      ["hearing", listed],
      ["House policy committee cutoff", [listed]],
    ]);

    // Every count opens the same bills.
    for (const q of [
      { panel: "pipeline" as const, stage: "in_committee", position: "support" },
      { panel: "pipeline" as const, moved: true },
      { panel: "scoreboard" as const, position: "support" },
      { panel: "cutoff" as const, on: "2027-02-24", label: "House policy committee cutoff" },
    ]) {
      const ids = billsBehind(view, q);
      const rows = await inWorkspace(guest.id, slug, (tx) => billRows(tx, ids));
      expect(rows.map((r) => r.billId)).toEqual(ids);
      expect(ids).toEqual([listed]);
    }
    expect(await inWorkspace(guest.id, slug, (tx) => billPage(tx, listed))).not.toBeNull();
    expect(await inWorkspace(guest.id, slug, (tx) => billPage(tx, positionOnly))).toBeNull();
  });

  it("leave a firm member's counts as they were", async () => {
    for (const client of [null, acme]) {
      const view = await inWorkspace(owner.id, slug, (tx) => insights(tx, client));
      expect(view.billCount).toBe(2);
      expect(view.scoreboard[0]!.bill_ids.sort()).toEqual([listed, positionOnly].sort());
      expect(view.thisWeek.filter((r) => r.kind === "cutoff")).toHaveLength(2);
      expect(view.movers).toHaveLength(2);
      expect(view.states[0]!.billIds.sort()).toEqual([listed, positionOnly].sort());
      const ids = billsBehind(view, { panel: "scoreboard", position: "support" });
      const rows = await inWorkspace(owner.id, slug, (tx) => billRows(tx, ids));
      expect(rows.map((r) => r.billId).sort()).toEqual(ids.slice().sort());
    }
  });
});

describe("visibleRow", () => {
  const keep = new Set(["a"]);
  it("passes every row for a firm member", () => {
    expect(visibleRow({ bill_id: "b" }, null)).toEqual({ bill_id: "b" });
  });
  it("drops a row whose bills are all out of view, and cuts the rest", () => {
    expect(visibleRow({ bill_id: "b" }, keep)).toBeNull();
    expect(visibleRow({ bill_ids: ["b"], moved_bill_ids: ["b"] }, keep)).toBeNull();
    expect(visibleRow({ state: "WA", bill_ids: ["a", "b"], moved_bill_ids: ["b"] }, keep)).toEqual({
      state: "WA",
      bill_ids: ["a"],
      moved_bill_ids: [],
    });
  });
});
