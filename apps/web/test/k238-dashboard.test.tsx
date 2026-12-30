// The K-238 and K-239 dashboard panels (decision 0315): needs attention, cutoffs, this week by day,
// and the district map. Rows are written here as the superuser, standing in for the insights job.
// Checks: two clients' rows merge without counting a bill twice, every count links to its bills, a
// client guest sees only their client's bills, and the district figures read under row-level
// security, cut to the guest's bills.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import {
  billsBehind,
  districtBills,
  districtFigure,
  districtMembers,
  figureHref,
  insights,
  legislatureParam,
  PANELS,
  visibleRow,
} from "@/lib/data/insights";
import { workspaceHome } from "@/lib/data/menu";
import { addClient } from "@/lib/data/members";
import { addBills, createList } from "@/lib/data/lists";
import {
  AttentionPanel,
  CutoffsPanel,
  defaultMap,
  DistrictsPanel,
  WeekPanel,
  WEEK_ROWS,
} from "@/components/InsightAttention";
import { boundsOf, districtShades } from "@/components/map/WorkspaceDistrictMap";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k238-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let outsider: { id: string };
let wsId: string;
let c1: string;
let c2: string;
let d1: string;
let d2: string;
let p1: string;
let p2: string;
const CUTOFF = "00000000-0000-4000-8000-000000000236";
const AS_OF = "2027-02-20T18:30:00+00:00";
const COUNTED = "2027-02-20T18:40:00+00:00";

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Odile");
  guest = await makeUser(t, "Gale");
  outsider = await makeUser(t, "Otto");
  wsId = await makeWorkspace(owner.id, slug, "Attention firm");
  await makeWorkspace(outsider.id, `k238x-${t}`, "Other firm");
  const [b1, b2, b3] = core.bills.map((b) => b.id) as [string, string, string];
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
    const district = async (code: string) =>
      (
        await c.query<{ id: string }>(
          `insert into core.districts (chamber_id, plan_year, valid_from, code, name, seats, geom, centroid)
           values ($1, 2022, '2022-01-01', $2, $3, 1,
                   ST_Multi(ST_Buffer(ST_MakePoint(-120, 47)::geography, 500)::geometry)::geography,
                   ST_MakePoint(-120, 47)::geography) returning id`,
          [core.lower, code, `District ${code}`],
        )
      ).rows[0]!.id;
    const person = async (name: string, districtId: string, party: string) => {
      const id = (
        await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [
          name,
        ])
      ).rows[0]!.id;
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)
         values ($1, $2, $3, $4, '2025-01-13')`,
        [id, core.lower, districtId, party],
      );
      return id;
    };
    d1 = await district("1");
    d2 = await district("2");
    p1 = await person(`Rep One ${t}`, d1, "Democratic");
    p2 = await person(`Rep Two ${t}`, d2, "Republican");
    const src = JSON.stringify([{ adapter: "wa-wslws", as_of: AS_OF }]);
    for (const [client, bills] of [
      [c1, [b1, b2]],
      [c2, [b2, b3]],
    ] as const) {
      const rows: Record<string, unknown[]> = {
        attention: [
          { key: "cutoff_risk", bill_ids: [bills[0]] },
          { key: "hearings", bill_ids: bills },
          { key: "votes", bill_ids: [] },
          { key: "review", bill_ids: [] },
          { key: "no_position", bill_ids: [bills[1]] },
        ],
        cutoffs: [
          {
            kind: "upcoming",
            id: CUTOFF,
            cutoff_kind: "policy_committee_origin",
            chamber: core.lower,
            chamber_name: "House",
            on: "2027-02-22",
            label: "House policy committee cutoff",
            exempt_note: "Budget bills are exempt.",
            url: null,
            days_left: 2,
            abbr: core.abbr,
            legislature: "Test Legislature",
            risk_bill_ids: [bills[0]],
            threat_bill_ids: [bills[1]],
            other_bill_ids: [],
          },
          {
            kind: "missed",
            bill_id: bills[1],
            identifier: client === c1 ? "HB 2" : "HB 3",
            title: "Missed",
            position: "oppose",
            on: "2027-02-10",
            label: "Fiscal cutoff",
            exempt_note: null,
            url: null,
            abbr: core.abbr,
            cutoff_kind: "fiscal_committee_origin",
          },
        ],
        this_week: [
          {
            kind: "hearing",
            at: "2027-02-23T07:30:00Z",
            day: "2027-02-22",
            tz: "America/Los_Angeles",
            abbr: core.abbr,
            legislature: "Test Legislature",
            status: "scheduled",
            location: "Hearing Room A",
            committee: "Housing",
            agenda_url: "https://example.test/agenda",
            item_id: "1",
            testimony: {
              orgs: { pro: 2, con: 1, other: 0 },
              org_names: {
                pro: ["Tenants Union", "Renters Guild"],
                con: ["Landlords"],
                other: [],
              },
              people: { pro: 44, con: 12, other: 0 },
            },
            bill_id: bills[0],
            identifier: client === c1 ? "HB 1" : "HB 2",
            title: "Heard",
            position: "support",
          },
        ],
        districts: [
          {
            layer: "lower",
            abbr: "wa",
            bill_ids: bills,
            members: 2,
            bbox: [-124.8, 45.5, -116.9, 49.0],
            // One cast with no linked person on each bill; the merged map counts each bill once.
            unlinked_casts: 2,
            unlinked_by_bill: Object.fromEntries(bills.map((b) => [b, 1])),
          },
        ],
      };
      for (const panel of PANELS) {
        await c.query(
          `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
           values ($1, $2, $3, $4::jsonb, $5::jsonb, $6)`,
          [wsId, client, panel, JSON.stringify(rows[panel] ?? []), src, COUNTED],
        );
      }
      // Rep One sponsors the client's first bill; Rep Two voted against the second.
      await c.query(
        `insert into app.ws_district_figures (workspace_id, client_id, layer, district_id, person_id, abbr,
                                              sponsored, prime, gatekeeper, chair, with_us, against_us, computed_at)
         values ($1, $2, 'lower', $3, $4, 'wa', $5::uuid[], $5::uuid[], '{}', '{}', '{}', '{}', $9),
                ($1, $2, 'lower', $6, $7, 'wa', '{}', '{}', $8::uuid[], '{}', '{}', $8::uuid[], $9)`,
        [wsId, client, d1, p1, [bills[0]], d2, p2, [bills[1]], COUNTED],
      );
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from app.ws_district_figures where district_id = any($1::uuid[])", [[d1, d2]]);
    await c.query("delete from core.person_roles where person_id = any($1::uuid[])", [[p1, p2]]);
    await c.query("delete from core.people where id = any($1::uuid[])", [[p1, p2]]);
    await c.query("delete from core.districts where id = any($1::uuid[])", [[d1, d2]]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

describe("needs attention and cutoffs", () => {
  it("merges clients, counting each bill once", async () => {
    const [b1, b2, b3] = core.bills.map((b) => b.id);
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    expect(view.attention.cutoff_risk.sort()).toEqual([b1, b2].sort());
    expect(view.attention.hearings.sort()).toEqual([b1, b2, b3].sort());
    expect(view.attention.votes).toEqual([]);
    expect(view.cutoffs.upcoming).toHaveLength(1);
    const c = view.cutoffs.upcoming[0]!;
    expect(c.risk_bill_ids.sort()).toEqual([b1, b2].sort());
    expect(c.threat_bill_ids.sort()).toEqual([b2, b3].sort());
    expect(view.cutoffs.missed.map((m) => m.identifier)).toEqual(["HB 2", "HB 3"]);
    expect(
      billsBehind(view, {
        panel: "cutoffs",
        cutoff: CUTOFF,
        side: "threat",
      }).sort(),
    ).toEqual([b2, b3].sort());
    expect(billsBehind(view, { panel: "cutoffs", cutoff: "missed" }).sort()).toEqual([b2, b3].sort());
    expect(billsBehind(view, { panel: "attention", key: "no_position" }).sort()).toEqual([b2, b3].sort());
    for (const p of ["attention", "cutoffs", "districts"] as const) {
      expect(view.meta[p].computedAt?.toISOString()).toBe(new Date(COUNTED).toISOString());
      expect(view.meta[p].sources).toEqual([{ adapter: "wa-wslws", asOf: AS_OF }]);
    }
  });

  it("links every count and marks a near cutoff", async () => {
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    const ctx = { slug, client: null, j: null };
    const attention = renderToStaticMarkup(<AttentionPanel view={view} ctx={ctx} />);
    const href = figureHref(slug, {
      panel: "attention",
      key: "hearings",
    }).replace(/&/g, "&amp;");
    expect(attention).toContain(`href="${href}"`);
    expect(attention).toContain("As of ");
    const cutoffs = renderToStaticMarkup(<CutoffsPanel view={view} ctx={ctx} />);
    expect(cutoffs).toContain('class="warn-text" data-days="2"');
    expect(cutoffs).toContain(
      figureHref(slug, {
        panel: "cutoffs",
        cutoff: CUTOFF,
        side: "risk",
      }).replace(/&/g, "&amp;"),
    );
    expect(cutoffs).toContain("Likely dead under the");
    expect(cutoffs).toContain("Budget bills are exempt.");
  });

  it("groups this week by the legislature's day and shows sign-ins as counts", async () => {
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    const html = renderToStaticMarkup(
      <WeekPanel view={view} ctx={{ slug, client: null, j: null }} all={false} allHref="#" />,
    );
    // 07:30 UTC on the 23rd is 11:30 PM Pacific on the 22nd.
    expect(html).toContain('data-day="2027-02-22"');
    expect(html).toContain("11:30");
    expect(html).toContain("Hearing Room A");
    expect(html).toContain("44 people");
    expect(html).toContain("Tenants Union, Renters Guild");
    expect(html).not.toContain("Show all");
    expect(WEEK_ROWS).toBe(60);
  });

  it("shows a client guest only their client's bills", async () => {
    const [b1, b2, b3] = core.bills.map((b) => b.id);
    const view = await inWorkspace(guest.id, slug, (tx) => insights(tx, c2));
    expect(view.attention.hearings.sort()).toEqual([b1, b2].sort());
    expect(view.attention.hearings).not.toContain(b3);
    const c = view.cutoffs.upcoming[0]!;
    expect(c.threat_bill_ids).toEqual([b2]);
    expect(view.cutoffs.missed.map((m) => m.bill_id)).toEqual([b2]);
    // The unlinked casts are the guest's client's: its two bills, not the workspace's three.
    expect(view.districts[0]!.unlinked_casts).toBe(2);
  });
});

describe("the district map", () => {
  it("merges clients per member and links each figure", async () => {
    const [b1, b2, b3] = core.bills.map((b) => b.id);
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    expect(view.districts).toHaveLength(1);
    expect(view.districts[0]!.bill_ids).toHaveLength(3);
    expect(defaultMap(view.districts)?.abbr).toBe("wa");
    const members = await inWorkspace(owner.id, slug, (tx) => districtMembers(tx, null, "lower", "wa"));
    expect(members.map((m) => [m.code, m.party])).toEqual([
      ["1", "Democratic"],
      ["2", "Republican"],
    ]);
    expect(members[0]!.figures.sponsored.sort()).toEqual([b1, b2].sort());
    expect(members[1]!.figures.against_us.sort()).toEqual([b2, b3].sort());
    expect(districtFigure(members, d2, "gatekeeper")).toHaveLength(2);
    const own = await inWorkspace(owner.id, slug, (tx) => districtMembers(tx, c1, "lower", "wa"));
    const ids = districtBills(own, {
      panel: "district",
      layer: "lower",
      state: "wa",
      district: d1,
      measure: "sponsored",
      client: c1,
    });
    expect(ids).toEqual([b1]);
  });

  it("cuts the figures to a guest's bills and shows another workspace nothing", async () => {
    const [b1, b2] = core.bills.map((b) => b.id);
    const members = await inWorkspace(guest.id, slug, (tx) => districtMembers(tx, c2, "lower", "wa"));
    expect(members.flatMap((m) => Object.values(m.figures).flat()).every((id) => id === b1 || id === b2)).toBe(true);
    expect(members.find((m) => m.code === "2")?.figures.against_us).toEqual([b2]);
    const other = await inWorkspace(outsider.id, `k238x-${t}`, (tx) => districtMembers(tx, null, "lower", "wa"));
    expect(other).toEqual([]);
  });

  it("draws no map for a legislature with fewer than 5 tracked bills (decision 0697)", async () => {
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    const members = await inWorkspace(owner.id, slug, (tx) => districtMembers(tx, null, "lower", "wa"));
    const map = {
      ...view.districts[0]!,
      bill_ids: Array.from({ length: 4 }, (_, i) => `b${i}`),
    };
    const html = renderToStaticMarkup(
      <DistrictsPanel
        view={view}
        ctx={{ slug, client: null, j: null }}
        map={map}
        members={members}
        tilesUrl={null}
        page={1}
        pageHref={() => "#"}
        hidden={{}}
      />,
    );
    expect(html).toContain("data-map-too-few");
    expect(html).not.toContain("data-ws-district-map");
    expect(html).toContain('data-district="1"');
    expect(html).toContain('class="dem"');
    expect(html).toContain("3 recorded votes have no linked member");
    expect(html).not.toMatch(/NaN|undefined/);
  });

  it("draws the map at 5 tracked bills in a legislature (decision 0697)", async () => {
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    const members = await inWorkspace(owner.id, slug, (tx) => districtMembers(tx, null, "lower", "wa"));
    const map = { ...view.districts[0]!, bill_ids: Array.from({ length: 5 }, (_, i) => `b${i}`) };
    const html = renderToStaticMarkup(
      <DistrictsPanel
        view={view}
        ctx={{ slug, client: null, j: null }}
        map={map}
        members={members}
        tilesUrl={null}
        page={1}
        pageHref={() => "#"}
        hidden={{}}
      />,
    );
    expect(html).not.toContain("data-map-too-few");
    expect(html).toContain("data-ws-district-map");
  });

  it("refuses a web write to the figures", async () => {
    await expect(
      inWorkspace(owner.id, slug, (tx) =>
        tx.client.query("delete from app.ws_district_figures where workspace_id = $1", [wsId]),
      ),
    ).rejects.toThrow(/permission denied/);
  });

  it("shades only with --s1 to --s4 and fits the map to the box", () => {
    const shades = districtShades(
      [
        {
          id: "a",
          name: "A",
          counts: { sponsored: 0, gatekeeper: 0, with_us: 0, against_us: 0 },
        },
        {
          id: "b",
          name: "B",
          counts: { sponsored: 5, gatekeeper: 0, with_us: 0, against_us: 0 },
        },
      ],
      "sponsored",
    );
    expect(shades.keys.get("a")).toBe("none");
    expect(shades.keys.get("b")).toBe("s4");
    expect(boundsOf([-124.8, 45.5, -116.9, 49])).toEqual([
      [-124.8, 45.5],
      [-116.9, 49],
    ]);
    expect(boundsOf(null)[0][0]).toBe(-125);
  });
});

describe("national workspaces and landing", () => {
  it("cuts any row to the kept bills and keeps a date-only cutoff", () => {
    const keep = new Set(["a"]);
    expect(visibleRow({ risk_bill_ids: ["a", "b"], threat_bill_ids: ["b"] }, keep)).toEqual({
      risk_bill_ids: ["a"],
      threat_bill_ids: [],
    });
    expect(visibleRow({ risk_bill_ids: ["b"], other_bill_ids: [] }, keep)).toBeNull();
    expect(visibleRow({ risk_bill_ids: [], other_bill_ids: [] }, keep)).toEqual({
      risk_bill_ids: [],
      other_bill_ids: [],
    });
    // With a legislature filter, a row with no bills to cut (a date-only cutoff) shows only in its own.
    const dateOnly = { abbr: "wa", risk_bill_ids: [], other_bill_ids: [] };
    expect(visibleRow(dateOnly, keep, "wa")).toEqual(dateOnly);
    expect(visibleRow(dateOnly, keep, "us")).toBeNull();
    // Counts by bill are cut to the kept bills too.
    expect(visibleRow({ bill_ids: ["a", "b"], unlinked_by_bill: { a: 2, b: 5 } }, keep)).toEqual({
      bill_ids: ["a"],
      unlinked_by_bill: { a: 2 },
    });
    expect(legislatureParam("wa")).toBe("wa");
    expect(legislatureParam("wa'; drop")).toBeNull();
  });

  it("opens Team and Firm workspaces on the dashboard", () => {
    expect(workspaceHome("acme", "team")).toBe("/w/acme/insights");
    expect(workspaceHome("acme", "firm")).toBe("/w/acme/insights");
    expect(workspaceHome("acme", "public")).toBe("/w/acme");
  });
});
