// K-915 review fixes: bill metadata uses exact primary sponsor and resolution-aware stage,
// vote citations include tallies only for roll calls, and the server-rendered citation fallback
// appears on the public vote page.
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
vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined }), headers: async () => new Headers() }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

const fixture = vi.hoisted(() => ({
  shared: null as unknown,
  simpleResolution: false,
  vote: null as unknown,
}));

vi.mock("@/lib/data/pageLoads", async (orig) => ({
  ...(await orig<object>()),
  loadBill: async () => fixture.shared,
  loadVotePage: async () => fixture.vote,
  loadVoteReplacement: async () => null,
  loadBillVersions: async () => ({ versions: [], summaries: [] }),
  loadBillMachineText: async () => ({ detail: null, related: [], lengths: [] }),
  loadBillFiscal: async () => ({ packages: [], read: null }),
  loadBillSignIns: async () => ({ hearings: [], read: null }),
  loadBillGraph: async () => null,
  loadBillStatutes: async () => [],
  loadMemberCasts: async () => [],
  loadPolicySpread: async () => [],
}));
vi.mock("@/app/(public)/bills/[state]/[session]/[id]/resolution", () => ({
  billIsSimpleResolution: async () => fixture.simpleResolution,
  billClassification: async () => [],
}));
vi.mock("@/lib/data/compare", async (orig) => ({ ...(await orig<object>()), loadPolicySpread: async () => [] }));

import { generateMetadata as billMetadata } from "@/app/(public)/bills/[state]/[session]/[id]/page";
import { generateMetadata as voteMetadata, default as VotePage } from "@/app/(public)/votes/[id]/page";
import { voteCitationStatus } from "@/lib/publicMetadata";

const VOTE = "01900000-0000-7000-8000-00000000d001";

function billShared(sponsors: unknown[], over: Record<string, unknown> = {}) {
  return {
    bill: {
      id: "bill-1",
      identifier: "HCR 4401",
      title: "A concurrent resolution about ferry fares",
      shortTitle: "Ferry fares",
      stage: "passed_origin",
      abbr: "wa",
      jurisdictionName: "Washington",
      sessionName: "2025-26 Regular Session",
      ...over,
    },
    sponsors,
    chambers: [
      { id: "wa-upper", kind: "upper", name: "Senate", seats: 49 },
      { id: "wa-lower", kind: "lower", name: "House", seats: 98 },
    ],
    key: { session: "2025-2026" },
  };
}

function voteHead(over: Record<string, unknown> = {}) {
  return {
    id: VOTE,
    chamberId: "oh-lower",
    chamberName: "House",
    chamberSeats: 7,
    committeeName: null,
    votedOn: "2026-12-01",
    motion: "Final passage",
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
    casts: 0,
    aye: 3,
    nay: 2,
    notVoting: 0,
    timeZone: "America/New_York",
    abbr: "oh",
    sessionName: "136th General Assembly",
    billLabel: "HB 1",
    billTitle: "Housing",
    billPath: "/bills/oh/136/hb-1",
    ...over,
  };
}

function voteFixture(over: Record<string, unknown> = {}) {
  const head = voteHead(over);
  return {
    vote: head,
    head,
    seats: [],
    tiles: [],
    shapeMap: null,
    split: [],
    changed: { rollCalls: [], members: [] },
    others: [],
    committees: [],
    memberships: [],
  };
}

async function renderVote(over: Record<string, unknown> = {}): Promise<string> {
  fixture.vote = voteFixture(over);
  const element = await (VotePage as unknown as (props: unknown) => Promise<React.ReactElement>)({
    params: Promise.resolve({ id: VOTE }),
    searchParams: Promise.resolve({}),
  });
  return renderToStaticMarkup(element);
}

beforeEach(() => {
  fixture.simpleResolution = false;
});

describe("bill OG metadata uses the page's exact facts", () => {
  it("never promotes the first cosponsor to prime sponsor", async () => {
    fixture.shared = billShared([
      { kind: "cosponsor", name: "First Cosponsor", party: "Republican", district: "4" },
      { kind: "primary", name: "Jane Doe", party: "Democratic", district: "15" },
    ]);
    const meta = await billMetadata({
      params: Promise.resolve({ state: "wa", session: "2025-2026", id: "hcr-4401" }),
    });
    expect(meta.description).toContain("Prime sponsor Jane Doe (D-15)");
    expect(meta.description).not.toContain("First Cosponsor");

    fixture.shared = billShared([{ kind: "cosponsor", name: "First Cosponsor", party: "Republican", district: "4" }]);
    const none = await billMetadata({
      params: Promise.resolve({ state: "wa", session: "2025-2026", id: "hcr-4401" }),
    });
    expect(none.description).not.toContain("Prime sponsor");
    expect(none.description).not.toContain("First Cosponsor");
  });

  it("labels a simple resolution's passed_origin stage as Adopted", async () => {
    fixture.simpleResolution = true;
    fixture.shared = billShared([]);
    const meta = await billMetadata({
      params: Promise.resolve({ state: "wa", session: "2025-2026", id: "hcr-4401" }),
    });
    expect(meta.openGraph?.title).toBe("HCR 4401, Adopted");
    expect(meta.description).toContain("HCR 4401, Adopted");
    expect(meta.description).not.toContain("Passed origin chamber");
  });
});

describe("vote citations distinguish roll calls from voice votes and committee reports", () => {
  it("includes a numeric Aye/Nay tally for a roll call", async () => {
    const html = await renderVote({ recordKind: "roll_call", result: "pass" });
    expect(html).toContain("Passed, 3 to 2");
  });

  it("never invents a 0 to 0 tally for a voice vote", async () => {
    const html = await renderVote({ recordKind: "voice", result: "pass", reportedCounts: {} });
    expect(html).toContain("Passed by voice vote");
    expect(html).not.toMatch(/Passed, \d+ to \d+/);
    expect(html).not.toContain("0 to 0");
  });

  it("names committee report signatures instead of Aye/Nay counts", async () => {
    const html = await renderVote({ recordKind: "committee_report", result: null, reportedCounts: {} });
    expect(html).toContain("Committee report signatures");
    expect(html).not.toContain("0 to 0");
    expect(html).not.toMatch(/Aye \d+ to Nay \d+/);
  });

  it("keeps roll-call-only tallies out of vote social metadata for non-roll-call records", async () => {
    fixture.vote = voteFixture({ recordKind: "committee_report", result: null, reportedCounts: {} });
    const meta = await voteMetadata({ params: Promise.resolve({ id: VOTE }) });
    expect(meta.description).not.toContain("Aye 0 to Nay 0");
    expect(meta.description).not.toContain("0 to 0");
  });

  it("formats the status line directly for every record type", () => {
    expect(voteCitationStatus({ recordKind: "roll_call", result: "Passed", tally: { aye: 3, nay: 2 } })).toBe("Passed, 3 to 2");
    expect(voteCitationStatus({ recordKind: "voice", result: "Passed", tally: { aye: 0, nay: 0 } })).toBe("Passed by voice vote");
    expect(voteCitationStatus({ recordKind: "unrecorded", result: null, tally: { aye: 0, nay: 0 } })).toBe("Vote without a roll call");
    expect(voteCitationStatus({ recordKind: "committee_report", result: "Passed", tally: { aye: 0, nay: 0 } })).toBe(
      "Committee report signatures",
    );
    expect(
      voteCitationStatus({ recordKind: "roll_call", result: "Passed", tally: { aye: 1, nay: 0 }, report: true }),
    ).toBe("Committee report signatures");
  });
});

describe("public vote page citation fallback", () => {
  it("renders a selectable no-JS details citation alongside the copy button", async () => {
    const html = await renderVote({ recordKind: "roll_call", result: "pass" });
    expect(html).toContain("Copy citation");
    expect(html).toContain('<details class="citation-fallback">');
    expect(html).toContain("<summary>Citation</summary>");
    expect(html).toMatch(/Canonical: https?:\/\//);
    expect(html).toContain(`/votes/${VOTE}`);
  });
});
