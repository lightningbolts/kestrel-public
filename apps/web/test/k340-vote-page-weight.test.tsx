// K-340 (decision 0412): the vote page sends its committee seats as seat indexes per committee, not
// one row per seat; the roll call's name links never prefetch; "Other votes" names a committee
// vote's committee; and the voting record's source line cites the member's own legislature's run.
import type { Client } from "pg";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  useSearchParams: () => new URLSearchParams(),
}));
// Next's Link drops `prefetch` from its markup, so the stand-in writes it out.
vi.mock("next/link", () => ({
  default: ({ href, prefetch, children, ...rest }: { href: string; prefetch?: boolean | null; children: ReactNode }) => (
    <a href={href} data-prefetch={prefetch === false ? "false" : "default"} {...rest}>
      {children}
    </a>
  ),
}));

import { ChangedSidesTable, OtherVotes, parseVoteQuery } from "@/components/VoteDetail";
import { VoteViews, withCommittee } from "@/components/VoteViews";
import { committeeIndex, type CommitteeSeat } from "@/lib/seats";
import { otherVotes, voteHead, type RollRow, type VoteHead } from "@/lib/data/votePage";
import { parseVoteRecord, voteRecord } from "@/lib/data/voteRecord";
import { admin, tag, webClient } from "./fixtures";

const uuid = (n: number, block = "0000") => `0190a0b0-${block}-7000-8000-${String(n).padStart(12, "0")}`;

function seat(n: number): RollRow {
  return {
    key: `k${n}`,
    personId: uuid(n, "0001"),
    name: `M. Member${n}`,
    fullName: `Member ${n}`,
    title: "Sen.",
    party: n % 2 ? "Democratic" : "Republican",
    district: String(n),
    position: n % 3 ? "aye" : "nay",
    brokeWithParty: false,
    committeeKind: "policy",
    tenureYears: 2,
    termYears: 4,
    unity: null,
    onCommittee: null,
    chair: false,
    partyMajority: "aye",
    breaksThisSession: 0,
    state: null,
  };
}

const seats = Array.from({ length: 100 }, (_, i) => seat(i + 1));
// 50 committees of about 26 members each: about 1,300 committee seats, as on a Senate vote.
const committeeIds = Array.from({ length: 50 }, (_, i) => uuid(i + 1, "0c00"));
const rows: CommitteeSeat[] = committeeIds.flatMap((id, c) =>
  Array.from({ length: 26 }, (_, k) => ({
    committeeId: id,
    personId: seats[(c * 7 + k * 3) % 100]!.personId!,
    chair: k === 0,
  })),
);

const head = {
  id: uuid(1, "0f00"),
  chamberId: "us-upper",
  chamberName: "Senate",
  chamberSeats: 100,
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
  billIdentifier: "S 1",
  committeeId: null,
  sessionId: "s",
  memberTitle: "Senator",
  termYears: 6,
  needed: 51,
  casts: 100,
  aye: 67,
  nay: 33,
  notVoting: 0,
  timeZone: "America/New_York",
} as unknown as VoteHead;

describe("the vote page's committee seats", () => {
  it("sends about 1,300 committee seats of a 100-seat vote in under 15 KB", () => {
    expect(rows).toHaveLength(1300);
    const compact = committeeIndex(seats, rows);
    expect(JSON.stringify(rows).length).toBeGreaterThan(100_000);
    expect(JSON.stringify(compact).length).toBeLessThan(15_000);
  });

  it("highlights and rings the same members from indexes as from rows", () => {
    const compact = committeeIndex(seats, rows);
    for (const committee of [committeeIds[0]!, committeeIds[17]!]) {
      const fromRows = withCommittee(seats, rows, committee, null);
      const fromIndexes = withCommittee(seats, compact, committee, null);
      expect(fromIndexes).toEqual(fromRows);
      const members = new Set(rows.filter((r) => r.committeeId === committee).map((r) => r.personId));
      expect(fromIndexes.filter((s) => s.onCommittee).map((s) => s.personId).sort()).toEqual([...members].sort());
      expect(fromIndexes.filter((s) => s.chair)).toHaveLength(1);
    }
    // A committee vote rings its own chair with no committee picked.
    expect(withCommittee(seats, compact, null, committeeIds[3]!).filter((s) => s.chair)).toHaveLength(1);
    expect(withCommittee(seats, compact, null, null).every((s) => s.onCommittee === null && !s.chair)).toBe(true);
  });

  it("leaves out a seat holder who did not vote", () => {
    const stray: CommitteeSeat[] = [{ committeeId: committeeIds[0]!, personId: uuid(999, "0001"), chair: true }];
    expect(committeeIndex(seats, stray)).toEqual([]);
  });
});

describe("the roll call's name links", () => {
  it("never prefetch a member's page", () => {
    const committees = committeeIds.slice(0, 3).map((id, i) => ({ id, name: `Committee ${i}` }));
    const html = renderToStaticMarkup(
      <>
        <VoteViews
          head={head}
          seats={seats}
          tiles={[]}
          shapeMap={null}
          split={[]}
          committees={committees}
          memberships={committeeIndex(seats, rows)}
          initial={parseVoteQuery(() => null, committees)}
          tilesBase={null}
        />
        <ChangedSidesTable
          changed={{
            rollCalls: [{ id: uuid(2, "0f00"), votedOn: "2026-02-01", motion: "Second reading" }],
            members: [{ personId: uuid(1, "0001"), name: "Member 1", party: "Democratic", district: "1", positions: {} }],
          }}
        />
      </>,
    );
    const links = [...html.matchAll(/<a href="\/people\/[^"]*"[^>]*>/g)].map((m) => m[0]);
    expect(links.length).toBeGreaterThanOrEqual(101);
    expect(links.filter((a) => !a.includes('data-prefetch="false"'))).toEqual([]);
  });
});

describe("other votes on the bill", () => {
  it("names a committee vote's committee and a floor vote's chamber", () => {
    const html = renderToStaticMarkup(
      <OtherVotes
        others={[
          { id: uuid(3, "0f00"), votedOn: "2026-02-01", motion: "Do pass", chamberName: "Senate", committeeName: "Finance", aye: 5, nay: 2, recordKind: "roll_call" },
          { id: uuid(4, "0f00"), votedOn: "2026-02-02", motion: "Third reading", chamberName: "Senate", committeeName: null, aye: 30, nay: 19, recordKind: "roll_call" },
        ]}
      />,
    );
    expect(html).toContain("<td>Finance</td>");
    expect(html).toContain("<td>Senate</td>");
  });
});

describe("seeded reads", () => {
  const t = tag();
  const jids = { a: `ocd-jurisdiction/country:us/state:k340a-${t}/government`, b: `ocd-jurisdiction/country:us/state:k340b-${t}/government` };
  const chamber = `k340-${t}-upper`;
  const adapter = `k340-${t}`;
  let web: Client;
  let floorVote: string;
  let committeeVote: string;
  let personId: string;

  beforeAll(async () => {
    web = await webClient();
    const c = await admin();
    try {
      for (const [key, jid] of Object.entries(jids)) {
        await c.query(
          `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
           values ($1, 'state', $2, $3, 'America/Chicago', 'Test Legislature')`,
          [jid, `K340 ${key} ${t}`, `z${key}${t.slice(0, 5)}`],
        );
      }
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
         values ($1, $2, 'upper', 'Senate', 'Senator', 3)`,
        [chamber, jids.a],
      );
      const session = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '1903', '1903 session', 'regular', true, '1903-01-05') returning id`,
          [jids.a],
        )
      ).rows[0]!.id;
      // One adapter's runs in two states: this state's, then a newer one of another state.
      const run = async (jid: string, at: string) =>
        (
          await c.query<{ id: string }>(
            `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
             values ($1, $2, 'live', 'succeeded', $3::timestamptz - interval '5 minutes', $3, 'test') returning id`,
            [adapter, jid, at],
          )
        ).rows[0]!.id;
      const own = await run(jids.a, "2026-11-30 08:00Z");
      await run(jids.b, "2026-11-30 14:00Z");
      const bill = (
        await c.query<{ id: string }>(
          `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                   identifier, title, stage, content_hash, changed_at, last_run_id)
           values ($1, $2, $3, 'SB', 1, 'SB 1', 'A test bill', 'introduced', '\\x00', now(), $4) returning id`,
          [jids.a, session, chamber, own],
        )
      ).rows[0]!.id;
      const committee = (
        await c.query<{ id: string }>(
          `insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, 'Finance') returning id`,
          [jids.a, chamber],
        )
      ).rows[0]!.id;
      personId = (
        await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [
          `Pat Senator ${t}`,
        ])
      ).rows[0]!.id;
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Democratic', '1903-01-01')`,
        [personId, chamber],
      );
      const vote = async (key: string, day: string, committeeId: string | null) => {
        const id = (
          await c.query<{ id: string }>(
            `insert into core.votes (session_id, chamber_id, committee_id, bill_id, voted_on, motion, motion_kind, threshold,
                                     record_kind, result, source_key, last_run_id)
             values ($1, $2, $3, $4, $5, $6, 'passage', 'majority_voting', 'roll_call', 'pass', $7, $8) returning id`,
            [session, chamber, committeeId, bill, day, `Motion ${key}`, `k340-${t}-${key}`, own],
          )
        ).rows[0]!.id;
        await c.query(
          `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
           values ($1, $2, 'Senator', 'aye', 'Democratic', '1')`,
          [id, personId],
        );
        return id;
      };
      committeeVote = await vote("committee", "1903-02-01", committee);
      floorVote = await vote("floor", "1903-02-10", null);
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    await web?.end();
    const c = await admin();
    try {
      await c.query("delete from core.votes where chamber_id = $1", [chamber]);
      await c.query("delete from core.person_roles where chamber_id = $1", [chamber]);
      await c.query("delete from core.committees where chamber_id = $1", [chamber]);
      await c.query("delete from core.bills where origin_chamber_id = $1", [chamber]);
      await c.query("delete from core.people where full_name = $1", [`Pat Senator ${t}`]);
      await c.query("delete from ingest.runs where adapter = $1", [adapter]);
      await c.query("delete from core.sessions where jurisdiction_id = any($1::text[])", [Object.values(jids)]);
      await c.query("delete from core.chambers where id = $1", [chamber]);
      await c.query("delete from core.jurisdictions where id = any($1::text[])", [Object.values(jids)]);
    } finally {
      await c.end();
    }
  });

  it("names the committee of a committee vote among the bill's other votes", async () => {
    const h = (await voteHead({ client: web }, floorVote))!;
    const others = await otherVotes({ client: web }, h);
    expect(others).toEqual([expect.objectContaining({ id: committeeVote, committeeName: "Finance", chamberName: "Senate" })]);
    const back = await otherVotes({ client: web }, (await voteHead({ client: web }, committeeVote))!);
    expect(back).toEqual([expect.objectContaining({ id: floorVote, committeeName: null })]);
  });

  it("cites only the member's own state's run on the voting record", async () => {
    const r = await voteRecord(web, personId, parseVoteRecord({}));
    expect(r.rows).toHaveLength(2);
    expect(r.sources).toEqual([{ adapter, asOf: new Date("2026-11-30T08:00:00Z") }]);
  });
});
