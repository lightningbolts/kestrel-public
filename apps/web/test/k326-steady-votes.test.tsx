// K-326 (decision 0399): the vote pages keep still when a view or filter changes. The vote page's
// switches redraw from the rows on the page with no request and write the address; the server
// render of an address shows the same view; the roll call and the floor vote list keep their
// column widths; and the list's chamber query reads its own index.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Client, ClientBase, QueryConfig } from "pg";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

/** The address the page is at, as useSearchParams reads it. */
let address = new URLSearchParams();
const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: push, refresh: () => {} }),
  useSearchParams: () => address,
}));

/** Each segmented control's last props, by label, so a test can click an option. */
type SegProps = { label: string; current: string; options: { value: string; label: string; href: string }[]; onNavigate?: (href: string) => void };
const controls = new Map<string, SegProps>();
vi.mock("@/components/Segmented", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/components/Segmented")>();
  return {
    Segmented: (props: SegProps & { scroll?: boolean }) => {
      controls.set(props.label, props);
      return actual.Segmented(props);
    },
  };
});

import { FloorVoteTally } from "@/components/FloorVoteTally";
import { parseVoteQuery } from "@/components/VoteDetail";
import { VoteViews, withCommittee } from "@/components/VoteViews";
import { floorVotePage } from "@/lib/data/floorVotes";
import { NO_FLOOR_VOTE_FILTERS } from "@/lib/vote-filters";
import type { FloorVoteRow } from "@/lib/data/public";
import type { CommitteeOption, CommitteeSeat, RollRow, VoteHead } from "@/lib/data/votePage";
import { admin, tag } from "./fixtures";
import { siteCss } from "./k377-css";

const root = join(__dirname, "..");
const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
/** The declarations of `selector` at the top level of the stylesheet. */
function rule(selector: string): string {
  const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return [...css.matchAll(new RegExp(`(?:^|\\n)\\s*(?:[^{}\\n]*, )?${esc}(?:, [^{}\\n]*)? \\{([^}]*)\\}`, "g"))]
    .map((m) => m[1]!)
    .join(";");
}
const source = (path: string) => readFileSync(join(root, path), "utf8");

const VOTE = "01a204b0-6506-7df9-9a1e-6f4a3920bd30";
const BASE = `/votes/${VOTE}`;
const HOUSING = "0190a0b0-0000-7000-8000-000000000001";

const head = {
  id: VOTE,
  chamberId: "wa-lower",
  chamberName: "House",
  chamberSeats: 6,
  committeeName: null,
  votedOn: "2026-03-01",
  motion: "Final passage",
  motionKind: "passage",
  threshold: "majority_elected",
  recordKind: "roll_call",
  result: "pass",
  reportedCounts: {},
  countsMatch: true,
  adapter: null,
  asOf: null,
  billId: null,
  billIdentifier: "HB 2034",
  committeeId: null,
  sessionId: "s",
  memberTitle: "Representative",
  termYears: 2,
  needed: 4,
  casts: 6,
  aye: 4,
  nay: 2,
  notVoting: 0,
  timeZone: "America/Los_Angeles",
} as unknown as VoteHead;

function seat(n: number, name: string, party: string, position: string, broke = false): RollRow {
  return {
    key: `k${n}`,
    personId: `0190a0b0-0000-7000-8000-00000000010${n}`,
    name,
    fullName: name,
    title: "Rep.",
    party,
    district: String(n),
    position,
    brokeWithParty: broke,
    committeeKind: "policy",
    tenureYears: 2,
    termYears: 2,
    unity: null,
    onCommittee: null,
    chair: false,
    partyMajority: party === "Democratic" ? "aye" : "nay",
    breaksThisSession: 0,
    state: null,
  };
}
const seats: RollRow[] = [
  seat(1, "A. Alder", "Democratic", "aye"),
  seat(2, "B. Birch", "Democratic", "aye"),
  seat(3, "C. Cedar", "Democratic", "nay", true),
  seat(4, "D. Dogwood", "Republican", "aye", true),
  seat(5, "E. Elm", "Republican", "nay"),
  seat(6, "F. Fir", "Republican", "aye", true),
];
const committees: CommitteeOption[] = [{ id: HOUSING, name: "Housing" }];
const memberships: CommitteeSeat[] = [
  { committeeId: HOUSING, personId: seats[0]!.personId!, chair: true },
  { committeeId: HOUSING, personId: seats[4]!.personId!, chair: false },
];

/** The vote page's switches as the server renders them for the current address. */
function page(): string {
  controls.clear();
  return renderToStaticMarkup(
    <VoteViews
      head={head}
      seats={seats}
      tiles={[]}
      shapeMap={null}
      split={[]}
      committees={committees}
      memberships={memberships}
      initial={parseVoteQuery((k) => address.get(k), committees)}
      tilesBase={null}
      between={<p>Between sections</p>}
    />,
  );
}

/** The roll call's member names, in order. */
function rollNames(html: string): string[] {
  const table = html.slice(html.indexOf('class="t stack roll-call"'));
  return [...table.matchAll(/class="person-link" href="[^"]+">Rep\. ([^<]+)</g)].map((m) => m[1]!);
}

/** A plain click on the option of `label` whose value is `value`, then the address Next.js keeps in step. */
function click(label: string, value: string): string {
  const c = controls.get(label);
  if (!c?.onNavigate) throw new Error(`${label} has no in-place switch`);
  const option = c.options.find((o) => o.value === value)!;
  c.onNavigate(option.href);
  const written = replaceState.mock.calls.at(-1)?.[2] as string;
  address = new URL(written, "https://kestrel.test").searchParams;
  return written;
}

const replaceState = vi.fn();
let fetchSpy: ReturnType<typeof vi.fn>;

beforeEach(() => {
  address = new URLSearchParams();
  replaceState.mockClear();
  push.mockClear();
  fetchSpy = vi.fn(() => Promise.reject(new Error("no request expected")));
  vi.stubGlobal("fetch", fetchSpy);
  vi.stubGlobal("window", { history: { state: { tree: 1 }, replaceState }, innerHeight: 900, addEventListener: () => {}, removeEventListener: () => {} });
});
afterEach(() => vi.unstubAllGlobals());

describe("the vote page switches in place", () => {
  it("filters the roll call with no request, writes the address, and keeps every count", () => {
    const before = page();
    expect(rollNames(before)).toHaveLength(6);
    const labels = controls.get("Filter the roll call")!.options.map((o) => o.label);
    expect(labels).toEqual(["All 6", "Aye 4", "Nay 2", "Not voting 0", "Broke with party 3"]);

    expect(click("Filter the roll call", "aye")).toBe(`${BASE}?filter=aye`);
    // No state is passed, so Next.js copies its own in and updates useSearchParams (its patched
    // replaceState skips that for a state that already carries its marker); nothing is fetched.
    expect(replaceState.mock.calls[0]![0]).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    const after = page();
    expect(rollNames(after)).toEqual(["A. Alder", "B. Birch", "D. Dogwood", "F. Fir"]);
    expect(controls.get("Filter the roll call")!.current).toBe("aye");
    expect(controls.get("Filter the roll call")!.options.map((o) => o.label)).toEqual(labels);

    click("Filter the roll call", "broke");
    expect(rollNames(page())).toEqual(["C. Cedar", "D. Dogwood", "F. Fir"]);
    click("Filter the roll call", "all");
    expect(rollNames(page())).toHaveLength(6);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("switches the seat view and the seat color with no request, keeping the filter", () => {
    address = new URLSearchParams("filter=nay");
    page();
    expect(click("Seat view", "party")).toBe(`${BASE}?view=party&filter=nay`);
    const party = page();
    expect(party).toContain('class="party-groups"');
    expect(party).not.toContain('class="seat-svg"');
    expect(rollNames(party)).toEqual(["C. Cedar", "E. Elm"]);

    expect(click("Seat view", "chamber")).toBe(`${BASE}?filter=nay`);
    expect(page()).toContain('class="seat-svg"');
    expect(click("Color seats by", "party")).toBe(`${BASE}?color=party&filter=nay`);
    expect(controls.get("Color seats by") && page()).toContain('class="seat-svg"');
    expect(controls.get("Color seats by")!.current).toBe("party");
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
  });

  it("drops the anchor from the written address but keeps it on the link", () => {
    page();
    expect(controls.get("Filter the roll call")!.options[1]!.href).toBe(`${BASE}?filter=aye#roll-call`);
    expect(click("Filter the roll call", "aye")).not.toContain("#");
  });

  it("keeps the color and committee controls' row in every view, hidden where it does not apply", () => {
    address = new URLSearchParams("view=party");
    const party = page();
    expect(party).toMatch(/<div class="seat-controls" data-off="" inert="">/);
    expect(party).toMatch(/<p class="note seat-note"><\/p>/);
    expect(party).toContain('<div class="seat-stage">');
    address = new URLSearchParams("view=map");
    expect(page()).toMatch(/<form class="inline-form menu-form" data-off="" inert="" action="[^"]+#seats" method="get">/);
    expect(rule(".seat-controls[data-off]")).toMatch(/visibility:\s*hidden/);
    expect(rule(".seat-stage")).toMatch(/min-height:\s*calc\(clamp\(360px, 62vh, 640px\)/);
  });

  it("highlights a committee from the memberships on the page", () => {
    const on = withCommittee(seats, memberships, HOUSING, null);
    expect(on.filter((s) => s.onCommittee).map((s) => s.name)).toEqual(["A. Alder", "E. Elm"]);
    expect(on.filter((s) => s.chair).map((s) => s.name)).toEqual(["A. Alder"]);
    const none = withCommittee(seats, memberships, null, null);
    expect(none.every((s) => s.onCommittee === null && !s.chair)).toBe(true);
    // With no committee picked, a committee vote rings its own chair.
    expect(withCommittee(seats, memberships, null, HOUSING).filter((s) => s.chair)).toHaveLength(1);

    address = new URLSearchParams(`committee=${HOUSING}`);
    expect(page()).toContain("2 of 6 members highlighted.");
    // A committee that is not the chamber's is ignored.
    expect(parseVoteQuery((k) => (k === "committee" ? "0190a0b0-0000-7000-8000-0000000000ff" : null), committees).committee).toBeNull();
  });
});

describe("the server render of an address", () => {
  it("shows ?filter=aye&view=party with scripts off", () => {
    vi.unstubAllGlobals();
    address = new URLSearchParams("filter=aye&view=party");
    const html = page();
    expect(html).toContain('class="party-groups"');
    expect(rollNames(html)).toEqual(["A. Alder", "B. Birch", "D. Dogwood", "F. Fir"]);
    expect(html).toMatch(/<a aria-current="page" data-keep-scroll="" data-toggle="" href="[^"]*\?view=party&amp;filter=aye#roll-call">Aye 4<\/a>/);
    expect(html).toMatch(/<a aria-current="page" data-keep-scroll="" data-toggle="" href="[^"]*\?view=party&amp;filter=aye">Grouped by party<\/a>/);
    // The search is still a GET form that carries the other settings.
    expect(html).toMatch(/<form class="inline-form menu-form" action="\/votes\/[^"]+#roll-call" method="get">/);
    expect(html).toContain('<input type="hidden" name="view" value="party"/>');
    expect(html).toContain("Between sections");
  });

  it("is the page's own parse", () => {
    const pageSource = source("app/(public)/votes/[id]/page.tsx");
    expect(pageSource).toContain("parseVoteQuery((k) => one(sp[k]) ?? null, committees)");
    expect(pageSource).toContain("<VoteViews");
    // The page is one shared-cache entry per vote: the committee is no longer in its key.
    expect(pageSource).toContain("loadVotePage(id)");
  });
});

describe("fixed columns", () => {
  it("gives the roll call a fixed layout with set widths and a right-aligned District header", () => {
    const html = page();
    expect(html).toContain('<table class="t stack roll-call">');
    expect(html).toContain('<th class="num col-district">District</th>');
    expect(rule("table.t.roll-call")).toMatch(/table-layout:\s*fixed/);
    expect(rule(".t.roll-call .col-district")).toMatch(/width:\s*[\d.]+rem/);
    expect(rule(".t.roll-call .col-vote")).toMatch(/width:\s*[\d.]+rem/);
  });

  it("puts .num on the workspace roll call's District header", () => {
    // K-324 draws the workspace roll call with the public page's VoteViews, so it has the same header.
    expect(source("app/w/[ws]/votes/[id]/page.tsx")).toContain("<VoteViews");
    // The header names a district or, on the U.S. Senate, a state (K-330); k330-vote-pages renders both.
    expect(source("components/VoteDetail.tsx")).toContain('<th className="num col-district">{place}</th>');
  });

  it("gives the floor vote list set widths inside a list panel", () => {
    const list = source("app/(public)/votes/page.tsx");
    expect(list).toContain('className="t floor-votes"');
    for (const col of ["col-date", "col-chamber", "col-bill", "col-bar"]) {
      expect(list).toContain(`className="${col}"`);
      expect(rule(`.t.floor-votes .${col}`), col).toMatch(/width:\s*[\d.]+rem/);
    }
    expect(rule(".list-panel table.t")).toMatch(/table-layout:\s*fixed/);
  });
});

/** The floor vote filter panel for Washington with no filter on (K-858). */
const panelProps = {
  state: "wa",
  filters: NO_FLOOR_VOTE_FILTERS,
  typed: { from: "", to: "" },
  errors: [],
  legislatures: [],
  currentState: "wa",
  chambers: [
    { kind: "lower", name: "House" },
    { kind: "upper", name: "Senate" },
  ],
  sentence: "12 floor roll calls in Washington.",
  clearHref: null,
};

describe("the floor vote list", () => {
  it("keeps the old rows in the panel, dimmed, while the next chamber loads", async () => {
    vi.resetModules();
    vi.doMock("react", async (importOriginal) => ({
      ...(await importOriginal<typeof import("react")>()),
      useTransition: () => [true, (f: () => void) => f()],
    }));
    // Since K-858 the filter panel (FloorVoteFilters.tsx) holds the list, as on Bills and Hearings.
    const { FloorVoteFilterPanel: Pending } = await import("@/components/FloorVoteFilters");
    const html = renderToStaticMarkup(<Pending {...panelProps}><p>Old row</p></Pending>);
    vi.doUnmock("react");
    expect(html).toMatch(/<section class="list-panel" aria-labelledby="floor-vote-summary" aria-busy="true">/);
    expect(html).toContain("Old row");
  });

  it("moves to a chamber without a scroll, inside a transition", async () => {
    vi.resetModules();
    vi.doMock("react", async (importOriginal) => ({
      ...(await importOriginal<typeof import("react")>()),
      useTransition: () => [false, (f: () => void) => f()],
      useOptimistic: (v: unknown) => [v, () => {}],
    }));
    const { FloorVoteFilterPanel } = await import("@/components/FloorVoteFilters");
    vi.doUnmock("react");
    renderToStaticMarkup(<FloorVoteFilterPanel {...panelProps}>{null as ReactNode}</FloorVoteFilterPanel>);
    expect(controls.get("Chamber")!.options.map((o) => o.href)).toEqual([
      "/votes?state=wa",
      "/votes?state=wa&chamber=lower",
      "/votes?state=wa&chamber=upper",
    ]);
    controls.get("Chamber")!.onNavigate!("/votes?state=wa&chamber=upper");
    expect(push).toHaveBeenCalledWith("/votes?state=wa&chamber=upper", { scroll: false });
  });

  it("shows the chamber's reported tally where it differs from the counted casts", () => {
    const row = (over: Partial<FloorVoteRow>) =>
      ({ id: VOTE, chamberSeats: 98, aye: 60, nay: 38, casts: 98, reportedCounts: { yes: 60, no: 38 }, ...over }) as FloorVoteRow;
    expect(renderToStaticMarkup(<FloorVoteTally v={row({})} />)).not.toContain("reported");
    const differs = renderToStaticMarkup(<FloorVoteTally v={row({ reportedCounts: { yes: 61, no: 37 } })} />);
    expect(differs).toContain("60 to 38");
    expect(differs).toContain(", reported 61 to 37");
    // A roll call stored with only the chamber's totals shows them, not 0 to 0.
    const unnamed = renderToStaticMarkup(<FloorVoteTally v={row({ aye: 0, nay: 0, casts: 0 })} />);
    expect(unnamed).toContain("60 to 38");
    expect(unnamed).not.toContain("reported");
  });
});

/** A node of an EXPLAIN (FORMAT JSON) plan. */
type PlanNode = { "Node Type": string; "Index Name"?: string; "Relation Name"?: string; Plans?: PlanNode[] };
const nodes = (n: PlanNode): PlanNode[] => [n, ...(n.Plans ?? []).flatMap(nodes)];

describe("the floor vote list's chamber query", () => {
  const t = tag();
  const jid = `ocd-jurisdiction/test:k326-${t}/government`;
  const upper = `k326-${t}-upper`;
  let c: Client;

  beforeAll(async () => {
    vi.unstubAllGlobals();
    c = await admin();
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
      [jid, `K326 ${t}`, `kv${t}`],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title) values
       ($2 || '-lower', $1, 'lower', 'House', 'Representative'), ($2 || '-upper', $1, 'upper', 'Senate', 'Senator')`,
      [jid, `k326-${t}`],
    );
    const session = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '1901-1902', '1901-1902 session', 'biennium', true, '1901-01-11') returning id`,
        [jid],
      )
    ).rows[0]!.id;
    const committee = (
      await c.query<{ id: string }>(`insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, 'Rules') returning id`, [
        jid,
        upper,
      ])
    ).rows[0]!.id;
    // A city, not a legislature, so the national home lists never pick up these votes while another
    // test file compares a stored list with a live one.
    // 6,000 Senate roll calls, two in three of them in committee, beside 30,000 House roll calls:
    // reading every Senate roll call to drop the committee ones would show.
    await c.query(
      `insert into core.votes (session_id, chamber_id, committee_id, voted_on, voted_at, motion, motion_kind, threshold, record_kind, result, source_key)
       select $1, $2, case when n % 3 = 0 then null else $3::uuid end, date '1901-01-11' + (n % 600),
              date '1901-01-11' + (n % 600) + n * interval '1 second', 'Motion ' || n, 'passage',
              'majority_elected', 'roll_call', 'pass', 'k326-' || $4 || '-' || n
         from generate_series(1, 6000) n`,
      [session, upper, committee, t],
    );
    await c.query(
      `insert into core.votes (session_id, chamber_id, voted_on, voted_at, motion, motion_kind, threshold, record_kind, result, source_key)
       select $1, $2, date '1901-01-11' + (n % 600), date '1901-01-11' + (n % 600) + n * interval '1 second', 'Motion ' || n, 'passage', 'majority_elected', 'roll_call', 'pass',
              'k326-' || $3 || '-h' || n
         from generate_series(1, 30000) n`,
      [session, `k326-${t}-lower`, t],
    );
    // Vacuum too, so the visibility map is set as autovacuum keeps it on production (decision 0399).
    // Another session's open snapshot can stop one vacuum from marking the new rows' pages, so
    // vacuum again until nearly every page is marked (or give up after ten tries).
    for (let i = 0; i < 10; i++) {
      await c.query("vacuum (analyze) core.votes");
      const vm = (
        await c.query<{ ok: boolean }>(
          "select relallvisible >= 0.95 * greatest(relpages, 1) as ok from pg_class where oid = 'core.votes'::regclass",
        )
      ).rows[0];
      if (vm?.ok) break;
      await new Promise((r) => setTimeout(r, 500));
    }
    // 36,000 inserts and up to ten vacuums take longer than vitest's 10-second hook default on a busy
    // CI runner (K-813); the assertions below are unchanged.
  }, 60_000);

  afterAll(async () => {
    if (!c) return;
    try {
      await c.query("delete from core.votes where chamber_id like $1", [`k326-${t}-%`]);
      await c.query("delete from core.committees where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.sessions where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.chambers where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.jurisdictions where id = $1", [jid]);
    } finally {
      await c.end();
    }
  });

  it("counts and pages one chamber from the floor roll call index", async () => {
    const seen: { text: string; values: unknown[] }[] = [];
    const spy = new Proxy(c, {
      get(target, prop, receiver) {
        if (prop === "query") {
          return (text: string | QueryConfig, values?: unknown[]) => {
            seen.push({ text: typeof text === "string" ? text : text.text, values: values ?? [] });
            return target.query(text as string, values);
          };
        }
        return Reflect.get(target, prop, receiver);
      },
    }) as ClientBase;
    const list = await floorVotePage(spy, jid, { chamberId: upper, page: 3 });
    expect(list.total).toBe(2000);
    expect(list.rows).toHaveLength(50);
    // The chambers, the appointment records, the nomination votes with no record (decision 0768),
    // the count, then the page.
    expect(seen).toHaveLength(5);
    // Which index the planner takes. On production autovacuum keeps the table's visibility map
    // set, so the count is an index-only scan of the new index (decision 0399 has the seeded
    // plans). Here another test's open transaction can hold the vacuum horizon back, which leaves
    // the map unset; then the planner prices votes_chamber_date the same as the new index and may
    // take either. So the map is declared set, as on production, for this rolled-back transaction,
    // and the plan is read with the index paths alone, which this test is about.
    await c.query("begin");
    try {
      await c.query("update pg_class set relallvisible = relpages where oid = 'core.votes'::regclass");
      await c.query("set local enable_seqscan = off");
      await c.query("set local enable_bitmapscan = off");
      for (const q of seen.slice(3)) {
        const plan = (await c.query<{ "QUERY PLAN": [{ Plan: PlanNode }] }>(`explain (format json) ${q.text}`, q.values)).rows[0]!["QUERY PLAN"][0]
          .Plan;
        const shown = nodes(plan)
          .map((n) => `${n["Node Type"]} ${n["Index Name"] ?? n["Relation Name"] ?? ""}`)
          .join("; ");
        const scans = nodes(plan).filter((n) => n["Index Name"]?.startsWith("votes_"));
        expect(scans.map((n) => n["Index Name"]), shown).toContain("votes_floor_roll_calls");
        // The page's own rows are read by key; the chamber's roll calls only through the new index.
        expect(scans.filter((n) => n["Index Name"] !== "votes_pkey").map((n) => n["Index Name"]), shown).toEqual(
          scans.filter((n) => n["Index Name"] !== "votes_pkey").map(() => "votes_floor_roll_calls"),
        );
      }
    } finally {
      await c.query("rollback");
    }
  });
});
