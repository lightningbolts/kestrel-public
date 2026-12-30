// K-324: the workspace vote page draws the public page's sections (components/VoteDetail), so
// both say Aye and Nay, color parties the same way, and show the same tally, while its links to
// other votes stay inside the workspace. A pure render, no database.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { ChangedSides, RollRow, VoteHead } from "@/lib/data/votePage";

vi.mock("next/link", () => ({
  default: ({ href, children, scroll, ...rest }: { href: string; scroll?: boolean; children: ReactNode }) => (
    <a href={href} data-scroll={scroll === false ? "false" : "true"} {...rest}>
      {children}
    </a>
  ),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  useRouter: () => ({ push: () => {}, replace: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => null,
}));

const fixture = vi.hoisted(() => ({ data: null as unknown }));
vi.mock("@/lib/page", () => ({
  loadWorkspace: async () => fixture.data,
  one: (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v),
}));

// The page keys its private read by the reader's user id (K-925).
vi.mock("@/lib/auth", () => ({ requireUserId: async () => "user-1" }));

const spies = vi.hoisted(() => ({}) as Record<string, ReturnType<typeof vi.fn>>);
vi.mock("@/components/VoteDetail", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/components/VoteDetail")>();
  const wrap = <K extends "EverySeat" | "BrokeWithParty" | "ChangedSidesTable" | "FullRollCall" | "OtherVotes">(k: K) => {
    spies[k] = vi.fn(real[k] as (p: never) => ReactNode);
    return spies[k];
  };
  return {
    ...real,
    EverySeat: wrap("EverySeat"),
    BrokeWithParty: wrap("BrokeWithParty"),
    ChangedSidesTable: wrap("ChangedSidesTable"),
    FullRollCall: wrap("FullRollCall"),
    OtherVotes: wrap("OtherVotes"),
  };
});

import VotePage from "@/app/w/[ws]/votes/[id]/page";

const VOTE = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const OTHER = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5c";
const P1 = "0190a1b2-c3d4-7e5f-8a9b-000000000001";
const P2 = "0190a1b2-c3d4-7e5f-8a9b-000000000002";

const head: VoteHead = {
  id: VOTE,
  chamberId: "0190a1b2-c3d4-7e5f-8a9b-0000000000c1",
  chamberName: "House",
  chamberSeats: 98,
  committeeName: null,
  votedOn: "2027-02-10",
  motion: "Final passage",
  motionKind: "passage",
  threshold: "majority_elected",
  recordKind: "roll_call",
  result: "pass",
  reportedCounts: { yeas: 1, nays: 1 },
  countsMatch: true,
  adapter: "wa_leg",
  asOf: new Date("2027-02-10T20:00:00Z"),
  billId: "0190a1b2-c3d4-7e5f-8a9b-0000000000b1",
  billIdentifier: "HB 1000",
  committeeId: null,
  sessionId: "0190a1b2-c3d4-7e5f-8a9b-0000000000s1",
  memberTitle: "Rep.",
  termYears: 2,
  needed: 50,
  casts: 2,
  aye: 1,
  nay: 1,
  notVoting: 0,
  timeZone: "America/Los_Angeles",
  abbr: "wa",
  sessionName: "2025-2026",
  billLabel: "HB 1000",
  billTitle: null,
  billPath: null,
};

function row(over: Partial<RollRow>): RollRow {
  return {
    key: "k",
    personId: P1,
    name: "A. Moreno",
    fullName: "Anna Moreno",
    title: "Rep.",
    party: "Democratic",
    district: "12",
    position: "aye",
    brokeWithParty: false,
    committeeKind: null,
    tenureYears: 2,
    termYears: 2,
    unity: null,
    onCommittee: null,
    chair: false,
    partyMajority: "aye",
    breaksThisSession: 0,
    ...over,
  };
}

const seats = [
  row({ key: "a" }),
  row({ key: "b", personId: P2, name: "B. Lee", fullName: "Ben Lee", party: "Republican", district: "3", position: "nay", partyMajority: "aye", brokeWithParty: true, breaksThisSession: 4 }),
];
const changed: ChangedSides = {
  rollCalls: [{ id: OTHER, votedOn: "2027-01-20", motion: "Second reading" }],
  members: [{ personId: P2, name: "B. Lee", party: "Republican", district: "3", positions: { [OTHER]: "aye", [VOTE]: "nay" } }],
};

fixture.data = {
  ws: { id: "w1", slug: "acme", name: "Acme Advocacy", role: "owner" },
  head,
  seats,
  tiles: [],
  shapeMap: null,
  split: [],
  changed,
  others: [
    { id: OTHER, votedOn: "2027-01-20", motion: "Second reading", chamberName: "House", aye: 60, nay: 38, recordKind: "roll_call" },
  ],
  committees: [],
  picked: null,
  memberships: [],
};

describe("workspace vote page", () => {
  it("draws the public vote sections, in Aye and Nay, with links kept in the workspace", async () => {
    const page = await VotePage({ params: Promise.resolve({ ws: "acme", id: VOTE }), searchParams: Promise.resolve({}) });
    const html = renderToStaticMarkup(page);
    for (const k of ["EverySeat", "BrokeWithParty", "ChangedSidesTable", "FullRollCall", "OtherVotes"]) {
      expect(spies[k], k).toHaveBeenCalled();
    }
    expect(html).toContain("Aye");
    expect(html).toContain("Nay");
    expect(html).not.toMatch(/>Yes</);
    expect(html).toContain(`href="/w/acme/votes/${OTHER}"`);
    expect(html).not.toContain(`href="/votes/${OTHER}"`);
    expect(html).toContain(`href="/w/acme/bills/${head.billId}"`);
    // The seat and roll call switches link to the workspace page, never the public one (K-326).
    expect(html).toContain(`href="/w/acme/votes/${VOTE}?`);
    expect(html).not.toMatch(/href="\/votes\//);
    expect(html).toContain("Party breaks this session");
  });

  it("shows a committee report's signatures, never ayes and nays (rule 9)", async () => {
    for (const k of Object.keys(spies)) spies[k]!.mockClear();
    const data = fixture.data as { head: VoteHead };
    const saved = data.head;
    data.head = { ...head, recordKind: "committee_report", committeeName: "Finance", reportedCounts: {} };
    try {
      const page = await VotePage({ params: Promise.resolve({ ws: "acme", id: VOTE }), searchParams: Promise.resolve({}) });
      const html = renderToStaticMarkup(page);
      expect(html).toContain("Signatures on a committee report are not ayes or nays.");
      expect(spies.EverySeat).not.toHaveBeenCalled();
      expect(spies.FullRollCall).not.toHaveBeenCalled();
      expect(html).toContain(`href="/w/acme/votes/${OTHER}"`);
    } finally {
      data.head = saved;
    }
  });
});
