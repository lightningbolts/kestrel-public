// K-597: the bill and vote pages trimmed. Fiscal notes fold by package and agency, a closed bill's
// weigh-in says one sentence, "What it does" cleans an enacting clause or section list, the hearings
// table drops an empty Status column, one roll call draws the seat arc, the vote page leads with the
// bill, the majority line is HTML, unmatched members are "Party not on file", and the timeline's
// axis drops labels that would overlap.
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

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
const fixture = vi.hoisted(() => ({ vote: null as unknown }));
vi.mock("@/lib/data/pageLoads", async (orig) => ({
  ...(await orig<object>()),
  loadVotePage: async () => fixture.vote,
  loadVoteReplacement: async () => null,
}));

import VotePage from "@/app/(public)/votes/[id]/page";
import { FiscalNotes, NOTE_UNREADABLE, packageHeading } from "@/components/FiscalNotes";
import { SeatChart } from "@/components/SeatChart";
import { VotePanel } from "@/components/VotePanel";
import { WeighIn } from "@/components/WeighIn";
import { cleanDescription } from "@/app/(public)/bills/[state]/[session]/[id]/WhatItDoes";
import { overlapLabel } from "@/lib/overlap";
import { notVotingBreakdown } from "@/components/VoteDetail";
import { pickTicks, tickGap } from "@/components/Timeline";
import { closedBillNotice, sessionLawCitation } from "@/lib/weighIn";
import type { Cast, Vote } from "@/lib/data/bills";
import type { FiscalPackage } from "@/lib/data/fiscalNotes";
import type { RollRow, VoteHead } from "@/lib/data/votePage";
import type { Seat } from "@/lib/seats";

const TZ = "America/Los_Angeles";

const note = (id: string, agency: string, over: Partial<FiscalPackage["notes"][number]> = {}) => ({
  id,
  agency,
  form: "state" as const,
  impact: "estimated" as const,
  fte: null,
  localImpact: null,
  amounts: {},
  sourceUrl: `https://fnspublic.ofm.wa.gov/FNSPublicSearch/GetPDF?packageID=${id}`,
  parsed: true,
  ...over,
});

const pkg = (packageId: number, publishedOn: string, notes: FiscalPackage["notes"]): FiscalPackage => ({
  packageId,
  status: "final",
  versionId: null,
  versionLabel: "Original",
  proposed: false,
  amendment: null,
  publishedOn,
  firstSeen: publishedOn,
  source: "wa-ofm",
  sourceUrl: `https://fnspublic.ofm.wa.gov/FNSPublicSearch/GetPDF?packageID=${packageId}`,
  parseStatus: "parsed",
  adapter: "wa-ofm-fiscal-notes",
  asOf: new Date("2026-03-30T20:00:00Z"),
  notes,
});

const packages: FiscalPackage[] = [
  pkg(2, "2026-03-26", [
    note("n1", "Department of Commerce", {
      amounts: { "2025-27": { "General Fund-State 001-1": 1000 }, "2027-29": { "General Fund-State 001-1": 2000 } },
    }),
    note("n2", "Office of Financial Management", { impact: "indeterminate" }),
  ]),
  pkg(1, "2026-02-01", [note("n3", "Local Government")]),
];

describe("fiscal notes (finding #8)", () => {
  it("shows the newest package's totals and folds each agency and every older package", () => {
    const html = renderToStaticMarkup(<FiscalNotes packages={packages} timeZone={TZ} empty="none" fallback={null} />);
    // The newest package is open, its agencies are details.
    expect(html).toContain('<div class="fn-pkg" id="fiscal-2">');
    expect(html.match(/<details class="fn-agency"/g)).toHaveLength(3);
    // The older package is a details line that names it.
    expect(html).toContain('<details class="fn-pkg" id="fiscal-1">');
    expect(html).toContain("<summary class=\"fn-pkg-summary\"><span class=\"fn-title\">Final fiscal note on Original</span>");
    // Its own totals table is visible for the newest package.
    expect(html).toContain("Total cost of this package");
    expect(html).toContain("$1,000");
    expect(html).toContain("$2,000");
  });

  it("drops the box and the middle dot, and keeps year headers on one line", () => {
    const html = renderToStaticMarkup(<FiscalNotes packages={packages} timeZone={TZ} empty="none" fallback={null} />);
    expect(html).not.toContain("fn-card");
    expect(html).not.toContain(" · ");
    expect(html).not.toContain("—");
    expect(html).toContain("</span>, <a");
    expect(html).toContain('<th scope="col" class="num nowrap">2025-27</th>');
  });

  it("says why a note has no table in one sentence, then links the PDF", () => {
    const unread = { ...packages[0]!, notes: [note("n9", "Department of Ecology", { parsed: false })] };
    const html = renderToStaticMarkup(<FiscalNotes packages={[unread]} timeZone={TZ} empty="none" fallback={null} />);
    expect(html).toContain(NOTE_UNREADABLE.replaceAll("'", "&#x27;"));
    expect(html).toContain("Open note in PDF");
  });

  it("uses no em dash in the indeterminate line or published headings", () => {
    const html = renderToStaticMarkup(<FiscalNotes packages={packages} timeZone={TZ} empty="none" fallback={null} />);
    expect(html).toContain("Indeterminate, agency cannot estimate cost");
    expect(packageHeading({ status: "published", proposed: false, amendment: null, versionLabel: "25LSO-0057", source: "wy-lso" })).toBe(
      "Fiscal note: 25LSO-0057",
    );
  });
});

describe("a closed bill's weigh-in (finding #9)", () => {
  const closed = closedBillNotice("enacted", "2026-04-01", "Chapter 260, 2026 Laws");
  it("says when the bill became law and hides every action and the embed box", () => {
    const html = renderToStaticMarkup(
      <WeighIn
        billIdentifier="HB 1000"
        hearing={null}
        close={null}
        signupUrl="https://app.leg.wa.gov/csi/x"
        hasSignupLink
        commentUrl="https://app.leg.wa.gov/pbc/bill/1000"
        seats={null}
        timeZone={TZ}
        closedNotice={closed}
        embedSnippet="<iframe></iframe>"
      />,
    );
    expect(html).toContain("This bill became law on Apr 1, 2026 as Chapter 260, 2026 Laws.");
    expect(html).not.toContain("No hearing scheduled");
    expect(html).not.toContain("Sign up to testify");
    expect(html).not.toContain("Send a comment");
    expect(html).not.toContain("Embed this box");
  });

  it("reads the session-law citation from the history and names the other endings", () => {
    expect(sessionLawCitation([{ description: "Governor signed." }, { description: "Chapter 260, 2026 Laws." }])).toBe(
      "Chapter 260, 2026 Laws",
    );
    expect(closedBillNotice("enacted", "2026-04-01", null)).toBe("This bill became law on Apr 1, 2026.");
    expect(closedBillNotice("vetoed", "2026-04-02", null)).toBe("This bill was vetoed on Apr 2, 2026.");
    expect(closedBillNotice("dead", null, null)).toBe("This bill failed for the session, so no hearing or comment is possible now.");
    expect(closedBillNotice("in_committee", "2026-04-02", null)).toBeNull();
  });
});

describe('"What it does" (finding #10 and W14)', () => {
  it("strips an enacting clause and its trailing semicolon", () => {
    expect(cleanDescription("AN ACT Relating to parking;", "Parking rules")).toEqual({ text: "parking", amend: null });
    expect(cleanDescription("AN ACT Relating to Parking;", "Parking")).toBeNull();
  });

  it("leads with the purpose of an Ohio section list and folds the sections", () => {
    const cleaned = cleanDescription(
      "To amend sections 133.18, 306.32, and 5748.08 of the Revised Code to require tax rates as true value percentages.",
      "Require tax rate as a true value percentage on tax bills, ballots",
    )!;
    expect(cleaned.text).toBe("To require tax rates as true value percentages");
    expect(cleaned.amend).toEqual({
      count: 3,
      code: "Revised Code",
      list: "133.18, 306.32, and 5748.08",
    });
  });
});

describe("votes on the bill page (findings #12, #14, #15 and W14)", () => {
  const vote = (id: string): Vote => ({
    id,
    chamberId: "h",
    chamberName: "House",
    chamberSeats: 7,
    committeeName: null,
    votedOn: "2026-03-01",
    motion: "Final passage",
    motionKind: "passage",
    threshold: "majority_elected",
    recordKind: "roll_call",
    result: "pass",
    reportedCounts: { aye: 2, nay: 0 },
    countsMatch: true,
    adapter: "wa",
    asOf: null,
  });
  const casts: Cast[] = [
    { voteId: "v1", personId: "p1", name: "A. One", position: "aye", party: "Democratic", district: "1" },
    { voteId: "v1", personId: "p2", name: "B. Two", position: "aye", party: "Republican", district: "2" },
    { voteId: "v1", personId: "p3", name: "C. Three", position: "excused", party: "Democratic", district: "3" },
    { voteId: "v1", personId: "p4", name: "D. Four", position: "excused", party: null, district: "4" },
  ];

  it("draws the seat arc only on the newest roll call", () => {
    const chart = <SeatChart seats={[]} mode="party_vote" label="House seats" center="4 for a majority" />;
    const html = ["v1", "v2", "v3"]
      .map((id, i) =>
        renderToStaticMarkup(
          <VotePanel
            key={id}
            vote={vote(id)}
            casts={casts.map((c) => ({ ...c, voteId: id }))}
            chamberHref={`/votes/${id}#seats`}
            chamberChart={i === 0 ? chart : undefined}
          />,
        ),
      )
      .join("");
    expect(html.match(/class="seat-chart"/g)).toHaveLength(1);
    expect(html.match(/Open the full vote/g)).toHaveLength(3);
    expect(html).not.toContain("Chamber view");
  });

  it("names the reason inside Not voting, and calls an unmatched member Party not on file", () => {
    const html = renderToStaticMarkup(<VotePanel vote={vote("v1")} casts={casts} />);
    expect(html).toContain("Not voting 2 (Excused 2)");
    expect(html).toContain("Party not on file");
    expect(html).not.toContain("Not matched");
  });

  it("draws the majority line as HTML, not scaled SVG text", () => {
    const seats: Seat[] = [
      {
        key: "s1",
        personId: null,
        name: "A. One",
        title: "Rep.",
        party: "Democratic",
        district: "1",
        position: "aye",
        brokeWithParty: false,
        committeeKind: null,
        tenureYears: null,
        termYears: null,
        unity: null,
        onCommittee: null,
        chair: false,
      },
    ];
    const html = renderToStaticMarkup(<SeatChart seats={seats} mode="party_vote" label="Seats" center="50 for a majority" />);
    expect(html).toContain('<p class="seat-center-html">50 for a majority</p>');
    expect(html).not.toContain('class="seat-center"');
    // The keyboard help is screen-reader text tied to the chart, shown nowhere.
    expect(html).toMatch(/aria-describedby="[^"]+"/);
    expect(html).toContain('class="sr-only">Hover over a seat');
  });
});

function seat(n: number, party: string, position: string): RollRow {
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

const VOTE = "01900000-0000-7000-8000-00000000d001";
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
  reportedCounts: { aye: 2, nay: 1 },
  countsMatch: true,
  adapter: "oh",
  asOf: new Date("2026-12-02T12:00:00Z"),
  billId: "b1",
  billIdentifier: "HB 2114",
  committeeId: null,
  sessionId: "s1",
  memberTitle: "Representative",
  termYears: 2,
  needed: 4,
  casts: 3,
  aye: 2,
  nay: 1,
  notVoting: 0,
  timeZone: "America/New_York",
  abbr: "oh",
  sessionName: "136th General Assembly",
  billLabel: "HB 2114",
  billTitle: "Defective license plates",
  billPath: "/bills/oh/136/hb-2114",
} as unknown as VoteHead;

describe("the vote page's title (finding #13)", () => {
  beforeEach(() => {
    fixture.vote = {
      vote: head,
      head,
      seats: [seat(1, "Republican", "aye"), seat(2, "Democratic", "aye"), seat(3, "Republican", "nay")],
      tiles: [],
      shapeMap: null,
      split: [],
      changed: { rollCalls: [], members: [] },
      others: [],
      committees: [],
      memberships: [],
    };
  });

  it("starts the H1 with the bill number and puts the motion in the lede", async () => {
    const el = await (VotePage as unknown as (p: unknown) => Promise<React.ReactElement>)({
      params: Promise.resolve({ id: VOTE }),
      searchParams: Promise.resolve({}),
    });
    const html = renderToStaticMarkup(el);
    expect(html).toContain('<h1><span class="bill-no">HB 2114</span>, Defective license plates</h1>');
    expect(html).toContain('<p class="lede">On the motion to concur in Senate amendments</p>');
  });
});

describe("a stored text-match score (W15)", () => {
  it("never calls a boilerplate 100% match shared policy", () => {
    expect(
      overlapLabel(
        1,
        "Prohibit enforcing property tax liens against certain homesteads",
        "Require tax rate as a true value percentage on tax bills, ballots",
      ),
    ).toBe("High overlap");
    expect(overlapLabel(1, "Require tax rate on ballots", "Require tax rate on homesteads")).toBe("100% shared text");
    expect(overlapLabel(0.8, "Parking rules", "Parking fees")).toBe("80% shared text");
  });
});

describe("the timeline's axis tick picker (W11)", () => {
  it("drops any label that would overlap the one before it", () => {
    const ticks = [
      { pct: 0, label: "2025" },
      { pct: 5, label: "2025" },
      { pct: 25, label: "2025" },
      { pct: 26, label: "2026" },
      { pct: 60, label: "2026" },
    ];
    const picked = pickTicks(ticks);
    expect(picked.map((t) => t.pct)).toEqual([0, 25, 60]);
    for (let i = 1; i < picked.length; i++) {
      expect(picked[i]!.pct - picked[i - 1]!.pct).toBeGreaterThanOrEqual(tickGap(picked[i - 1]!.label));
    }
  });
});

describe("the roll call filter's Not voting label (finding #15)", () => {
  it("names the reasons inside Not voting", () => {
    expect(notVotingBreakdown([{ position: "excused" }, { position: "excused" }, { position: "aye" }])).toBe(" (Excused 2)");
    expect(notVotingBreakdown([{ position: "excused" }, { position: "absent" }])).toBe(" (Excused 1, Absent 1)");
    expect(notVotingBreakdown([{ position: "aye" }, { position: null }])).toBe("");
  });
});
