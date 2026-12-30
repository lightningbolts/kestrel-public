// K-411 (decision 0469): a bill with many roll calls loads fast. The bill page shows each roll
// call's tally and party split from counts, and links to the vote page for the member list, so a
// bill with 50 roll calls of 435 casts sends no member names. The vote page keeps the names and
// the vote sums check.
//
// One stand-in legislature plays the bill: kind 'territory' with an abbreviation no real
// legislature uses, so real rows in a local database never meet these.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { billVoteCounts, CAST_COUNTS_SQL, memberCasts } from "@/lib/data/bills";
import { VotePanel } from "@/components/VotePanel";
import { admin, tag } from "./fixtures";

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, refresh: () => {}, replace: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));

const t = tag();
const AB = "qj"; // k408-bill-head.test.tsx seeds "qy"; tests share one database
const JID = `ocd-jurisdiction/test:k411-${t}/government`;
const CHAMBER = `k411-${t}-lower`;
const ROLL_CALLS = 50;
const SEATS = 435;
// Every member's name carries this mark, so the test can look for any of them in the page.
const MARK = `Kfourelevenmember${t.replace(/[^a-z0-9]/gi, "")}`;
let billId = "";
let voteIds: string[] = [];
let personIds: string[] = [];

beforeAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'territory', $2, $3, 'America/New_York', 'Test Congress')`,
      [JID, `K-411 ${t}`, AB],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
       values ($1, $2, 'lower', 'House', 'Representative', $3)`,
      [CHAMBER, JID, SEATS],
    );
    const session = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '119', '119th Congress', 'biennium', true, '2025-01-03') returning id`,
        [JID],
      )
    ).rows[0]!.id;
    billId = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                                 title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HR', 1, 'HR 1', 'A big bill', 'passed_origin', '2025-01-03', '2025-07-03', '\\x00', now())
         returning id`,
        [JID, session, CHAMBER],
      )
    ).rows[0]!.id;
    personIds = (
      await c.query<{ id: string }>(
        `insert into core.people (full_name, sort_name, given_name, family_name)
         select $1 || ' ' || g, $1 || ' ' || lpad(g::text, 3, '0'), $1, g::text from generate_series(1, $2) g
         returning id`,
        [MARK, SEATS],
      )
    ).rows.map((r) => r.id);
    voteIds = (
      await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                 record_kind, result, reported_counts, source_key)
         select $1, $2, $3, date '2025-01-10' + g, 'Motion number ' || g, 'other', 'majority_voting', 'roll_call',
                'pass', '{"yea": 230, "nay": 200, "not voting": 5}', $4 || g
           from generate_series(1, $5) g returning id`,
        [session, CHAMBER, billId, `k411-${t}-`, ROLL_CALLS],
      )
    ).rows.map((r) => r.id);
    // Seats 1 to 230 aye, 231 to 430 nay, the last five not voting; odd seats Democratic.
    await c.query(
      `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
       select v, p.id, p.full_name,
              case when p.n <= 230 then 'aye' when p.n <= 430 then 'nay' else 'not_voting' end,
              case when p.n % 2 = 1 then 'Democratic' else 'Republican' end, p.n::text
         from unnest($1::uuid[]) v,
              (select id, full_name, row_number() over (order by sort_name) as n
                 from core.people where id = any($2::uuid[])) p`,
      [voteIds, personIds],
    );
  } finally {
    await c.end();
  }
}, 120_000);

afterAll(async () => {
  const c = await admin();
  try {
    if (billId) await c.query("delete from core.votes where bill_id = $1", [billId]);
    if (billId) await c.query("delete from ingest.jobs where payload->>'bill_id' = $1", [billId]);
    await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.people where id = any($1::uuid[])", [personIds]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.jurisdictions where id = $1", [JID]);
  } finally {
    await c.end();
  }
});

describe("the bill page with 50 roll calls of 435 casts", () => {
  it("names no member from the casts, links every roll call to its member list, and stays small", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = renderToStaticMarkup(
      (await BillPage({
        params: Promise.resolve({ state: AB, session: "119", id: "hr-1" }),
        searchParams: Promise.resolve({}),
      })) as React.ReactElement,
    );
    expect(page).toContain("A big bill");
    expect(page).not.toContain(MARK);
    // No member rows and no seat squares from the casts: the panels carry only the key's squares.
    expect(page).not.toContain('class="sq ');
    for (const id of voteIds) expect(page).toContain(`href="/votes/${id}#roll-call"`);
    // The tally and the party split still show, from the counts.
    expect(page).toContain('<div class="tally">230 to 200</div>');
    expect(page).toMatch(/<td class="dem">Democrats<\/td><td class="num">115<\/td><td class="num">100<\/td><td class="num">3<\/td>/);
    expect(page).toContain('Full roll call</a> <span class="note">(435)</span>');
    // The brief's target: well under 300 KB of HTML (production sent about 5,000 KB).
    expect(page.length).toBeLessThan(300_000);
  }, 60_000);
});

describe("the bill page's vote read", () => {
  it("returns counts by position and party, never a member's name", async () => {
    const c = await admin();
    try {
      const { votes, counts } = await billVoteCounts({ client: c }, billId);
      expect(votes).toHaveLength(ROLL_CALLS);
      for (const row of counts) expect(Object.keys(row).sort()).toEqual(["n", "party", "position", "voteId"]);
      // Two parties by three positions per roll call, at most.
      expect(counts.length).toBeLessThanOrEqual(ROLL_CALLS * 6);
      for (const id of voteIds) {
        const mine = counts.filter((r) => r.voteId === id);
        expect(mine.reduce((s, r) => s + r.n, 0)).toBe(SEATS);
        expect(mine.filter((r) => r.position === "aye").reduce((s, r) => s + r.n, 0)).toBe(230);
      }
      expect(CAST_COUNTS_SQL).not.toMatch(/name_raw|full_name|core\.people/);
      expect(CAST_COUNTS_SQL).toMatch(/group by/);
    } finally {
      await c.end();
    }
  });

  it("reads the reader's own legislators' casts alone", async () => {
    const c = await admin();
    try {
      const two = personIds.slice(0, 2);
      const casts = await memberCasts({ client: c }, billId, two);
      expect(casts).toHaveLength(2 * ROLL_CALLS);
      expect(new Set(casts.map((x) => x.personId))).toEqual(new Set(two));
      expect(await memberCasts({ client: c }, billId, [])).toEqual([]);
    } finally {
      await c.end();
    }
  });
});

describe("the vote panel", () => {
  const vote = {
    id: "v1",
    chamberId: "c",
    chamberName: "House",
    chamberSeats: 5,
    committeeName: null,
    votedOn: "2025-02-01",
    motion: "Final passage",
    motionKind: "passage",
    threshold: "majority_voting",
    recordKind: "roll_call",
    result: "pass" as const,
    reportedCounts: {},
    countsMatch: false,
    adapter: null,
    asOf: null,
  };

  it("draws the same tally and party split from counts as from the casts, and links instead of listing", () => {
    const casts = [
      { voteId: "v1", personId: null, name: "Moreno", position: "aye", party: "Democratic", district: "1" },
      { voteId: "v1", personId: null, name: "Lee", position: "aye", party: "Democratic", district: "2" },
      { voteId: "v1", personId: null, name: "Park", position: "nay", party: "Republican", district: "3" },
    ];
    const counts = [
      { voteId: "v1", position: "aye", party: "Democratic", n: 2 },
      { voteId: "v1", position: "nay", party: "Republican", n: 1 },
    ];
    const named = renderToStaticMarkup(<VotePanel vote={vote} casts={casts} />);
    const counted = renderToStaticMarkup(<VotePanel vote={vote} casts={counts} rollHref="/votes/v1#roll-call" />);
    const before = (s: string) => s.slice(0, s.indexOf('<details') < 0 ? s.indexOf('<p class="roll-link') : s.indexOf("<details"));
    expect(before(counted)).toBe(before(named));
    // The vote sums warning still shows where the counts do not add up (rule: vote sums).
    expect(counted).toContain('class="error"');
    expect(named).toContain("Moreno");
    expect(counted).not.toContain("Moreno");
    expect(counted).toContain('<a href="/votes/v1#roll-call">Full roll call</a>');
  });

  it("links a committee report to its signatures", () => {
    const html = renderToStaticMarkup(
      <VotePanel
        vote={{ ...vote, recordKind: "committee_report", countsMatch: null }}
        casts={[{ voteId: "v1", position: "do_pass", party: "Democratic", n: 4 }]}
        rollHref="/votes/v1"
      />,
    );
    expect(html).toContain("Committee report signatures: 4 do pass.");
    expect(html).toContain('<a href="/votes/v1">Committee signatures</a>');
  });
});
