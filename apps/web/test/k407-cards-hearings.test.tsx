// K-407 (decision 0465): the legislator cards on /reps line up across a row, and the hearings page
// lays every row on one grid with a fixed time column. The components are rendered and their
// structure checked, and the stylesheet is read for the rules the alignment depends on.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
const fixture = vi.hoisted(() => ({ hearings: null as unknown }));
// K-413: the hearings page also reads the legislature list and the legislature before its week.
vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: unknown[]) =>
    key[0] === "legislature-codes"
      ? ["us", "wa"]
      : key[0] === "hearing-totals"
        ? { hearings: 0, legislatures: 0, since: null }
      : key[0] === "jurisdiction"
        ? ((fixture.hearings as { state?: unknown } | null)?.state ?? null)
        : fixture.hearings,
}));

import { MemberCard } from "@/components/MemberCard";
import HearingsPage from "@/app/(public)/hearings/page";
import type { CommitteeRole, Member, MemberVote } from "@/lib/data/people";
import type { HearingRow } from "@/lib/data/public";
import { siteCss } from "./k377-css";

const css = siteCss();

function member(over: Partial<Member> = {}): Member {
  return {
    personId: "01900000-0000-7000-8000-00000000a001",
    name: "Nora Banks",
    party: "Democratic",
    chamberId: "c1",
    chamberName: "House of Representatives",
    jurisdictionId: "ocd-jurisdiction/country:us/state:wa/government",
    memberTitle: "Representative",
    kind: "lower",
    district: "15",
    seatLabel: null,
    title: null,
    imageUrl: null,
    contact: { email: "nora@example.gov", offices: [{ classification: "district", voice: "(360) 786-7000" }] },
    links: [{ url: "https://leg.example.gov/nora", note: null }],
    since: "2019-01-14",
    adapter: null,
    asOf: null,
    timeZone: "America/Los_Angeles",
    ...over,
  } as Member;
}

const committees: CommitteeRole[] = Array.from({ length: 6 }, (_, i) => ({
  committeeId: `cm${i}`,
  name: `Environment, Energy, and Technology Committee Number ${i}`,
  role: i === 0 ? "chair" : "member",
  chamberName: "House",
  adapter: null,
}));

const vote: MemberVote = {
  personId: "01900000-0000-7000-8000-00000000a001",
  voteId: "v1",
  votedOn: "2026-02-10",
  motion: "Final passage",
  position: "aye",
  billId: "b1",
  billIdentifier: "HB 1000",
  billPath: "/bills/wa/2025-2026/hb-1000",
  result: "pass",
  adapter: null,
};

/** The class names of an element's direct children, in order, from static markup. */
function childClasses(html: string, open: string): string[] {
  const start = html.indexOf(open);
  expect(start).toBeGreaterThanOrEqual(0);
  const out: string[] = [];
  let depth = 0;
  const tag = /<(\/?)(\w+)([^>]*?)(\/?)>/g;
  tag.lastIndex = start + open.length;
  for (let m = tag.exec(html); m; m = tag.exec(html)) {
    const [, close, , attrs, self] = m;
    if (close) {
      if (depth === 0) break;
      depth -= 1;
    } else {
      if (depth === 0) out.push(/class="([^"]*)"/.exec(attrs ?? "")?.[1] ?? "");
      if (!self) depth += 1;
    }
  }
  return out;
}

describe("the legislator card", () => {
  it("has four rows in one order, the actions last", () => {
    const html = renderToStaticMarkup(
      <MemberCard member={member()} committees={committees} votes={[vote]} follow={<a className="btn primary" href="/sign-in">Follow</a>} />,
    );
    expect(childClasses(html, '<article class="rep-card">')).toEqual(["rep-head", "rep-part", "rep-part", "rep-actions"]);
  });

  it("keeps the same rows when a card has no committees or votes", () => {
    const html = renderToStaticMarkup(<MemberCard member={member()} committees={[]} votes={[]} />);
    expect(childClasses(html, '<article class="rep-card">')).toEqual(["rep-head", "rep-part", "rep-part", "rep-actions"]);
  });

  it("makes every action a button, in the same order", () => {
    const html = renderToStaticMarkup(
      <MemberCard member={member()} committees={committees} votes={[vote]} follow={<a className="btn primary" href="/sign-in">Follow</a>} />,
    );
    const actions = html.slice(html.indexOf('<div class="rep-actions">'));
    const labels = [...actions.matchAll(/<a class="btn[^"]*"[^>]*>([^<]*(?:<!-- -->[^<]*)*)<\/a>/g)].map((m) => m[1]!.replace(/<!-- -->/g, ""));
    expect(labels).toEqual(["Follow", "Email", "Call the office, (360) 786-7000", "Official website"]);
    expect(childClasses(html, '<div class="rep-actions">')).toEqual(["btn primary", "btn", "btn", "btn"]);
  });

  it("shares the grid's rows across a row of cards and fills each button to the card's width", () => {
    expect(css).toContain(
      ".reps3 > article.rep-card { display: grid; grid-row: span 4; grid-template-rows: subgrid; row-gap: 16px; align-content: start; }",
    );
    expect(css).toContain(".rep-card .rep-actions { display: flex; flex-direction: column; gap: 8px; align-self: start; padding-top: 8px; }");
    expect(css).toMatch(/\.rep-actions > :is\(\.btn, \.pick\)[^{]*\{ width: 100%; \}/);
  });
});

const LONG_COMMITTEE = "Joint Committee on Agriculture, Natural Resources, Water, Parks, Recreation, and Rural Economic Development";

function hearing(n: number, over: Partial<HearingRow> = {}): HearingRow {
  return {
    id: `h${n}`,
    sourceKey: `k${n}`,
    day: "2026-12-02",
    time: "10:30 AM PST",
    startsAt: new Date("2026-12-02T18:30:00Z"),
    timeZone: "America/Los_Angeles",
    committeeId: `c${n}`,
    committeeName: LONG_COMMITTEE,
    chamberName: "Senate",
    location: "Senate Hearing Room 4, John A. Cherberg Building",
    status: "scheduled",
    agendaUrl: "https://leg.example.gov/agenda/1",
    abbr: "wa",
    items: Array.from({ length: 14 }, (_, i) => ({
      billId: `b${i}`,
      identifier: i === 13 ? null : `ESSB ${5000 + i}`,
      path: i === 13 ? null : `/bills/wa/2025-2026/sb-${5000 + i}`,
      title: i === 13 ? null : `Concerning the long title of a bill that wraps onto a second and a third line, number ${i}`,
      description: i === 13 ? "Work session on drought response" : null,
      kind: i === 13 ? "work_session" : "public_hearing",
      baseNumber: 5000 + i,
      session: "2025-2026",
    })),
    adapter: "wa",
    asOf: new Date("2026-12-02T12:00:00Z"),
    ...over,
  } as HearingRow;
}

const wa = { id: "ocd-jurisdiction/country:us/state:wa/government", abbr: "wa", name: "Washington", legislatureName: "Washington State Legislature", timezone: "America/Los_Angeles" };

function hearingsData(hearings: HearingRow[], signup = true) {
  return {
    state: wa,
    hearings,
    links: signup ? [{ kind: "testimony_signup", urlPattern: "https://app.leg.wa.gov/csi/?hearing={hearing}", label: "", checkedOn: "2026-12-01" }] : [],
    states: [{ ...wa, kind: "state" }],
    today: "2026-12-02",
    from: null,
    read: null,
  };
}

async function hearingsPage(): Promise<string> {
  const el = await (HearingsPage as unknown as (p: unknown) => Promise<React.ReactElement>)({ searchParams: Promise.resolve({ state: "wa" }) });
  return renderToStaticMarkup(el);
}

/** Each body row's cell classes, in order, across every day's table. */
function rowCells(html: string): string[][] {
  return [...html.matchAll(/<tbody role="rowgroup">([\s\S]*?)<\/tbody>/g)].flatMap((body) =>
    body[1]!.split('<tr role="row">').slice(1).map((row) => [...row.matchAll(/<td role="cell" class="([^"]*)"/g)].map((m) => m[1]!)),
  );
}

describe("the hearings page", () => {
  it("lays every row on one grid: time, committee, bills, testimony, with a long committee and agenda", async () => {
    fixture.hearings = hearingsData([hearing(1), hearing(2, { items: [], agendaUrl: null }), hearing(3, { day: "2026-12-03", startsAt: new Date("2026-12-03T18:30:00Z") })]);
    const html = await hearingsPage();
    expect(html).toContain('<div class="hearings-page">');
    // No sideways-scroll wrapper: long names wrap inside their column.
    expect(html).not.toContain("scroll-x");
    // One table for every day (K-619); the days are divider rows in it.
    expect(html.match(/<table role="table" class="t log hearings">/g)).toHaveLength(1);
    expect(html.match(/<tr role="row" class="hearing-day-row">/g)).toHaveLength(2);
    const cells = ["col-time", "col-committee log-main", "col-bills log-end", "col-testify log-end"];
    expect(rowCells(html)).toEqual([cells, cells, cells]);
    expect(html).toContain(`>${LONG_COMMITTEE}</a>`);
    expect(html).toContain('<div class="note">Senate · Senate Hearing Room 4, John A. Cherberg Building</div>');
  });

  it("puts the agenda's bill numbers in their own column and the agenda link beside the committee", async () => {
    fixture.hearings = hearingsData([hearing(1), hearing(2, { items: [], agendaUrl: null })]);
    const html = await hearingsPage();
    expect(html).toContain('<ul class="plain-list agenda numbered">');
    expect(html.match(/<li><span class="agenda-bill">/g)).toHaveLength(14);
    // The work session has no bill number: its cell is empty, so its words start on the titles' edge.
    expect(html).toContain('<li><span class="agenda-bill"></span><span class="agenda-what">Work session on drought response <span class="note">Work session</span></span></li>');
    // K-619: a small "Agenda" link beside the committee's name, not a line under the bills.
    expect(html).toContain('<a class="hearing-agenda" href="https://leg.example.gov/agenda/1" rel="noopener">Agenda</a>');
    // An empty agenda says so on a line of its own, with nothing run into it.
    expect(html).toContain('<td role="cell" class="col-bills log-end"><p class="note">No agenda published yet.</p></td>');
  });

  it("gives an agenda with no bill numbers one column", async () => {
    fixture.hearings = hearingsData([hearing(1, { items: [{ billId: null, identifier: null, path: null, title: null, description: "Briefing", kind: "other", baseNumber: null, session: null }] as unknown as HearingRow["items"] })]);
    const html = await hearingsPage();
    // "Other" is the default kind, so it adds no tag after the words (K-596).
    expect(html).toContain('<ul class="plain-list agenda"><li><span class="agenda-what">Briefing</span></li></ul>');
  });

  it("drops the testimony column where the legislature has no sign-up link", async () => {
    fixture.hearings = hearingsData([hearing(1)], false);
    const html = await hearingsPage();
    expect(html).toContain('<div class="hearings-page no-testify">');
    expect(rowCells(html)).toEqual([["col-time", "col-committee log-main", "col-bills log-end"]]);
    expect(html).not.toContain("col-testify");
  });

  it("sizes the columns once for every row, with a fixed time column", () => {
    expect(css).toContain(".hearings-page { --hearing-cols: 8rem minmax(0, 2fr) minmax(0, 3fr) 11rem; }");
    expect(css).toContain(".hearings-page.no-testify { --hearing-cols: 8rem minmax(0, 2fr) minmax(0, 3fr); }");
    expect(css).toMatch(/\.hearings-page \.t\.hearings tr \{\s*display: grid; grid-template-columns: var\(--hearing-cols\); column-gap: 24px; align-items: baseline;/);
    expect(css).toContain(".hearings-page, .hearings-page.no-testify { --hearing-cols: 5.5rem minmax(0, 1fr); }");
    expect(css).toContain(".t.hearings .agenda > li { display: grid; grid-column: 1 / -1; grid-template-columns: subgrid; align-items: baseline; }");
    // The old per-cell widths are gone, so no rule fights the grid.
    expect(css).not.toMatch(/\.t\.hearings :is\(th, td\):nth-child/);
  });
});
