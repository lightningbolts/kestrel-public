// The workspace dashboard (K-16, docs/decisions/0021) reads only the precomputed rows the
// insights job writes. Rows are written here as the superuser, standing in for that job. Checks:
// every panel shows its sources and as-of times, counts link to the bills behind them, rows from
// two clients merge without counting a bill twice, and a guest sees only their client's rows.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { billRows, billsBehind, figureHref, insights, PANELS } from "@/lib/data/insights";
import { addClient } from "@/lib/data/members";
import { addBills, createList } from "@/lib/data/lists";
import { InsightCount, InsightPanelSection } from "@/components/InsightPanel";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k16i-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let outsider: { id: string };
let wsId: string;
let c1: string;
let c2: string;
const AS_OF = "2027-02-20T18:30:00+00:00";
const COUNTED = "2027-02-20T18:40:00+00:00";

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Odette");
  guest = await makeUser(t, "Gwen");
  outsider = await makeUser(t, "Oscar");
  wsId = await makeWorkspace(owner.id, slug, "Dashboard firm");
  await makeWorkspace(outsider.id, `k16x-${t}`, "Other firm");
  const [b1, b2, b3] = core.bills.map((b) => b.id);
  await inWorkspace(owner.id, slug, async (tx) => {
    c1 = await addClient(tx, "Tenants Union");
    c2 = await addClient(tx, "Water District");
    const l1 = await createList(tx, "Tenants bills", c1);
    const l2 = await createList(tx, "Water bills", c2);
    await addBills(tx, l1, core.jurisdictionId, "HB 1, HB 2");
    await addBills(tx, l2, core.jurisdictionId, "HB 2, HB 3");
  });
  await addMember(guest.id, wsId, "guest", c1);
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where id = $1", [wsId]);
    const src = JSON.stringify([{ adapter: "wa-wslws", as_of: AS_OF }]);
    for (const [client, bills, moved] of [
      [c1, [b1, b2], [b1]],
      [c2, [b2, b3], []],
    ] as const) {
      await c.query(
        `insert into app.ws_pipeline (workspace_id, client_id, stage, position, bill_count, moved_this_week, refreshed_at,
                                      bill_ids, moved_bill_ids)
         values ($1, $2, 'passed_origin', 'support', $3, $4, $5, $6::uuid[], $7::uuid[])`,
        [wsId, client, bills.length, moved.length, COUNTED, bills, moved],
      );
      const rows: Record<string, unknown[]> = {
        pipeline: [],
        this_week: [{ kind: "cutoff", on: "2027-02-24", label: "House fiscal committee cutoff", url: null, bill_ids: bills }],
        movers: [],
        scoreboard: [{ position: "support", bill_ids: bills, moved_bill_ids: moved }],
        stale: [],
        states: [{ abbr: "wa", name: "Washington", position: "support", bill_ids: bills, moved_bill_ids: moved }],
      };
      for (const panel of PANELS) {
        await c.query(
          `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
           values ($1, $2, $3, $4::jsonb, $5::jsonb, $6)`,
          [wsId, client, panel, JSON.stringify(rows[panel] ?? []), panel === "movers" ? "[]" : src, COUNTED],
        );
      }
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

describe("workspace dashboard", () => {
  it("merges clients, counting each bill once", async () => {
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    expect(view.billCount).toBe(3);
    expect(view.pipeline).toHaveLength(1);
    expect(view.pipeline[0]!.billIds).toHaveLength(3);
    expect(view.pipeline[0]!.movedBillIds).toEqual([core.bills[0]!.id]);
    const cutoff = view.thisWeek.filter((r) => r.kind === "cutoff");
    expect(cutoff).toHaveLength(1);
    expect(cutoff[0]!.kind === "cutoff" && cutoff[0]!.bill_ids).toHaveLength(3);
    expect(view.scoreboard[0]!.bill_ids).toHaveLength(3);
    // The workspace map's panel merges every client into one row per legislature (K-100).
    expect(view.states.map((s) => s.abbr)).toEqual(["wa"]);
    expect(view.states[0]!.billIds).toHaveLength(3);
    expect(view.states[0]!.movedBillIds).toEqual([core.bills[0]!.id]);
  });

  it("gives every panel its sources and as-of time", async () => {
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    for (const panel of PANELS) {
      const meta = view.meta[panel];
      expect(meta.computedAt?.toISOString()).toBe(new Date(COUNTED).toISOString());
      const html = renderToStaticMarkup(
        <InsightPanelSection name={panel} meta={meta}>
          <p>body</p>
        </InsightPanelSection>,
      );
      // "Updated" appears once in the page head, never in a panel (K-600, audit W12).
      expect(html).not.toContain("Updated ");
      if (panel === "movers") {
        expect(html).toContain("No source is recorded yet.");
      } else {
        expect(meta.sources).toEqual([{ adapter: "wa-wslws", asOf: AS_OF }]);
        expect(html).toMatch(/As of [^<]+, from /);
      }
    }
    const never = renderToStaticMarkup(
      <InsightPanelSection name="stale" meta={{ sources: [], computedAt: null }}>
        <p>body</p>
      </InsightPanelSection>,
    );
    expect(never).toContain("Not counted yet");
  });

  it("links every count to the bills behind it", async () => {
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    const q = { panel: "pipeline" as const, stage: "passed_origin", position: "support", moved: true, client: null };
    const html = renderToStaticMarkup(<InsightCount slug={slug} n={1} q={q} />);
    expect(html).toContain(`href="${figureHref(slug, q).replace(/&/g, "&amp;")}"`);
    expect(renderToStaticMarkup(<InsightCount slug={slug} n={0} q={q} />)).not.toContain("href");
    const rows = await inWorkspace(owner.id, slug, (tx) => billRows(tx, billsBehind(view, q)));
    expect(rows.map((r) => r.identifier)).toEqual(["HB 1"]);
    const cutoff = await inWorkspace(owner.id, slug, (tx) =>
      billRows(tx, billsBehind(view, { panel: "cutoff", on: "2027-02-24", label: "House fiscal committee cutoff" })),
    );
    expect(cutoff.map((r) => r.identifier)).toEqual(["HB 1", "HB 2", "HB 3"]);
  });

  it("shows a guest only their client's rows, whatever client they ask for", async () => {
    const view = await inWorkspace(guest.id, slug, (tx) => insights(tx, c2));
    expect(view.billCount).toBe(2);
    expect(view.pipeline[0]!.billIds.sort()).toEqual([core.bills[0]!.id, core.bills[1]!.id].sort());
    const one = await inWorkspace(owner.id, slug, (tx) => insights(tx, c2));
    expect(one.pipeline[0]!.billIds.sort()).toEqual([core.bills[1]!.id, core.bills[2]!.id].sort());
  });

  it("shows another workspace nothing", async () => {
    const view = await inWorkspace(outsider.id, `k16x-${t}`, (tx) => insights(tx));
    expect(view.billCount).toBe(0);
    expect(view.meta.pipeline.computedAt).toBeNull();
    // Bill ids from this workspace's rows return nothing in theirs.
    const rows = await inWorkspace(outsider.id, `k16x-${t}`, (tx) => billRows(tx, core.bills.map((b) => b.id)));
    expect(rows).toEqual([]);
  });
});

// Each panel's times are in the zone of the bills it cites (decision 0114, PR #144 review): Movers
// cites only its predicted bills, so a Congress-only Movers list prints Eastern time even when the
// pipeline also holds Washington bills.
describe("each panel's zone", () => {
  const t2 = tag();
  const slug2 = `k16z-${t2}`;
  let east: Core;
  let user: { id: string };

  beforeAll(async () => {
    east = await makeCore(t2);
    user = await makeUser(t2, "Zoe");
    const ws = await makeWorkspace(user.id, slug2, "Zone firm");
    const c = await admin();
    try {
      await c.query("update core.jurisdictions set timezone = 'America/New_York' where id = $1", [east.jurisdictionId]);
      await c.query("update app.workspaces set plan = 'team' where id = $1", [ws]);
      const both = [core.bills[0]!.id, east.bills[0]!.id];
      const mover = east.bills[0]!;
      await c.query(
        `insert into app.ws_pipeline (workspace_id, client_id, stage, position, bill_count, moved_this_week, refreshed_at,
                                      bill_ids, moved_bill_ids)
         values ($1, null, 'passed_origin', 'support', 2, 0, $2, $3::uuid[], '{}'::uuid[])`,
        [ws, COUNTED, both],
      );
      const rows: Record<string, unknown[]> = {
        pipeline: [],
        this_week: [],
        movers: [
          { bill_id: mover.id, identifier: mover.identifier, title: "Moved", position: "support", value: 0.6, change: 0.2, as_of: AS_OF },
        ],
        scoreboard: [{ position: "support", bill_ids: both, moved_bill_ids: [] }],
        stale: [],
        states: [],
      };
      for (const panel of PANELS) {
        await c.query(
          `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
           values ($1, null, $2, $3::jsonb, '[]'::jsonb, $4)`,
          [ws, panel, JSON.stringify(rows[panel] ?? []), COUNTED],
        );
      }
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    await cleanup(t2);
  });

  it("uses one zone for every panel on the page (K-600, audit W12)", async () => {
    const view = await inWorkspace(user.id, slug2, (tx) => insights(tx));
    expect(view.billCount).toBe(2);
    expect(view.meta.movers.timeZone).toBe("America/Los_Angeles");
    expect(view.meta.pipeline.timeZone).toBe("America/Los_Angeles");
    expect(view.meta.scoreboard.timeZone).toBe("America/Los_Angeles");
  });
});
