// K-430 (decision 0500): the faster reads return what the reads they replace returned. Each case
// runs the statement as it was before K-430 (copied here) and the new code on one seeded
// legislature, and compares the rows: source times, members' recent votes, members who changed
// sides, "who could offer it", the vote record page, and the MCP bill search's source times.
// The seed has ties on a day (with and without a time), committee, voice, and removed roll calls,
// a party switch, a former member, a member with no role in the chamber (no stored party), a joint
// chamber, and runs of several adapters for this legislature, another, and none.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { billLabelSql } from "@/lib/data/billLabel";
import { whoCouldOffer } from "@/lib/data/drafts";
import { formatCount, plural } from "@/lib/format";
import { BILL_PATH, recentVotes } from "@/lib/data/people";
import { billSearchSql, runAsOfSql } from "@/lib/data/public";
import { changedSides, type VoteHead } from "@/lib/data/votePage";
import { voteRecord, type VoteFilter } from "@/lib/data/voteRecord";
import { TOOL_BY_NAME, type ToolContext } from "@/lib/mcp/tools";
import type { WorkspaceTx } from "@/lib/db";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
const J = `k430-${t}`;
const J2 = `k430-${t}-other`;
const ABBR = `u${t}`;
const LOWER = `k430-${t}-lower`;
const UPPER = `k430-${t}-upper`;
const JOINT = `k430-${t}-joint`;
const ADAPTERS = { a: `k430t-${t}-a`, b: `k430t-${t}-b`, c: `k430t-${t}-c` };

let c: Client;
let web: Client;
const people: string[] = [];
let bills: { id: string; identifier: string }[] = [];
const runIds: number[] = [];

// --- The statements as they were before K-430 -------------------------------------------------

const OLD_AS_OF = (adapter: string, jurisdiction: string) =>
  `(select max(x.finished_at) from ingest.runs x where x.adapter = ${adapter} and x.status = 'succeeded' and (x.jurisdiction_id = ${jurisdiction} or x.jurisdiction_id is null))`;

const OLD_TOOLS_AS_OF = (alias: string) =>
  `(select max(x.finished_at) from ingest.runs r join ingest.runs x on x.adapter = r.adapter
     where r.id = ${alias}.last_run_id and x.status = 'succeeded'
       and (x.jurisdiction_id = r.jurisdiction_id or x.jurisdiction_id is null))`;

const OLD_RECENT_VOTES = `with picked as materialized (
       select pc.person_id, v.*
         from (select distinct r.person_id, ch.id as chamber_id
                 from core.person_roles r
                 join core.chambers rc on rc.id = r.chamber_id
                 join core.chambers ch on ch.id = rc.id
                                       or (ch.jurisdiction_id = rc.jurisdiction_id and ch.kind = 'joint')
                where r.person_id = any($1::uuid[])) pc
        cross join lateral (
          select v.id, v.voted_on, v.voted_at, v.day_seq, v.motion, v.result, v.bill_id, v.last_run_id, c.position
            from core.votes v
            join core.vote_casts c on c.vote_id = v.id and c.person_id = pc.person_id
           where v.chamber_id = pc.chamber_id and v.removed_at is null and v.record_kind = 'roll_call'
           order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
           limit $2) v
     ), ranked as (
       select p.*, row_number() over (partition by p.person_id order by p.voted_on desc, p.voted_at desc nulls last, p.day_seq desc nulls last, p.id desc) as n
         from picked p
     )
     select v.person_id as "personId", v.id as "voteId", v.voted_on as "votedOn", v.motion,
            v.position, b.id as "billId", ${billLabelSql()} as "billIdentifier", ${BILL_PATH} as "billPath",
            v.result, run.adapter
       from ranked v
       left join ingest.runs run on run.id = v.last_run_id
       left join core.bills b on b.id = v.bill_id
       left join core.jurisdictions j on j.id = b.jurisdiction_id
       left join core.sessions s on s.id = b.session_id
      where v.n <= $2
      order by "personId", v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc`;

const OLD_CHANGED_SIDES = `select s.person_id as "personId", p.full_name as name,
              (select f.party_at_vote from core.vote_cast_flags f
                where f.person_id = s.person_id and f.bill_id = s.bill_id order by f.voted_on desc limit 1) as party,
              (select f.district_at_vote from core.vote_cast_flags f
                where f.person_id = s.person_id and f.bill_id = s.bill_id order by f.voted_on desc limit 1) as district
         from core.vote_changed_sides s join core.people p on p.id = s.person_id
        where s.bill_id = $1 and s.chamber_id = $2
        order by p.sort_name`;

const OLD_WHO_SWITCHED = `select s.person_id as id, p.full_name as name,
              (select f.party_at_vote from core.vote_cast_flags f
                where f.person_id = s.person_id and f.bill_id = s.bill_id order by f.voted_on desc limit 1) as party,
              (select f.district_at_vote from core.vote_cast_flags f
                where f.person_id = s.person_id and f.bill_id = s.bill_id order by f.voted_on desc limit 1) as district,
              (select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id
                where c.person_id = s.person_id and v.bill_id = s.bill_id and v.record_kind = 'roll_call'
                  and v.removed_at is null and c.position = 'aye')::int as ayes,
              (select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id
                where c.person_id = s.person_id and v.bill_id = s.bill_id and v.record_kind = 'roll_call'
                  and v.removed_at is null and c.position = 'nay')::int as nays
         from core.vote_changed_sides s join core.people p on p.id = s.person_id
        where s.bill_id = $1
        group by s.person_id, s.bill_id, p.full_name, p.sort_name
        order by p.sort_name
        limit 8`;

// The vote record page's rows before K-430: the page picked from the person's casts in one step
// (voteRecord.ts, ready = false: no ml rows in this seed).
const SIDE = `case when f.position in ('aye', 'paired_aye') then 'aye'
                   when f.position in ('nay', 'paired_nay') then 'nay' else 'nv' end`;
const OLD_FILTER: Record<VoteFilter, string> = {
  all: "true",
  voted: `${SIDE} in ('aye', 'nay')`,
  aye: `${SIDE} = 'aye'`,
  nay: `${SIDE} = 'nay'`,
  nv: `${SIDE} = 'nv'`,
  broke: "pb.vote_id is not null",
};
const KEY = `(v.voted_on, coalesce(v.voted_at, '-infinity'::timestamptz), coalesce(v.day_seq, -1), v.id)`;
async function oldRecordIds(personId: string, sessionId: string, filter: VoteFilter, q: string, before: string | null, limit: number) {
  const params: unknown[] = [personId, sessionId];
  const qAt = params.length + 1;
  const search = q
    ? `(${billSearchSql(q, ABBR, params)}
        or to_tsvector('english', coalesce(b.short_title, '')) @@ websearch_to_tsquery('english', $${qAt}))`
    : "true";
  let after = "true";
  if (before) {
    params.push(before);
    after = `${KEY} < (select cv.voted_on, coalesce(cv.voted_at, '-infinity'::timestamptz), coalesce(cv.day_seq, -1), cv.id
                          from core.votes cv where cv.id = $${params.length}::uuid)`;
  }
  params.push(limit + 1);
  const { rows } = await web.query<{ id: string }>(
    `select v.id
       from core.votes v
       join core.vote_casts f on f.vote_id = v.id and f.person_id = $1
       left join core.bills b on b.id = v.bill_id
       left join core.jurisdictions j on j.id = b.jurisdiction_id
       left join core.sessions s on s.id = b.session_id
       left join (select fl.vote_id from core.vote_cast_flags fl
                   where fl.person_id = $1 and fl.session_id = $2 and fl.broke_with_party) pb on pb.vote_id = v.id
      where v.session_id = $2 and v.removed_at is null and v.record_kind = 'roll_call'
        and ${search} and ${OLD_FILTER[filter]} and ${after}
      order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
      limit $${params.length}`,
    params,
  );
  return rows.map((r) => r.id);
}

// --- The seed ----------------------------------------------------------------------------------

beforeAll(async () => {
  c = await admin();
  web = await webClient();
  for (const [id, abbr] of [[J, ABBR], [J2, `v${t}`]]) {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'city', $1, $2, 'America/Los_Angeles', 'Test Legislature')`,
      [id, abbr],
    );
  }
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
     ($1, $4, 'lower', 'House', 'Representative', 5), ($2, $4, 'upper', 'Senate', 'Senator', 3),
     ($3, $4, 'joint', 'Joint', 'Member', null)`,
    [LOWER, UPPER, JOINT, J],
  );
  const sessions = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date) values
       ($1, '2025-2026', '2025-26', 'biennium', true, '2025-01-01', '2026-12-31'),
       ($1, '2027-2028', '2027-28', 'biennium', true, '2027-01-01', '2028-12-31') returning id`,
      [J],
    )
  ).rows.map((r) => r.id);
  const committee = (
    await c.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, 'Housing') returning id`,
      [J, LOWER],
    )
  ).rows[0]!.id;
  // Runs: adapter a for this legislature (two succeeded, a newer failed one, one still running),
  // for none, and for another legislature; b only for none; c only for another legislature.
  const runs: [string, string | null, string, string | null][] = [
    [ADAPTERS.a, J, "succeeded", "2027-03-01T10:00Z"],
    [ADAPTERS.a, null, "succeeded", "2027-03-02T10:00Z"],
    [ADAPTERS.a, J, "succeeded", "2027-03-03T10:00Z"],
    [ADAPTERS.a, J2, "succeeded", "2027-03-04T10:00Z"],
    [ADAPTERS.a, J, "failed", "2027-03-05T10:00Z"],
    [ADAPTERS.a, J, "running", null],
    [ADAPTERS.b, null, "succeeded", "2027-02-01T10:00Z"],
    [ADAPTERS.b, J2, "failed", "2027-02-02T10:00Z"],
    [ADAPTERS.c, J2, "succeeded", "2027-01-01T10:00Z"],
    [ADAPTERS.c, J, "failed", "2027-01-02T10:00Z"],
  ];
  for (const [adapter, jurisdiction, status, finished] of runs) {
    const r = await c.query<{ id: number }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
       values ($1, $2, 'live', $3, coalesce($4::timestamptz, now()) - interval '1 minute', $4, 'k430') returning id`,
      [adapter, jurisdiction, status, finished],
    );
    runIds.push(Number(r.rows[0]!.id));
  }
  bills = [];
  for (const [i, session, title] of [
    [1, sessions[0], "Concerning water rights"],
    [2, sessions[1], "Concerning school levies"],
    [3, sessions[1], "Concerning tenant protections"],
  ] as const) {
    const r = await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                               stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
       values ($1, $2, $3, 'HB', $4, $5, $6, 'passed_origin', '2025-02-01', '2027-02-01', '\\x00', now(), $7) returning id`,
      [J, session, LOWER, i, `HB ${i}`, `${title} marker${t}`, runIds[(i * 3) % runIds.length]],
    );
    bills.push({ id: r.rows[0]!.id, identifier: `HB ${i}` });
  }
  for (let i = 0; i < 6; i++) {
    const r = await c.query<{ id: string }>(
      `insert into core.people (full_name, sort_name) values ($1, $2) returning id`,
      [`Member ${i} ${t}`, `k430 ${t} ${i}`],
    );
    people.push(r.rows[0]!.id);
  }
  // P0 current since 2025; P1 former (to 2027); P2 switched party in mid-2026; P3 from 2027;
  // P4 holds no seat in the House (its casts there keep no party); P5 in the Senate.
  await c.query(
    `insert into core.person_roles (person_id, chamber_id, party, start_date, end_date) values
     ($1, $7, 'Democratic', '2025-01-01', null), ($2, $7, 'Republican', '2025-01-01', '2027-01-01'),
     ($3, $7, 'Democratic', '2025-01-01', '2026-06-01'), ($3, $7, 'Republican', '2026-06-01', null),
     ($4, $7, 'Republican', '2027-01-01', null), ($5, $8, 'Independent', '2025-01-01', null),
     ($6, $8, 'Democratic', '2025-01-01', null)`,
    [...people, LOWER, UPPER],
  );
  // Forty House roll calls, two on each day (one with no time for every third), every seventh in
  // committee, one removed, one a voice vote; every third on a bill, its direction alternating.
  const positions = ["aye", "nay", "aye", "excused", "paired_aye", "nay", "paired_nay"];
  for (let n = 0; n < 40; n++) {
    const day = new Date(Date.UTC(2025, 1, 1) + Math.floor(n / 2) * 40 * 86_400_000).toISOString().slice(0, 10);
    const session = day < "2027-01-01" ? sessions[0] : sessions[1];
    const onBill = n % 3 === 0 ? (day < "2027-01-01" ? bills[0]!.id : bills[1]!.id) : null;
    const v = await c.query<{ id: string }>(
      `insert into core.votes (session_id, chamber_id, bill_id, committee_id, voted_on, voted_at, motion, motion_kind,
                               direction, threshold, record_kind, result, source_key, removed_at, last_run_id)
       values ($1, $2, $3, $4, $5::date, case when $6 then null else $5::date + interval '9 hours' + $7 * interval '1 minute' end,
               'Motion ' || $7, 'passage', $8, 'majority_elected', $9, 'pass', $10, $11, $12) returning id`,
      [
        session, LOWER, onBill, n % 7 === 3 ? committee : null, day, n % 3 === 0, n,
        onBill ? (n % 2 === 0 ? 1 : -1) : null, n === 13 ? "voice" : "roll_call", `k430-${t}-${n}`,
        n === 11 ? new Date() : null, runIds[n % runIds.length],
      ],
    );
    const seated = [0, 2, 4].concat(day < "2027-01-01" ? [1] : [3]);
    for (const p of seated) {
      if (p === 4 && n % 2 === 1) continue;
      await c.query(
        `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
         values ($1, $2, $3, $4, $5, $6)`,
        [v.rows[0]!.id, people[p], `M${p}`, positions[(n * 3 + p * 5) % positions.length], p === 2 && n % 4 === 0 ? "Independent" : null,
          n % 5 === 0 ? String(10 + p) : null],
      );
    }
  }
  for (let n = 0; n < 6; n++) {
    const chamber = n < 3 ? JOINT : UPPER;
    const v = await c.query<{ id: string }>(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, direction, threshold,
                               record_kind, result, source_key, last_run_id)
       values ($1, $2, $3, $4, 'Joint ' || $5, 'passage', 1, 'majority_elected', 'roll_call', 'pass', $6, $7) returning id`,
      [sessions[1], chamber, n % 2 ? bills[2]!.id : null, `2027-0${n + 1}-15`, n, `k430-${t}-j${n}`, runIds[n]],
    );
    for (const p of chamber === JOINT ? [0, 5] : [5]) {
      await c.query(
        `insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, $2, 'J', $3)`,
        [v.rows[0]!.id, people[p], n % 2 ? "aye" : "nay"],
      );
    }
  }
});

afterAll(async () => {
  if (c) {
    await c.query(`delete from core.votes where source_key like $1`, [`k430-${t}-%`]);
    await c.query(`delete from core.person_roles where person_id = any($1::uuid[])`, [people]);
    await c.query(`delete from core.people where id = any($1::uuid[])`, [people]);
    await c.query(`delete from core.bills where jurisdiction_id = $1`, [J]);
    await c.query(`delete from core.committees where jurisdiction_id = $1`, [J]);
    await c.query(`delete from core.sessions where jurisdiction_id = $1`, [J]);
    await c.query(`delete from core.chambers where jurisdiction_id = $1`, [J]);
    await c.query(`delete from core.jurisdictions where id = any($1::text[])`, [[J, J2]]);
    await c.query(`delete from ingest.runs where adapter like $1`, [`k430t-${t}-%`]);
    await c.end();
  }
  await web?.end();
});

// --- The comparisons ---------------------------------------------------------------------------

describe("K-430 reads return what they returned before", () => {
  it("a row's source time (runAsOfSql) matches the old read for every adapter and legislature", async () => {
    const adapters = [ADAPTERS.a, ADAPTERS.b, ADAPTERS.c, `k430t-${t}-none`, null];
    const jurisdictions = [J, J2, null, "nowhere"];
    let nonNull = 0;
    for (const a of adapters) {
      for (const j of jurisdictions) {
        const { rows } = await web.query<{ old: Date | null; now: Date | null }>(
          `select ${OLD_AS_OF("$1::text", "$2::text")} as old, ${runAsOfSql("$1::text", "$2::text")} as now`,
          [a, j],
        );
        expect(rows[0]!.now, `${a} ${j}`).toEqual(rows[0]!.old);
        if (rows[0]!.old) nonNull++;
      }
    }
    expect(nonNull).toBeGreaterThan(5);
  });

  it("the MCP bill search gives each bill the source time it gave before", async () => {
    const ctx: ToolContext = {
      userId: "00000000-0000-0000-0000-000000000000",
      tier: "public",
      origin: "https://kestrel.test",
      shared: (_key, read) => read(web),
      cached: null,
    };
    const out = (await TOOL_BY_NAME.get("search_bills")!.run(ctx, { query: `marker${t}`, limit: 25 })) as unknown as {
      bills: { bill_id: string; as_of: string }[];
    };
    expect(out.bills).toHaveLength(3);
    const { rows } = await web.query<{ id: string; asOf: Date }>(
      `select b.id, coalesce(${OLD_TOOLS_AS_OF("b")}, b.changed_at) as "asOf" from core.bills b where b.jurisdiction_id = $1`,
      [J],
    );
    const old = new Map(rows.map((r) => [r.id, r.asOf.toISOString()]));
    for (const b of out.bills) expect(b.as_of).toBe(old.get(b.bill_id));
  });

  it("members' recent votes match the old read, alone and together", async () => {
    const sets = [...people.map((p) => [p]), people, people.slice(0, 3)];
    for (const ids of sets) {
      for (const per of [1, 3, 15]) {
        const old = (await web.query(OLD_RECENT_VOTES, [ids, per])).rows;
        const now = await recentVotes(web, ids, per);
        expect(now).toEqual(old);
      }
    }
    expect((await recentVotes(web, [people[0]!], 15)).length).toBe(15);
  });

  it("members who changed sides match the old read", async () => {
    let found = 0;
    for (const b of bills) {
      for (const chamber of [LOWER, JOINT, UPPER]) {
        const old = (await web.query(OLD_CHANGED_SIDES, [b.id, chamber])).rows;
        const now = await changedSides({ client: web } as unknown as WorkspaceTx, { billId: b.id, chamberId: chamber } as VoteHead);
        expect(now.members.map(({ positions, ...m }) => (void positions, m))).toEqual(old);
        found += old.length;
      }
    }
    expect(found).toBeGreaterThan(2);
  });

  it("who could offer an amendment matches the old read", async () => {
    let found = 0;
    for (const b of bills) {
      const old = (
        await web.query<{ id: string; name: string; party: string | null; district: string | null; ayes: number; nays: number }>(
          OLD_WHO_SWITCHED,
          [b.id],
        )
      ).rows.map(({ ayes, nays, ...m }) => ({ ...m, reason: `Voted Aye on ${plural(ayes, "roll call")}, Nay on ${formatCount(nays)}` }));
      const now = await whoCouldOffer({ client: web } as unknown as WorkspaceTx, b.id);
      expect(now).toEqual(old);
      found += old.length;
    }
    expect(found).toBeGreaterThan(2);
  });

  // Hundreds of reads, old and new, for every member, filter and page: it took over vitest's 5 s
  // default on a loaded CI host (PR 531, 2026-12-03). The time limit is not what this test checks.
  it("the vote record page lists the rows the old read listed, for every filter, search, and page", async () => {
    const filters: VoteFilter[] = ["all", "voted", "aye", "nay", "nv", "broke"];
    let rows = 0;
    for (const person of people) {
      const first = await voteRecord(web, person, { session: null, filter: "all", q: "", before: null }, 4);
      for (const s of first.sessions) {
        for (const filter of filters) {
          for (const q of ["", "water", "levies"]) {
            let before: string | null = null;
            for (let page = 0; page < 6; page++) {
              const now = await voteRecord(web, person, { session: s.id, filter, q, before }, 4);
              const old = await oldRecordIds(person, s.id, filter, q, before, 4);
              expect(now.rows.map((r) => r.voteId)).toEqual(old.slice(0, 4));
              expect(now.more).toBe(old.length > 4);
              rows += now.rows.length;
              if (!now.older) break;
              before = now.older;
            }
          }
        }
      }
    }
    expect(rows).toBeGreaterThan(100);
  }, 30_000);
});
