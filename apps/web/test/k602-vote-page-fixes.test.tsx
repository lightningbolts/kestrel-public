// K-602 (full-pass F5, F6, F9, F10, F43, audit #14): a majority-of-voting arc names the votes
// cast, a floor arc totals the chamber's seats with vacancies dashed, an amendment leads with the
// amendment rather than the clerk's code, a long roll call folds after 50 members, and the dark
// "Not voting" swatch keeps a rim. The makeup chart's majority line is HTML, never SVG text.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, replace: () => {} }),
  useSearchParams: () => null,
}));

import { MakeupChart } from "@/components/MakeupChart";
import { amendmentTitle, EverySeat, FullRollCall, ROLL_SHOWN, type VoteQuery } from "@/components/VoteDetail";
import type { RollRow, VoteHead } from "@/lib/data/votePage";
import { seatCount, seatCenterLine, type Seat } from "@/lib/seats";
import { siteCss } from "./k377-css";

const VOTE = "0190a0b0-0000-7000-8000-00000000c602";
const BASE = `/votes/${VOTE}`;
const query: VoteQuery = { view: "chamber", color: "party_vote", committee: null, filter: "all", q: "" };

function member(i: number, position: string, party = i % 2 ? "Republican" : "Democratic"): RollRow {
  return {
    key: `k${i}`,
    personId: `0190a0b0-0000-7000-8000-${String(i).padStart(12, "0")}`,
    name: `M. Member${i}`,
    fullName: `Member ${i}`,
    title: "Rep.",
    party,
    district: String(i + 1),
    position,
    brokeWithParty: false,
    committeeKind: "policy",
    tenureYears: 2,
    termYears: 2,
    unity: null,
    onCommittee: null,
    chair: false,
    partyMajority: null,
    breaksThisSession: 0,
  };
}

function seats(n: number, aye: number): RollRow[] {
  return Array.from({ length: n }, (_, i) => member(i, i < aye ? "aye" : "nay"));
}

function head(over: Partial<VoteHead>): VoteHead {
  return {
    id: VOTE,
    chamberId: "us-lower",
    chamberName: "House",
    chamberSeats: 435,
    committeeName: null,
    votedOn: "2026-12-01",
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
    billIdentifier: "HB 2034",
    committeeId: null,
    sessionId: "s",
    memberTitle: "Representative",
    termYears: 2,
    needed: 218,
    casts: 0,
    aye: 0,
    nay: 0,
    notVoting: 0,
    timeZone: "America/Los_Angeles",
    abbr: "wa",
    sessionName: "2025-2026",
    billLabel: "HB 2034",
    billTitle: null,
    billPath: null,
    ...over,
  };
}

function chamber(vote: VoteHead, rows: RollRow[]): string {
  return renderToStaticMarkup(
    <EverySeat
      head={vote}
      seats={rows}
      tiles={[]}
      split={[]}
      committees={[]}
      picked={null}
      view="chamber"
      mode="party_vote"
      modes={[{ value: "party_vote", label: "Party and vote" }]}
      base={BASE}
      href={() => BASE}
      state={query}
    />,
  );
}

function roll(rows: RollRow[], q = ""): string {
  return renderToStaticMarkup(
    <FullRollCall
      seats={rows}
      filter="all"
      q={q}
      view="chamber"
      base={BASE}
      href={(over) => `${BASE}?${new URLSearchParams(Object.entries(over).filter(([, v]) => v) as [string, string][])}`}
      state={{ ...query, q }}
    />,
  );
}

describe("a majority of the members voting (F5)", () => {
  it("names the votes cast in the centre line, matching the threshold sentence", () => {
    const rows = seats(94, 50);
    const html = chamber(head({ threshold: "majority_voting", needed: 48, aye: 50, nay: 44, casts: 94 }), rows);
    expect(html).toContain('<p class="seat-center-html">48 needed (94 voting)</p>');
    expect(html).not.toContain("48 for a majority");
  });

  it("keeps 'for a majority' when the threshold is a majority of the seats shown", () => {
    const rows = seats(98, 50);
    const html = chamber(head({ threshold: "majority_elected", needed: 50, aye: 50, nay: 48, casts: 98 }), rows);
    expect(html).toContain('<p class="seat-center-html">50 for a majority</p>');
    expect(html).not.toContain("needed (98 voting)");
    expect(seatCenterLine("majority_voting", 48, 94)).toBe("48 needed (94 voting)");
    expect(seatCenterLine("majority_elected", 50, 94)).toBe("50 for a majority");
  });
});

describe("a floor arc's vacant seats (F6)", () => {
  it("draws the chamber's 435 seats with 2 vacant, not the 433 casts", () => {
    const rows = seats(433, 220);
    const html = chamber(head({ chamberSeats: 435, needed: 218, aye: 220, nay: 213, casts: 433 }), rows);
    expect(html.match(/<circle[^>]*data-seat=""/g)).toHaveLength(433);
    expect(html.match(/<circle[^>]*data-vacant=""/g)).toHaveLength(2);
    expect(html).toContain('class="seat-total">435<');
    expect(html).toContain("433 members, 2 vacant, of 435 seats.");
  });
});

describe("an amendment vote's title (F9)", () => {
  it("reads the amendment number, sponsor, and bill from the clerk's code", () => {
    expect(amendmentTitle("1769 Dye Pg 4 Ln 33", "HB 2034", "Representative", "amendment")).toBe(
      "Amendment 1769 by Rep. Dye to HB 2034",
    );
  });

  it("keeps an unreadable motion as it is", () => {
    expect(amendmentTitle("Motion to reconsider", "HB 2034", "Representative", "amendment")).toBeNull();
    expect(amendmentTitle("1769 Dye Pg 4 Ln 33", "HB 2034", "Representative", "passage")).toBeNull();
  });
});

describe("a long roll call (F10)", () => {
  it("shows 50 rows and folds the other 70 under one line", () => {
    const html = roll(seats(120, 70));
    const rows = html.match(/<tr\b[^>]*>/g) ?? [];
    const extra = rows.filter((tag) => tag.includes("roll-extra"));
    expect(rows.length - 1 - extra.length).toBe(ROLL_SHOWN);
    expect(extra).toHaveLength(70);
    expect(html).toContain("Show 70 more members");
    expect(html).not.toContain("Show 50 more members");
  });

  it("still finds a member who sits past the first 50", () => {
    const html = roll(seats(120, 70), "Member 119");
    expect(html).toContain("Member 119");
    expect(html).not.toContain("roll-extra");
    expect(html).not.toContain("more members");
  });
});

describe("the vote stylesheet", () => {
  it("gives the dark Not voting swatch a rim and folds the roll call only with scripts on", () => {
    const css = siteCss();
    expect(css).toMatch(/\.key i\.nv \{[^}]*border:\s*1px solid var\(--line-strong\)/);
    expect(css).toMatch(/@media \(scripting: enabled\) \{\s*\.roll-call tr\.roll-extra \{ display: none; \}/);
    expect(css).toMatch(/\.roll-rows:has\(\.roll-more\[open\]\) \.roll-call tr\.roll-extra \{ display: table-row; \}/);
    expect(css).toMatch(/@media \(scripting: none\) \{\s*\.roll-more \{ display: none; \}/);
    // The old 7.5 px SVG caption has no rule left to draw it.
    expect(css).not.toContain(".seat-center {");
  });
});

describe("the makeup chart's majority line (audit #14)", () => {
  it("is HTML at the small text size, never SVG text", () => {
    const rows: Seat[] = Array.from({ length: 97 }, (_, i) => ({ ...member(i, "aye"), position: null }));
    const html = renderToStaticMarkup(
      <MakeupChart
        seats={rows}
        mode="party"
        modes={[{ value: "party", label: "Party", href: "/people#makeup" }]}
        label="House seats"
        count={seatCount(98, rows.length)}
        empty={<p>No members.</p>}
      />,
    );
    expect(html).toContain('<p class="seat-center-html">50 for a majority</p>');
    expect(html).not.toMatch(/<text[^>]*>[^<]*for a majority/);
  });
});
