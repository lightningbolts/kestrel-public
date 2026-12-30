// K-330 (decision 0402): the vote pages after the second website review. A U.S. Senate roll call
// shows each senator's state, heads the column "State", and finds senators by state code; the
// committee Show button is a no-script fallback when the committee menu redraws in place; the
// roll call's empty lines read as sentences; a committee vote's panel never claims every seat of
// the chamber; the hidden seat controls hide every part of themselves; the floor vote list and the
// bill list keep room for their wide columns at tablet widths; and both vote pages name themselves.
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
const fixture = vi.hoisted(() => ({ data: null as unknown, loads: 0 }));
// The workspace vote page keys its private read by the reader's user id (K-925).
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), requireUserId: async () => "user-1" }));
vi.mock("@/lib/page", () => ({
  loadWorkspace: async () => {
    fixture.loads++;
    return fixture.data;
  },
  one: (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v),
}));

import { EverySeat, filterRoll, FullRollCall, type RollFilter, type VoteQuery } from "@/components/VoteDetail";
import { VotePanel } from "@/components/VotePanel";
import type { Cast } from "@/lib/data/bills";
import type { RollRow, VoteHead } from "@/lib/data/votePage";
import { siteCss } from "./k377-css";

const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
/** The declarations of `selector`, at the top level or inside the media query `media`. */
function rule(selector: string, media?: string): string {
  let text = css;
  if (media) {
    const head = `@media ${media} {`;
    const blocks: string[] = [];
    for (let at = css.indexOf(head); at > -1; at = css.indexOf(head, at + 1)) blocks.push(css.slice(at, css.indexOf("\n}", at)));
    text = blocks.join("\n");
  }
  const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return [...text.matchAll(new RegExp(`(?:^|\\n)\\s*(?:[^{}\\n]*, )?${esc}(?:, [^{}\\n]*)? \\{([^}]*)\\}`, "g"))]
    .map((m) => m[1]!)
    .join(";");
}

const VOTE = "01a1ffb7-0935-7f83-9a6c-996e0bf2968e";
const BASE = `/votes/${VOTE}`;

function seat(n: number, name: string, party: string, position: string, where: { district?: string; state?: string }): RollRow {
  return {
    key: `k${n}`,
    personId: `0190a0b0-0000-7000-8000-0000000001${String(n).padStart(2, "0")}`,
    name,
    fullName: name,
    title: "Sen.",
    party,
    district: where.district ?? null,
    state: where.state ?? null,
    position,
    brokeWithParty: false,
    committeeKind: "policy",
    tenureYears: 2,
    termYears: 6,
    unity: null,
    onCommittee: null,
    chair: false,
    partyMajority: null,
    breaksThisSession: 0,
  };
}

const senate: RollRow[] = [
  seat(1, "R. Scott", "Republican", "aye", { state: "FL" }),
  seat(2, "A. Moody", "Republican", "aye", { state: "FL" }),
  seat(3, "P. Murray", "Democratic", "nay", { state: "WA" }),
  seat(4, "M. Cantwell", "Democratic", "nay", { state: "WA" }),
  seat(5, "F. Flores", "Democratic", "nv", { state: "NM" }),
];
const house: RollRow[] = [
  seat(1, "A. Alder", "Democratic", "aye", { district: "1" }),
  seat(2, "B. Birch", "Republican", "nay", { district: "2" }),
];
const noPlace: RollRow[] = [seat(1, "A. Alder", "Democratic", "aye", {}), seat(2, "B. Birch", "Republican", "nay", {})];

const query: VoteQuery = { view: "chamber", color: "party_vote", committee: null, filter: "all", q: "" };
function roll(seats: RollRow[], filter: RollFilter = "all", q = ""): string {
  return renderToStaticMarkup(
    <FullRollCall
      seats={seats}
      filter={filter}
      q={q}
      view="chamber"
      base={BASE}
      href={(over) => `${BASE}?${new URLSearchParams(Object.entries(over).filter(([, v]) => v) as [string, string][])}`}
      state={{ ...query, filter, q }}
    />,
  );
}
const header = (html: string) => [...html.matchAll(/<th[^>]*>([^<]*)<\/th>/g)].map((m) => m[1]);

describe("a U.S. Senate roll call", () => {
  it("shows each senator's state under the header State", () => {
    const html = roll(senate);
    expect(header(html)).toEqual(["Member", "State", "Vote"]);
    expect(html).toMatch(/data-label="State">FL</);
    expect(html).toMatch(/data-label="State">WA</);
    // The party suffix names the state, as a district does elsewhere.
    expect(html).toContain("R-FL");
    expect(html).not.toContain("District");
  });

  it("finds senators by state code", () => {
    expect(filterRoll(senate, "all", "FL").map((s) => s.name)).toEqual(["R. Scott", "A. Moody"]);
    expect(filterRoll(senate, "all", "fl").map((s) => s.name)).toEqual(["R. Scott", "A. Moody"]);
    expect(filterRoll(senate, "aye", "WA")).toEqual([]);
    // A name still matches by its words.
    expect(filterRoll(senate, "all", "murray").map((s) => s.name)).toEqual(["P. Murray"]);
    const html = roll(senate, "all", "FL");
    expect(html).toContain("R. Scott");
    expect(html).toContain("A. Moody");
    expect(html).not.toContain("Murray");
  });

  it("leaves a state legislature's roll call under District, and hides the column with neither", () => {
    expect(header(roll(house))).toEqual(["Member", "District", "Vote"]);
    expect(roll(house)).toMatch(/data-label="District">1</);
    expect(filterRoll(house, "all", "2").map((s) => s.name)).toEqual(["B. Birch"]);
    expect(header(roll(noPlace))).toEqual(["Member", "Vote"]);
  });
});

describe("the roll call's empty lines", () => {
  it("reads as a sentence for every filter and a search", () => {
    expect(roll(senate, "nv", "zz")).toContain("No members who did not vote match &quot;zz&quot;.");
    expect(roll(senate, "aye", "zz")).toContain("No members who voted aye match &quot;zz&quot;.");
    expect(roll(senate, "nay", "zz")).toContain("No members who voted nay match &quot;zz&quot;.");
    expect(roll(senate, "broke", "zz")).toContain("No members who broke with their party match &quot;zz&quot;.");
    expect(roll(senate, "all", "zz")).toContain("No members match &quot;zz&quot;.");
    expect(roll(senate, "nv", "zz")).not.toMatch(/No Not voting/);
  });

  it("offers Show all members only when a filter is on", () => {
    const allEmpty = roll([], "all");
    expect(allEmpty).toContain("No members match this filter.");
    expect(allEmpty).not.toContain("Show all members");
    expect(roll([], "aye")).toContain("Show all members");
  });
});

const head = {
  id: VOTE,
  chamberId: "us-upper",
  chamberName: "Senate",
  chamberSeats: 100,
  committeeName: null,
  votedOn: "2026-03-01",
  motion: "On passage",
  motionKind: "passage",
  threshold: "majority_elected",
  recordKind: "roll_call",
  result: "pass",
  reportedCounts: {},
  countsMatch: true,
  adapter: null,
  asOf: null,
  billId: null,
  billIdentifier: "S 100",
  committeeId: null,
  sessionId: "s",
  memberTitle: "Senator",
  termYears: 6,
  needed: 51,
  casts: 5,
  aye: 2,
  nay: 2,
  notVoting: 1,
  timeZone: "America/New_York",
} as unknown as VoteHead;

function seats(onCommittee?: (id: string) => void): string {
  return renderToStaticMarkup(
    <EverySeat
      head={head}
      seats={senate}
      tiles={[]}
      split={[]}
      committees={[{ id: "0190a0b0-0000-7000-8000-000000000c01", name: "Finance" }]}
      picked={null}
      view="chamber"
      mode="party_vote"
      modes={[{ value: "party_vote", label: "Party and vote" }]}
      base={BASE}
      href={() => BASE}
      state={query}
      tilesBase={null}
      onCommittee={onCommittee}
    />,
  );
}

describe("the committee Show button", () => {
  it("renders only inside noscript when the committee menu redraws in place", () => {
    const live = seats(() => {});
    expect(live).toMatch(/<noscript><button class="btn" type="submit">Show<\/button><\/noscript>/);
    expect(live.replace(/<noscript>[\s\S]*?<\/noscript>/g, "")).not.toContain(">Show</button>");
  });

  it("stays a plain button on the no-script page", () => {
    const plain = seats();
    expect(plain).toContain(">Show</button>");
    expect(plain).not.toContain("<noscript>");
  });

  it("marks a seat control that does not apply as inert", () => {
    const html = renderToStaticMarkup(
      <EverySeat
        head={head}
        seats={senate}
        tiles={[]}
        split={[]}
        committees={[{ id: "0190a0b0-0000-7000-8000-000000000c01", name: "Finance" }]}
        picked={null}
        view="party"
        mode="party_vote"
        modes={[{ value: "party_vote", label: "Party and vote" }]}
        base={BASE}
        href={() => BASE}
        state={query}
        tilesBase={null}
      />,
    );
    const off = [...html.matchAll(/<[a-z]+ [^>]*data-off=""[^>]*>/g)].map((m) => m[0]);
    expect(off.length).toBeGreaterThan(0);
    for (const tag of off) expect(tag).toContain("inert");
  });
});

describe("a committee vote's panel", () => {
  it("never says the chamber view shows every seat", () => {
    const casts: Cast[] = senate.map((s) => ({ voteId: VOTE, personId: s.personId, name: s.name, position: s.position ?? "", party: s.party, district: null }));
    const vote = { ...head, committeeName: "Finance", committeeId: "c" } as unknown as VoteHead;
    const html = renderToStaticMarkup(<VotePanel vote={vote} casts={casts} chamberHref="/chambers/x" timeZone="America/New_York" />);
    expect(html).not.toContain("every seat");
    const floor = renderToStaticMarkup(<VotePanel vote={head} casts={casts} chamberHref="/chambers/x" timeZone="America/New_York" />);
    expect(floor).not.toContain("every seat");
    expect(floor).toContain("Open the full vote");
  });
});

describe("the stylesheet", () => {
  it("hides every part of a seat control that does not apply", () => {
    expect(rule(".seat-controls [data-off] *")).toMatch(/visibility:\s*hidden\s*!important/);
    expect(rule(".seat-controls[data-off] *")).toMatch(/visibility:\s*hidden\s*!important/);
  });

  it("stacks the floor vote list up to 900 px instead of scrolling it sideways (decision 0767)", () => {
    expect(rule(".t.floor-votes tr", "(max-width: 900px)")).toMatch(/display:\s*flex/);
    expect(css).not.toMatch(/\.t\.floor-votes \{ min-width: 54rem; \}/);
  });

  it("stacks the bill list up to 820 px, so Title and Last action keep their room", () => {
    expect(rule(".t.bill-list tr", "(max-width: 820px)")).toMatch(/grid-template-columns:\s*minmax\(0, 1fr\) auto/);
    expect(rule(".t.bill-list .col-bill", "(max-width: 1024px) and (min-width: 821px)")).toMatch(/width:\s*8.5rem/);
    expect(css).not.toContain("@media (max-width: 1024px) and (min-width: 641px) {\n  .t.bill-list");
  });

  it("fits the committee menu in a 375 px screen", () => {
    expect(rule(".seat-controls .sel > button")).toMatch(/width:\s*min\(20rem, 100%\)/);
    expect(rule(".seat-controls .menu-form")).toMatch(/min-width:\s*0/);
    expect(rule(".seat-controls .menu-form")).toMatch(/max-width:\s*100%/);
  });

  it("shades a sticky first cell with its focused row", () => {
    // K-473: the focused row's shade is the cells' background image (--row-shade), so the sticky
    // cell sets only its fill color and the shade paints over it.
    expect(rule(".t:is([data-legislatures], [data-districts]) :is(th, td):first-child")).toMatch(/background-color:\s*var\(--bg\)/);
    expect(rule(".t:is([data-legislatures], [data-districts]) :is(th, td):first-child")).not.toMatch(/(^|;)\s*background:/);
    expect(rule(".t tbody tr:has(a:focus-visible)")).toMatch(/^\s*--row-shade: var\(--sunk\);\s*$/);
  });

  it("keeps the spacing and radius on the scale", () => {
    expect(rule(".finder")).toMatch(/margin-top:\s*16px/);
    expect(rule(".recent")).toMatch(/margin:\s*4px 0 24px/);
    expect(rule(".recent-cards")).toMatch(/gap:\s*12px/);
    expect(rule(".recent-card")).toMatch(/padding:\s*12px/);
    expect(rule(".bell-panel")).toMatch(/border-radius:\s*4px/);
  });
});

describe("the vote pages' titles", () => {
  it("names the legislature on /votes", async () => {
    const { generateMetadata } = await import("@/app/(public)/votes/page");
    expect((await generateMetadata({ searchParams: Promise.resolve({ state: "wa" }) })).title).toBe("Washington floor votes");
    expect((await generateMetadata({ searchParams: Promise.resolve({ state: "zz" }) })).title).toBe("Floor votes");
  });

  it("names the workspace vote page after its bill and motion", async () => {
    fixture.data = { ws: { slug: "acme", name: "Acme" }, head };
    fixture.loads = 0;
    const { generateMetadata } = await import("@/app/w/[ws]/votes/[id]/page");
    const meta = await generateMetadata({ params: Promise.resolve({ ws: "acme", id: VOTE }), searchParams: Promise.resolve({}) });
    expect(meta.title).toBe("S 100, On passage");
    fixture.data = { ws: { slug: "acme", name: "Acme" }, head: { ...head, billIdentifier: null } };
    const bare = await generateMetadata({ params: Promise.resolve({ ws: "acme", id: "0190a0b0-0000-7000-8000-0000000000aa" }), searchParams: Promise.resolve({}) });
    expect(bare.title).toBe("On passage");
  });
});
