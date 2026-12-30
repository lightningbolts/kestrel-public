// The K-242 dashboard panels (decision 0318): the team's last 7 days and the pipeline over time.
// Rows are written here as the superuser, standing in for the insights job. Checks: the team panel
// reaches members only (never a client guest, never a one-client view), every count links to its
// bills, the trend counts each bill once a day across clients, filters by side and legislature,
// and turns into a table under 20 bills.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { billsBehind, figureHref, insights, pipelineTrend, trendBills, trendSample, type TrendDay } from "@/lib/data/insights";
import { addClient } from "@/lib/data/members";
import { addBills, createList } from "@/lib/data/lists";
import { TeamPanel, TrendPanel } from "@/components/InsightTeam";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k242-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let guest: { id: string };
let c1: string;
let c2: string;
const COUNTED = "2027-02-20T18:40:00+00:00";

// Days inside the trend's window, whatever day the test runs.
function daysAgo(n: number): string {
  const d = new Date(Date.now() - n * 86_400_000);
  return d.toLocaleDateString("en-CA", { timeZone: "America/Los_Angeles" });
}
const D1 = daysAgo(2);
const D2 = daysAgo(1);

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Odile");
  editor = await makeUser(t, "Eli");
  guest = await makeUser(t, "Gale");
  const wsId = await makeWorkspace(owner.id, slug, "Team firm");
  const [b1, b2, b3] = core.bills.map((b) => b.id) as [string, string, string];
  await inWorkspace(owner.id, slug, async (tx) => {
    c1 = await addClient(tx, "Tenants Union");
    c2 = await addClient(tx, "Water District");
    await addBills(tx, await createList(tx, "Tenants bills", c1), core.jurisdictionId, "HB 1, HB 2");
    await addBills(tx, await createList(tx, "Water bills", c2), core.jurisdictionId, "HB 2, HB 3");
  });
  await addMember(editor.id, wsId, "editor");
  await addMember(guest.id, wsId, "guest", c1);
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where id = $1", [wsId]);
    const team = [
      {
        kind: "member", user_id: owner.id, name: "Odile", role: "owner",
        position_bill_ids: [b1, b3], note_bill_ids: [], contacts_by_bill: {}, contacts_other: 0,
      },
      {
        kind: "member", user_id: editor.id, name: "Eli", role: "editor",
        position_bill_ids: [], note_bill_ids: [b2], contacts_by_bill: { [b2]: 2, [b3]: 1 }, contacts_other: 1,
      },
      { kind: "unassigned", bill_ids: [b1, b2] },
    ]; // prettier-ignore
    await c.query(
      `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
       values ($1, null, 'team', $2::jsonb, $3::jsonb, $4)`,
      [wsId, JSON.stringify(team), JSON.stringify([{ adapter: "app", as_of: COUNTED }]), COUNTED],
    );
    // Day 1: b1 and b2 in committee for c1 (support); b2 and b3 for c2 (oppose), so b2 is in two
    // cells. Day 2: b1 moved past committee and b3 was enacted.
    const cells: [string, string, string, string, string[]][] = [
      [D1, c1, "in_committee", "support", [b1, b2]],
      [D1, c2, "in_committee", "oppose", [b2, b3]],
      [D2, c1, "passed_committee", "support", [b1]],
      [D2, c1, "in_committee", "support", [b2]],
      [D2, c2, "in_committee", "oppose", [b2]],
      [D2, c2, "enacted", "oppose", [b3]],
      // Dead bills leave the trend.
      [D2, c2, "dead", "oppose", [b1]],
    ];
    for (const [day, client, stage, position, ids] of cells) {
      await c.query(
        `insert into app.ws_pipeline_daily (workspace_id, client_id, day, stage, position, bill_count, bill_ids, computed_at)
         values ($1, $2, $3, $4, $5, $6, $7::uuid[], $8)`,
        [wsId, client, day, stage, position, ids.length, ids, COUNTED],
      );
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

describe("team this week", () => {
  it("lists members and links every count to its bills", async () => {
    const [b1, b2, b3] = core.bills.map((b) => b.id);
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    expect(view.team?.members.map((m) => m.name)).toEqual(["Odile", "Eli"]);
    const eli = view.team?.members.find((m) => m.user_id === editor.id);
    expect(eli?.contacts).toBe(4);
    expect(billsBehind(view, { panel: "team", member: owner.id, what: "positions" }).sort()).toEqual([b1, b3].sort());
    expect(billsBehind(view, { panel: "team", member: editor.id, what: "contacts" }).sort()).toEqual([b2, b3].sort());
    expect(billsBehind(view, { panel: "team", what: "unassigned" }).sort()).toEqual([b1, b2].sort());
    const html = renderToStaticMarkup(<TeamPanel view={view} ctx={{ slug, client: null, j: null }} />);
    expect(html).toContain(
      figureHref(slug, { panel: "team", member: editor.id, what: "notes", client: null, j: null }).replace(/&/g, "&amp;"),
    );
    expect(html).toContain("Editor");
    expect(html).toContain("1 with no tracked bill");
  });

  it("is never shown to a client guest or in a one-client view", async () => {
    const asGuest = await inWorkspace(guest.id, slug, (tx) => insights(tx));
    expect(asGuest.team).toBeNull();
    const oneClient = await inWorkspace(owner.id, slug, (tx) => insights(tx, c1));
    expect(oneClient.team).toBeNull();
    expect(renderToStaticMarkup(<TeamPanel view={asGuest} ctx={{ slug, client: null, j: null }} />)).toBe("");
  });
});

describe("pipeline over time", () => {
  it("counts each bill once a day by stage group", async () => {
    const trend = await inWorkspace(owner.id, slug, (tx) => pipelineTrend(tx, null, null));
    const [d1, d2] = trend.days;
    expect(trend.days.map((d) => d.day)).toEqual([D1, D2]);
    expect(d1?.counts.committee).toBe(3);
    expect(d1?.total).toBe(3);
    expect(d2?.counts).toEqual({ committee: 1, moving: 1, passed: 0, enacted: 1 });
    expect(d2?.total).toBe(3);
    expect(trend.billCount).toBe(3);
  });

  it("filters by side and finds the bills behind a number", async () => {
    const [b1, b2, b3] = core.bills.map((b) => b.id);
    const oppose = await inWorkspace(owner.id, slug, (tx) => pipelineTrend(tx, null, null, "oppose"));
    expect(oppose.days.at(-1)?.counts).toEqual({ committee: 1, moving: 0, passed: 0, enacted: 1 });
    const ids = await inWorkspace(owner.id, slug, (tx) =>
      trendBills(tx, { panel: "trend", on: D1, bucket: "committee", lean: "support" }),
    );
    expect(ids.sort()).toEqual([b1, b2].sort());
    const all = await inWorkspace(owner.id, slug, (tx) => trendBills(tx, { panel: "trend", on: D2 }));
    expect(all.sort()).toEqual([b1, b2, b3].sort());
  });

  it("cuts a client guest to their client's rows and bills", async () => {
    const [b1, b2] = core.bills.map((b) => b.id);
    const trend = await inWorkspace(guest.id, slug, (tx) => pipelineTrend(tx, c2, null));
    expect(trend.days.at(-1)?.counts).toEqual({ committee: 1, moving: 1, passed: 0, enacted: 0 });
    const ids = await inWorkspace(guest.id, slug, (tx) => trendBills(tx, { panel: "trend", on: D2, client: c2 }));
    expect(ids.sort()).toEqual([b1, b2].sort());
  });

  it("shows a table, not a chart, under 20 bills, and links every count", async () => {
    const trend = await inWorkspace(owner.id, slug, (tx) => pipelineTrend(tx, null, null));
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    const html = renderToStaticMarkup(
      <TrendPanel trend={trend} meta={view.meta.pipeline} ctx={{ slug, client: null, j: null }} side="all" sideHref={() => "#"} />,
    );
    expect(html).not.toContain("data-trend-chart");
    expect(html).toContain("data-trend-table");
    expect(html).toContain(
      figureHref(slug, { panel: "trend", on: D2, bucket: "enacted", lean: "all", client: null, j: null }).replace(/&/g, "&amp;"),
    );
    // The update time shows once in the page head; the panel keeps its source line (K-600, W12).
    expect(html).not.toContain("Updated");
    expect(html).toContain('<p class="source">');
  });

  it("samples one day a week past a month", () => {
    const days: TrendDay[] = Array.from({ length: 45 }, (_, i) => ({
      day: `2027-01-${String(i + 1).padStart(2, "0")}`,
      total: i,
      counts: { committee: i, moving: 0, passed: 0, enacted: 0 },
    }));
    const s = trendSample(days);
    expect(s.at(-1)?.total).toBe(44);
    expect(s).toHaveLength(7);
    expect(s[1]!.total - s[0]!.total).toBe(7);
  });
});
