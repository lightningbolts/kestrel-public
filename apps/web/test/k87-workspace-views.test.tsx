// K-87 (F-33, N-15; decision 0127): every workspace folder offers the four views of design spec
// section 7 (Activity, Table, Board, Timeline) under one toolbar with Share, Export, and the
// chamber and sort menus. The Timeline reads phases from classified actions, hearings in the
// legislature's own zone, recorded votes, and session cutoffs; with fewer than 20 bills it is a
// table. Core rows are written as the superuser, standing in for the normalizer.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }) }));

import type { Workspace } from "@/lib/db";
import { activity } from "@/lib/data/activity";
import { billRows, type BillRow } from "@/lib/data/bills";
import { addBills, createList } from "@/lib/data/lists";
import { timeline, type TimelineData } from "@/lib/data/timeline";
import { chamberOptions, folderParams, folderQuery, shapeRows } from "@/lib/folderView";
import { CHART_MIN_BILLS, FolderTimeline, TIMELINE_EMPTY } from "@/components/FolderTimeline";
import { FolderShare, FolderToolbar, initials } from "@/components/FolderToolbar";
import { ActivityFeed } from "@/components/ActivityFeed";
import { addMember, admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `views-${t}`;
let core: Core;
let owner: { id: string };
let listId: string;
let otherList: string;
let senateBill: string;
let sessionId: string;
let liveVote: string;
const events: string[] = [];

async function event(billId: string, key: string, at: string, type = "action.added"): Promise<string> {
  const c = await admin();
  try {
    const run = await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
       values ('k87-views-test', $1, 'live', 'succeeded', 'test') returning id`,
      [core.jurisdictionId],
    );
    const k = await c.query<{ id: string }>(
      "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, $3, $2) returning id",
      [billId, key, type],
    );
    await c.query(
      `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
       values ($1, $2, $5, current_date, $3::timestamptz, '{}', $4)`,
      [k.rows[0]!.id, billId, at, run.rows[0]!.id, type],
    );
    return k.rows[0]!.id;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive");
  const ws = await makeWorkspace(owner.id, slug, "Views firm");
  const viewer = await makeUser(t, "Vera");
  await addMember(viewer.id, ws, "viewer");
  const c = await admin();
  try {
    sessionId = (await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId]))
      .rows[0]!.id;
    const hb1 = core.bills[0]!.id;
    // Classify HB 1's actions as the normalizer does (Open Data classifications).
    await c.query(
      `update core.bill_actions set classification = case ordinal
         when 1 then '{referral-committee}'::text[] when 2 then '{committee-passage-favorable}'::text[]
         when 3 then '{passage}'::text[] when 4 then '{referral-committee}'::text[] end
        where bill_id = $1`,
      [hb1],
    );
    // A senate bill for the chamber menu.
    senateBill = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'SB', 5001, 'SB 5001', 'Concerning ferries', 'in_committee', '2027-01-20', '\\x00', now())
         returning id`,
        [core.jurisdictionId, sessionId, core.upper],
      )
    ).rows[0]!.id;
    // A hearing at 11:30 PM Pacific on January 30 (07:30 UTC on the 31st) and a cancelled one.
    const h = await c.query<{ id: string }>(
      `insert into core.hearings (jurisdiction_id, session_id, chamber_id, starts_at, status, source_key, content_hash)
       values ($1, $2, $3, '2027-01-31T07:30:00Z', 'scheduled', $4, '\\x00'),
              ($1, $2, $3, '2027-01-25T18:00:00Z', 'cancelled', $5, '\\x00') returning id`,
      [core.jurisdictionId, sessionId, core.lower, `views-${t}-h1`, `views-${t}-h2`],
    );
    for (const row of h.rows) {
      await c.query(
        "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing')",
        [row.id, hb1],
      );
    }
    // The first hearing lists HB 1 twice, and a second hearing falls on the same Pacific day.
    await c.query(
      "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 2, $2, 'executive_action')",
      [h.rows[0]!.id, hb1],
    );
    const h3 = await c.query<{ id: string }>(
      `insert into core.hearings (jurisdiction_id, session_id, chamber_id, starts_at, status, source_key, content_hash)
       values ($1, $2, $3, '2027-01-30T17:00:00Z', 'scheduled', $4, '\\x00') returning id`,
      [core.jurisdictionId, sessionId, core.lower, `views-${t}-h3`],
    );
    await c.query(
      "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing')",
      [h3.rows[0]!.id, hb1],
    );
    // HB 1's vote, and a retired copy of it that the next fetch replaced (decision 0095).
    liveVote = (await c.query<{ id: string }>("select id from core.votes where bill_id = $1 limit 1", [hb1])).rows[0]!.id;
    await c.query(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                               record_kind, result, source_key, removed_at, replaced_by)
       select session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
              record_kind, result, $2, now(), id
         from core.votes where id = $1`,
      [liveVote, `views-${t}-old-vote`],
    );
    await c.query(
      `insert into core.session_cutoffs (session_id, kind, chamber_id, cutoff_on, label, source_url)
       values ($1, 'floor_origin', null, '2027-03-07', 'Last day to pass bills out of the house of origin', 'https://example.test/cutoffs')`,
      [sessionId],
    );
  } finally {
    await c.end();
  }
  listId = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Housing", null));
  otherList = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Ferries", null));
  await inWorkspace(owner.id, slug, (tx) => addBills(tx, listId, core.jurisdictionId, "HB 1, HB 2"));
  await inWorkspace(owner.id, slug, (tx) => addBills(tx, otherList, core.jurisdictionId, "SB 5001"));
  events.push(await event(core.bills[0]!.id, `views-${t}-a`, "2027-02-20T20:00:00Z"));
  events.push(await event(senateBill, `views-${t}-b`, "2027-02-21T20:00:00Z"));
  events.push(await event(core.bills[0]!.id, `views-${t}-old-vote`, "2027-02-22T20:00:00Z", "vote.recorded"));
  events.push(await event(core.bills[0]!.id, `views-${t}-gone-vote`, "2027-02-23T20:00:00Z", "vote.recorded"));
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.bill_events where event_id = any($1::bigint[])", [events]);
    await c.query("delete from core.votes where source_key = $1", [`views-${t}-old-vote`]);
    await c.query(
      "delete from core.hearings where source_key like $1",
      [`views-${t}-%`],
    );
    await c.query("delete from core.session_cutoffs where session_id = $1", [sessionId]);
    await c.query("delete from ingest.runs where adapter = 'k87-views-test' and jurisdiction_id = $1", [core.jurisdictionId]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

describe("folder query values", () => {
  it("falls back to the folder's default view and the latest-action order", () => {
    expect(folderQuery({}, "activity")).toEqual({ view: "activity", chamber: null, sort: "latest" });
    expect(folderQuery({ view: "gantt", sort: "x", chamber: "<b>" }, "table")).toEqual({
      view: "table",
      chamber: null,
      sort: "latest",
    });
    const q = folderQuery({ view: "timeline", sort: "number", chamber: "upper" }, "table");
    expect(q).toEqual({ view: "timeline", chamber: "upper", sort: "number" });
    expect(folderParams(q, "table")).toEqual({ view: "timeline", chamber: "upper", sort: "number" });
    expect(folderParams(folderQuery({ view: "table" }, "table"), "table")).toEqual({
      view: undefined,
      chamber: undefined,
      sort: undefined,
    });
  });

  it("offers one chamber entry per chamber kind and filters and sorts the rows", async () => {
    const rows = await inWorkspace(owner.id, slug, (tx) => billRows(tx));
    expect(chamberOptions(rows)).toEqual([
      { value: "", label: "All chambers" },
      { value: "lower", label: "House of Representatives" },
      { value: "upper", label: "Senate" },
    ]);
    const upper = shapeRows(rows, { view: "table", chamber: "upper", sort: "latest" });
    expect(upper.map((r) => r.identifier)).toEqual(["SB 5001"]);
    const byNumber = shapeRows(rows, { view: "table", chamber: null, sort: "number" });
    expect(byNumber.map((r) => r.identifier)).toEqual(["HB 1", "HB 2", "SB 5001"]);
    const byStage = shapeRows(rows, { view: "table", chamber: null, sort: "stage" });
    expect(byStage.at(-1)!.identifier).toBe("SB 5001");
  });

  it("ranks vetoed and dead bills by the stage they reached, then by number", () => {
    const rows = [
      row(1, { stage: "introduced" }),
      row(2, { stage: "vetoed" }),
      row(3, { stage: "dead", lastLive: "passed_origin" }),
      row(4, { stage: "passed_both" }),
      row(5, { stage: "dead", lastLive: "introduced" }),
    ];
    const byStage = shapeRows(rows, { view: "table", chamber: null, sort: "stage" });
    expect(byStage.map((r) => r.identifier)).toEqual(["HB 2", "HB 4", "HB 3", "HB 1", "HB 5"]);
  });
});

describe("activity filters", () => {
  it("limits the feed to one list and to one chamber", async () => {
    const all = await inWorkspace(owner.id, slug, (tx) => activity(tx, 50));
    expect([...new Set(all.map((e) => e.identifier))].sort()).toEqual(["HB 1", "SB 5001"]);
    const list = await inWorkspace(owner.id, slug, (tx) => activity(tx, 50, null, { watchlistId: listId }));
    expect([...new Set(list.map((e) => e.identifier))]).toEqual(["HB 1"]);
    const upper = await inWorkspace(owner.id, slug, (tx) => activity(tx, 50, null, { chamberKind: "upper" }));
    expect(upper.map((e) => e.identifier)).toEqual(["SB 5001"]);
    const none = await inWorkspace(owner.id, slug, (tx) =>
      activity(tx, 50, null, { watchlistId: otherList, chamberKind: "lower" }),
    );
    expect(none).toEqual([]);
  });
});

describe("vote events in the feed", () => {
  it("link to the live vote through a replaced copy, and stay plain when the vote is gone", async () => {
    const all = await inWorkspace(owner.id, slug, (tx) => activity(tx, 50));
    const votes = all.filter((e) => e.type === "vote.recorded");
    expect(votes.map((e) => [e.dedupeKey, e.voteId])).toEqual([
      [`views-${t}-gone-vote`, null],
      [`views-${t}-old-vote`, liveVote],
    ]);
    expect(all.find((e) => e.type === "action.added")!.voteId).toBeNull();
    const html = renderToStaticMarkup(<ActivityFeed events={all} slug={slug} paged={false} news={new Map()} />);
    expect(html).toContain(`href="/w/${slug}/votes/${liveVote}">Roll call vote</a>`);
    expect(html.match(/Roll call vote/g)).toHaveLength(2);
  });
});

describe("timeline data", () => {
  it("reads phases from classified actions, hearings in Pacific time, votes, and cutoffs", async () => {
    const data = await inWorkspace(owner.id, slug, (tx) => timeline(tx, [core.bills[0]!.id, core.bills[1]!.id]));
    const hb1 = data.bills.get(core.bills[0]!.id)!;
    expect(hb1.committee).toEqual({ from: "2027-01-12", to: "2027-02-03" });
    expect(hb1.floor).toEqual({ from: "2027-02-03", to: "2027-02-20" });
    expect(hb1.second).toEqual({ from: "2027-02-22", to: null });
    // 11:30 PM Pacific stays on January 30; the cancelled hearing is left out. A hearing that lists
    // the bill twice is one mark, and a second hearing that day is its own mark.
    expect(hb1.hearings.map((m) => m.on)).toEqual(["2027-01-30", "2027-01-30"]);
    expect(new Set(hb1.hearings.map((m) => m.id)).size).toBe(2);
    expect(hb1.votes).toEqual([{ id: liveVote, on: "2027-02-20" }]);
    const hb2 = data.bills.get(core.bills[1]!.id)!;
    expect([hb2.committee, hb2.floor, hb2.second, hb2.hearings, hb2.votes]).toEqual([null, null, null, [], []]);
    expect(data.cutoffs).toEqual([
      {
        on: "2027-03-07",
        label: "Last day to pass bills out of the house of origin",
        chamberName: null,
        legislature: core.abbr,
        legislatureName: `Test ${t}`,
      },
    ]);
    expect(data.today).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it("gives no rows for no bills", async () => {
    const data = await inWorkspace(owner.id, slug, (tx) => timeline(tx, []));
    expect(data.bills.size).toBe(0);
    expect(data.cutoffs).toEqual([]);
  });
});

const row = (n: number, over: Partial<BillRow> = {}): BillRow => ({
  itemId: `item-${n}`,
  watchlistId: "w",
  billId: `bill-${n}`,
  identifier: `HB ${n}`,
  title: `Concerning test ${n}`,
  jurisdictionId: "j",
  abbr: "wa",
  chamberKind: "lower",
  chamberName: "House of Representatives",
  timeZone: "America/Los_Angeles",
  stage: "in_committee",
  lastLive: null,
  lastActionOn: "2027-02-01",
  lastAction: null,
  sponsor: null,
  sponsorParty: null,
  sponsorDistrict: null,
  position: "monitor",
  reviewDue: false,
  positionSetAt: null,
  removalPositions: 0,
  priority: 0,
  clientName: null,
  assigneeName: null,
  addedAt: new Date(),
  ...over,
});

function data(rows: BillRow[]): TimelineData {
  return {
    bills: new Map(
      rows.map((r, i) => [
        r.billId,
        {
          billId: r.billId,
          committee: { from: "2027-01-12", to: i % 2 ? "2027-02-03" : null },
          floor: i % 2 ? { from: "2027-02-03", to: null } : null,
          second: null,
          hearings: [{ id: `h${i}`, on: "2027-01-30" }],
          votes: i % 2 ? [{ id: `v${i}`, on: "2027-02-03" }] : [],
        },
      ]),
    ),
    cutoffs: [
      { on: "2027-03-07", label: "House of origin cutoff", chamberName: null, legislature: "wa", legislatureName: "Washington" },
    ],
    today: "2027-02-25",
  };
}

describe("timeline view", () => {
  it("shows a table with fewer than 20 bills", () => {
    const rows = [row(1), row(2)];
    const html = renderToStaticMarkup(<FolderTimeline rows={rows} data={data(rows)} slug="s" />);
    expect(html).not.toContain("gantt-scroll");
    expect(html).toContain("<th>Second chamber</th>");
    expect(html).toContain("Shown as a table because there are fewer than 20 bills.");
    expect(html).toContain("Not yet");
    expect(html).toContain("present");
    expect(html).toContain("Session cutoffs");
    expect(html).toContain("House of origin cutoff");
  });

  it("draws the Gantt with hearings, votes, Today, and cutoffs at 20 bills", () => {
    const rows = Array.from({ length: CHART_MIN_BILLS }, (_, i) => row(i + 1));
    const html = renderToStaticMarkup(<FolderTimeline rows={rows} data={data(rows)} slug="s" />);
    expect(html).toContain(`aria-label="Session timeline for ${CHART_MIN_BILLS} bills"`);
    // Committee and floor bars in the --s2 and --s3 steps of the scale (globals.css .gs2, .gs3).
    expect(html).toContain('class="gantt-bar gs2"');
    expect(html).toContain('class="gantt-bar gs3"');
    expect(html).toContain("hearing: Jan 30, 2027");
    expect(html).toContain("recorded vote:");
    // The dashed cutoff line (globals.css .gantt-cut) and the Today line.
    expect(html).toContain('class="gantt-cut"');
    expect(html).toContain('class="gantt-today"');
    expect(html).toContain("Today:");
    // The chart has no red or blue: those mean party only.
    expect(html).not.toMatch(/var\(--(dem|rep)/);
  });

  it("keeps the table until 20 bills are plotted, so no bill drops out", () => {
    const rows = Array.from({ length: CHART_MIN_BILLS }, (_, i) => row(i + 1));
    const d = data(rows);
    d.bills.delete(rows[0]!.billId);
    const html = renderToStaticMarkup(<FolderTimeline rows={rows} data={d} slug="s" />);
    expect(html).not.toContain("gantt-scroll");
    expect(html).toContain(">HB 1<");
  });

  it("keeps the chart's text at its real size and same-day marks apart", () => {
    const rows = Array.from({ length: CHART_MIN_BILLS }, (_, i) => row(i + 1));
    const d = data(rows);
    d.bills.get(rows[1]!.billId)!.votes = [
      { id: "va", on: "2027-02-03" },
      { id: "vb", on: "2027-02-03" },
    ];
    const html = renderToStaticMarkup(<FolderTimeline rows={rows} data={d} slug="s" />);
    // K-98: the chart is HTML in a scroll box with a minimum width (globals.css .gantt), not an
    // SVG scaled to the box, so its labels never shrink.
    expect(html).toContain('class="gantt-scroll"');
    expect(html).not.toContain("viewBox");
    const ticks = [...html.matchAll(/class="gantt-vote" style="left:([^"]+)" title="HB 2, recorded vote/g)].map((m) => m[1]);
    expect(ticks).toHaveLength(2);
    expect(new Set(ticks).size).toBe(2);
  });

  it("says so when no bill has a recorded action", () => {
    const rows = [row(1)];
    const empty: TimelineData = { bills: new Map(), cutoffs: [], today: "2027-02-25" };
    const html = renderToStaticMarkup(<FolderTimeline rows={rows} data={empty} slug="s" />);
    expect(html).toContain(TIMELINE_EMPTY);
    expect(html).toContain("No cutoff dates on file for these sessions.");
  });
});

const ws = (over: Partial<Workspace> = {}): Workspace => ({
  id: "w",
  slug: "acme",
  name: "Acme",
  plan: "team",
  role: "editor",
  clientId: null,
  userId: "u",
  canEdit: true,
  canManage: false,
  ...over,
});
const sharers = [
  { name: "Olive Park", email: "olive@example.test" },
  { name: null, email: "sam@example.test" },
  { name: "Lee", email: "lee@example.test" },
  { name: "Dana Fox", email: "dana@example.test" },
];
const chambers = [
  { value: "", label: "All chambers" },
  { value: "lower", label: "House of Representatives" },
  { value: "upper", label: "Senate" },
];

describe("folder toolbar", () => {
  it("offers the four views, keeping the chamber and sort in each link", () => {
    const q = folderQuery({ view: "board", chamber: "upper", sort: "stage" }, "table");
    const html = renderToStaticMarkup(
      <FolderToolbar base="/w/acme/lists/x" query={q} defaultView="table" chambers={chambers} />,
    );
    for (const label of ["Activity", "Table", "Board", "Timeline"]) expect(html).toContain(`>${label}</a>`);
    expect(html).toContain('href="/w/acme/lists/x?view=timeline&amp;chamber=upper&amp;sort=stage"');
    expect(html).toContain('href="/w/acme/lists/x?chamber=upper&amp;sort=stage"');
    expect(html).toContain('name="chamber"');
    expect(html).toContain('name="sort"');
    expect(html).toContain("<noscript>");
  });

  // K-382: Share and Export moved from the toolbar to the page head (FolderShare).
  it("shows Share with up to three initials, and Export for editors", () => {
    const html = renderToStaticMarkup(<FolderShare ws={ws()} sharers={sharers} />);
    expect(html).toContain('href="/w/acme/settings"');
    expect(html).toContain('aria-label="Shared with Olive Park, sam@example.test, Lee"');
    expect(html).not.toContain("Dana Fox");
    expect(html).toContain('href="/w/acme/reports"');
    // Activity is newest first by definition, so it has no sort menu.
    const tools = renderToStaticMarkup(
      <FolderToolbar base="/w/acme" query={folderQuery({}, "activity")} defaultView="activity" chambers={chambers} />,
    );
    expect(tools).not.toContain('name="sort"');
    expect(initials(sharers[0]!)).toBe("OP");
    expect(initials(sharers[1]!)).toBe("SE");
  });

  it("hides Export from viewers and Share from client guests", () => {
    const viewer = renderToStaticMarkup(<FolderShare ws={ws({ role: "viewer", canEdit: false })} sharers={sharers} />);
    expect(viewer).toContain(">Share");
    expect(viewer).not.toContain("Export");
    const guest = renderToStaticMarkup(<FolderShare ws={ws({ role: "guest", canEdit: false, clientId: "c" })} sharers={[]} />);
    expect(guest).not.toContain("Share");
    expect(guest).not.toContain("Export");
  });
});
