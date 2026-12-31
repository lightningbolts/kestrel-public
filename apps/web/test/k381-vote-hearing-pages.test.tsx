// K-381 (decision 0452): the vote and hearing pages on the redesign's Vote and Hearings boards.
// Each page is rendered with its loads mocked, and the test checks the board's structure (headings
// and their order, the bands, the section heads with their source lines), every control the
// mockup's "kept" note lists for the area (roll call: tally, threshold line, party table, Every
// seat with its three controls, Broke with their party, Full roll call with filter and search,
// Other votes; hearings: legislature switch, day sections, pager), and Neon's strings word for word.
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { WORKSPACE_ENABLED } from "@/lib/workspace-slots/server";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  permanentRedirect: () => {
    throw new Error("redirect");
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
const fixture = vi.hoisted(() => ({ vote: null as unknown, hearings: null as unknown, totals: { hearings: 0, legislatures: 0, since: null } as unknown }));
vi.mock("@/lib/data/pageLoads", async (orig) => ({
  ...(await orig<object>()),
  loadVotePage: async () => fixture.vote,
  loadVoteReplacement: async () => null,
}));
vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  // K-413: the hearings page also reads the legislature list and the legislature before its week.
  sharedRead: async (key: unknown[]) =>
    key[0] === "legislature-codes"
      ? ["us", "wa"]
      : key[0] === "hearing-totals"
        ? fixture.totals
      : key[0] === "jurisdiction"
        ? ((fixture.hearings as { state?: unknown } | null)?.state ?? null)
        : fixture.hearings,
}));

import VotePage from "@/app/(public)/votes/[id]/page";
import HearingsPage from "@/app/(public)/hearings/page";
import type { HearingRow } from "@/lib/data/public";
import type { RollRow, VoteHead } from "@/lib/data/votePage";
import { siteCss } from "./k377-css";

const VOTE = "01900000-0000-7000-8000-00000000d001";

function seat(n: number, party: string, position: string, broke = false, majority: string | null = null): RollRow {
  return {
    key: `k${n}`,
    personId: `01900000-0000-7000-8000-0000000c${String(n).padStart(4, "0")}`,
    name: `Member ${n}`,
    fullName: `Member ${n}`,
    title: "Rep.",
    party,
    district: String(n),
    state: null,
    position,
    brokeWithParty: broke,
    committeeKind: "policy",
    tenureYears: 2,
    termYears: 2,
    unity: null,
    onCommittee: null,
    chair: false,
    partyMajority: majority,
    breaksThisSession: 0,
  };
}

const seats: RollRow[] = [
  seat(1, "Republican", "aye", false, "aye"),
  seat(2, "Republican", "aye", false, "aye"),
  seat(3, "Republican", "nay", true, "aye"),
  seat(4, "Democratic", "nay", false, "nay"),
  seat(5, "Democratic", "aye", true, "nay"),
  seat(6, "Democratic", "not_voting", false, "nay"),
];

const head = {
  id: VOTE,
  chamberId: "oh-lower",
  chamberName: "House",
  chamberSeats: 7,
  committeeName: null,
  votedOn: "2026-12-01",
  motion: "On the motion to concur in Senate amendments",
  motionKind: "passage",
  threshold: "majority_elected",
  recordKind: "roll_call",
  result: "pass",
  reportedCounts: { aye: 3, nay: 2 },
  countsMatch: true,
  adapter: "oh",
  asOf: new Date("2026-12-02T12:00:00Z"),
  billId: "b1",
  billIdentifier: "HB 1",
  committeeId: null,
  sessionId: "s1",
  memberTitle: "Representative",
  termYears: 2,
  needed: 4,
  casts: 6,
  aye: 3,
  nay: 2,
  notVoting: 1,
  timeZone: "America/New_York",
  abbr: "oh",
  sessionName: "136th General Assembly",
  billLabel: "HB 1",
  billTitle: "Regards embalmers, funeral directors, and crematories",
  billPath: "/bills/oh/136/hb-1",
} as unknown as VoteHead;

function voteData() {
  return {
    vote: head,
    head,
    seats,
    tiles: [],
    shapeMap: null,
    split: [],
    changed: { rollCalls: [], members: [] },
    others: [
      { id: "v2", votedOn: "2026-11-19", motion: "Passed as amended", chamberName: "Senate", aye: 23, nay: 9, recordKind: "roll_call" },
    ],
    committees: [{ id: "01900000-0000-7000-8000-00000000e001", name: "Health" }],
    memberships: [],
  };
}

async function votePage(): Promise<string> {
  const el = await (VotePage as unknown as (p: unknown) => Promise<React.ReactElement>)({
    params: Promise.resolve({ id: VOTE }),
    searchParams: Promise.resolve({}),
  });
  return renderToStaticMarkup(el);
}

/** Every heading's level and text, in document order. */
const headings = (html: string) =>
  [...html.matchAll(/<h([1-6])[^>]*>([\s\S]*?)<\/h\1>/g)].map((m) => `h${m[1]} ${m[2]!.replace(/<[^>]+>/g, "").trim()}`);

describe("the roll call page (Vote board)", () => {
  beforeEach(() => {
    fixture.vote = voteData();
  });

  it("keeps the board's sections in order, with headings in order", async () => {
    const html = await votePage();
    expect(headings(html)).toEqual([
      "h1 HB 1, Regards embalmers, funeral directors, and crematories",
      "h2 Result",
      "h3 Votes by party",
      ...(WORKSPACE_ENABLED ? ["h2 Ask AI"] : []),
      "h2 Every seat",
      "h2 Broke with their party",
      "h2 Full roll call",
      "h2 Other votes on this bill",
    ]);
  });

  it("stacks the vote's sections on alternating bands, starting with the result on paper", async () => {
    const html = await votePage();
    expect(html).toMatch(/<div class="vote-page bands"><section class="vote-result" aria-labelledby="result-h">/);
    expect(html).toMatch(/<section class="section" aria-labelledby="breaks-h">/);
    const css = siteCss();
    // The band reaches both window edges without a sideways scroll, and clips nothing (K-414, K-609).
    expect(css).toMatch(/\.bands > :nth-child\(even\) \{[^}]*border-image: linear-gradient\(var\(--raised\) 0 0\) fill 0 \/ 0 \/ 0 100vmax;/);
    expect(css).not.toMatch(/\.vote-band\b/);
  });

  it("keeps the tally, the threshold line, the bar with its needed mark, the party table, and the source line", async () => {
    const html = await votePage();
    const result = html.slice(html.indexOf('class="vote-result"'), html.indexOf('id="seats"'));
    expect(result).toContain('<div class="tally">3 to 2</div>');
    expect(result).toContain("<p>4 ayes were needed, a majority of the 7 members elected.");
    expect(result).toContain('role="img" aria-label="3 aye, 2 nay, 2 not voting, 4 needed"');
    expect(result).toContain('<span><i class="tick"></i>4 needed</span>');
    expect(result).toMatch(/<h3 id="parties-[^"]+" class="party-votes-h">Votes by party<\/h3><table class="t" aria-labelledby="parties-/);
    expect(result).toContain('<p class="source">');
  });

  it("keeps Every seat's three controls, each with its label", async () => {
    const html = await votePage();
    const seatsHtml = html.slice(html.indexOf('id="seats"'), html.indexOf('aria-labelledby="breaks-h"'));
    expect(seatsHtml).toMatch(/<span class="k-label" aria-hidden="true">Seat view<\/span><nav class="seg" aria-label="Seat view">/);
    expect(seatsHtml).toMatch(/<span class="k-label" aria-hidden="true">Color seats by<\/span><nav class="seg" aria-label="Color seats by">/);
    expect(seatsHtml).toContain('<span class="label-inline">Highlight committee</span>');
    for (const label of ["Chamber", "District map", "Grouped by party", "Party and vote", "Vote only", "Party", "Committee type", "Tenure"]) {
      expect(seatsHtml).toContain(`>${label}</a>`);
    }
    expect(seatsHtml).toContain('class="seat-svg"');
  });

  it("names the members who broke with their party, with a count in the section head", async () => {
    const html = await votePage();
    expect(html).toContain('<h2 id="breaks-h">Broke with their party</h2><p class="k-src">2 members</p>');
  });

  it("keeps the roll call's filter with counts and its name or district search", async () => {
    const html = await votePage();
    const roll = html.slice(html.indexOf('aria-labelledby="roll-call"'), html.indexOf('aria-labelledby="others-h"'));
    for (const label of ["All 6", "Aye 3", "Nay 2", "Not voting 1", "Broke with party 2"]) expect(roll).toContain(`>${label}</a>`);
    expect(roll).toContain('<label for="rc-q" class="sr-only">Name or district</label>');
    expect(roll).toMatch(/<input id="rc-q"[^>]*placeholder="Name or district"/);
    expect(roll).toMatch(/<button class="btn" type="submit">Search<\/button>/);
    expect(roll.match(/<tr class="broke">/g)).toHaveLength(2);
    // K-473: the fill color only, so a focused row's rounded shade (a background image) still shows.
    expect(siteCss()).toMatch(/\.vote-page tr\.broke td \{ background-color: var\(--broke-bg\); \}/);
  });

  it("links the other votes on the bill", async () => {
    const html = await votePage();
    expect(html).toContain('<a href="/votes/v2">Passed as amended</a>');
  });
});

function hearing(n: number, over: Partial<HearingRow> = {}): HearingRow {
  return {
    id: `h${n}`,
    sourceKey: `k${n}`,
    day: "2026-12-02",
    time: "9:00 AM EST",
    startsAt: new Date("2026-12-02T14:00:00Z"),
    timeZone: "America/New_York",
    committeeId: `c${n}`,
    committeeName: `Committee ${n}`,
    chamberName: "Senate",
    location: "Grant Hearing Room",
    status: "scheduled",
    agendaUrl: null,
    abbr: "oh",
    items: [
      { billId: "b1", identifier: "HB 582", path: "/bills/oh/136/hb-582", title: "Regards embalmers, funeral directors, and crematories", kind: "public_hearing", description: null, baseNumber: 582, session: "136" },
    ],
    adapter: "oh",
    asOf: new Date("2026-12-02T12:00:00Z"),
    ...over,
  };
}

const ohio = { id: "ocd-jurisdiction/country:us/state:oh/government", abbr: "oh", name: "Ohio", legislatureName: "Ohio General Assembly", timezone: "America/New_York" };

function hearingsData(hearings: HearingRow[], from: string | null = null) {
  return {
    state: ohio,
    hearings,
    links: [],
    states: [
      { ...ohio, kind: "state" },
      { id: "us", abbr: "us", name: "United States", legislatureName: "Congress", timezone: "America/New_York", kind: "federal" },
    ],
    today: "2026-12-02",
    from,
    read: null,
  };
}

async function hearingsPage(sp: Record<string, string> = { state: "oh" }): Promise<string> {
  const el = await (HearingsPage as unknown as (p: unknown) => Promise<React.ReactElement>)({ searchParams: Promise.resolve(sp) });
  return renderToStaticMarkup(el);
}

describe("the hearings page (Hearings board)", () => {
  // K-619 (decision 0644): one title, as on People and Bills, over the count of every hearing held;
  // the week is in the line over the list. This replaces the board's weekly lede (K-381).
  it("leads with the count of every hearing Kestrel holds", async () => {
    fixture.hearings = hearingsData(Array.from({ length: 17 }, (_, i) => hearing(i + 1)));
    fixture.totals = { hearings: 1234, legislatures: 1, since: "2024-04-10" };
    const html = await hearingsPage();
    expect(html).toContain('<p class="k-lede">1,234 hearings in Ohio since April 2024.</p>');
    expect(html).toContain("<h1>Hearings in Ohio</h1>");
    expect(html).toContain("All times are in Eastern time.");
    expect(html).toContain("17 hearings in the next 7 days.");
  });

  it("leaves the count out when Kestrel holds no hearings", async () => {
    fixture.hearings = hearingsData([]);
    fixture.totals = { hearings: 0, legislatures: 0, since: null };
    expect(await hearingsPage()).not.toContain("k-lede");
  });

  it("shows a meeting the source lists twice once", async () => {
    const agendaUrl = "https://www.scstatehouse.gov/agendas/126h16698.pdf";
    fixture.hearings = hearingsData([hearing(1, { agendaUrl }), hearing(1, { id: "copy", sourceKey: "copy", agendaUrl })]);
    expect((await hearingsPage()).match(/class="col-time"/g)).toHaveLength(2);
  });

  it("keeps the legislature switch, the day sections, and the pager beside the source line", async () => {
    fixture.hearings = hearingsData([hearing(1), hearing(2, { day: "2026-12-03", startsAt: new Date("2026-12-03T14:00:00Z") })]);
    const html = await hearingsPage();
    expect(html).toContain('data-legislature-switch=""');
    expect(html).toContain('<span class="label-inline">Legislature</span>');
    expect(headings(html)).toEqual(["h1 Hearings in Ohio", "h2 Wednesday, Dec 2, 2026", "h2 Thursday, Dec 3, 2026"]);
    // One table; each day is a divider row in it (K-619).
    expect(html.match(/<table role="table" class="t log hearings">/g)).toHaveLength(1);
    expect(html.match(/<tr role="row" class="hearing-day-row">/g)).toHaveLength(2);
    // The line under each committee: its chamber, then its room.
    expect(html).toContain('<div class="note">Senate · Grant Hearing Room</div>');
    expect(html).toMatch(/<div class="hearings-foot"><p class="source">[\s\S]*?<\/p><nav class="pager" aria-label="Pages">/);
    expect(html).toContain(">Next week<");
  });

  it("keeps the earlier-week link on a later week, with no box around the list", async () => {
    fixture.hearings = hearingsData([hearing(1, { day: "2026-12-16" })], "2026-12-16");
    const html = await hearingsPage({ state: "oh", from: "2026-12-16" });
    expect(html).toContain(">Earlier week<");
    expect(html).toContain(">This week<");
    expect(html).not.toContain('class="box scroll-x"');
  });
});
