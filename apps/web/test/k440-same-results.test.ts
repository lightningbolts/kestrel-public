// K-440 (decision 0498): the faster reads return what the reads they replace returned. Each case
// runs the statements as they were before K-440 (copied here) and the new code on one seeded
// legislature, and compares the results: the people directory (every status and sort, the party,
// chamber, committee, and search filters, every page), its legislature list, the members' vote
// grid on /reps (every page), and the bill list's chamber totals.
// The seed has members who switched party (roles that meet), left and came back, moved from the
// House to the Senate, hold a seat that ends later or starts later (a member-elect), share a name,
// have no stored activity row or no district, and parties written as words and as letters; and
// roll calls tied on a day (with and without a time), in committee, removed, a voice vote, in a
// newer session that holds only a committee vote, and in a second legislature.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { billLabelSql } from "@/lib/data/billLabel";
import { CHAMBER_KIND_SQL } from "@/lib/data/districts";
import { directoryPage, legislatures, type DirectoryQuery } from "@/lib/data/directory";
import { BILL_PATH, SINCE_SQL, sessionVoteGrid } from "@/lib/data/people";
import { countBills, listBills } from "@/lib/data/public";
import { seated, sitting } from "@/lib/data/roles";
import { CONGRESS } from "@/lib/congress";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
const J = `k440-${t}`;
const J2 = `k440-${t}-other`;
const ABBR = `x${t}`;
const LOWER = `k440-${t}-lower`;
const UPPER = `k440-${t}-upper`;
const JOINT = `k440-${t}-joint`;
const OTHER = `k440-${t}-other-lower`;

let c: Client;
let web: Client;
const people: string[] = [];
let committee = "";
const sessions: string[] = [];

// --- The statements as they were before K-440 -------------------------------------------------

const CONGRESS_SQL = `'${CONGRESS.replace(/'/g, "''")}'`;
const OLD_SITTING = `${sitting("r", "j.timezone")} and c.kind <> 'joint'
  and j.kind in ('federal', 'state', 'territory', 'district')`;
const OLD_LEGISLATURES = `select j.abbr, case when j.kind = 'federal' then ${CONGRESS_SQL} else j.name end as name,
            j.timezone as "timeZone", count(*)::int as members,
            array_agg(distinct case when c.kind = 'lower' then 'lower' else 'upper' end
                      order by case when c.kind = 'lower' then 'lower' else 'upper' end) as chambers,
            coalesce(jsonb_object_agg(c.kind, c.name) filter (where c.kind in ('lower', 'upper')), '{}')
              as "chamberNames"
       from core.person_roles r
       join core.chambers c on c.id = r.chamber_id
       join core.jurisdictions j on j.id = c.jurisdiction_id
      where ${OLD_SITTING}
      group by j.abbr, j.kind, j.name, j.timezone
      order by j.kind <> 'federal', 2`;

const DEM = `(r.party ~* '^dem' or lower(r.party) = 'd')`;
const REP = `(r.party ~* '^rep' or lower(r.party) = 'r')`;
const ORDERS: Record<DirectoryQuery["sort"], string> = {
  name: `m."sortName", m.name, m."roleId"`,
  district: `m.legislature, m.kind = 'upper' or m.kind = 'us-senate',
             regexp_replace(coalesce(m.district, ''), '[0-9].*$', ''),
             nullif(substring(m.district from '[0-9]+'), '')::int nulls last, m.district nulls last,
             m."seatLabel" nulls first, m."sortName", m."roleId"`,
  tenure: `m.since, m."sortName", m."roleId"`,
  sponsored: `m.sponsored desc nulls last, m."sortName", m."roleId"`,
  cosponsored: `m.cosponsored desc nulls last, m."sortName", m."roleId"`,
  activity: `m."lastActiveOn" desc nulls last, m."sortName", m."roleId"`,
};
const LISTED: Record<DirectoryQuery["status"], string> = {
  current: sitting("r", "j.timezone"),
  former: `r.end_date is not null and not a.current and a.listed_role_id = r.id`,
  all: "",
};
LISTED.all = `(${LISTED.current} or (${LISTED.former}))`;
const PUBLIC_CHAMBERS = `c.kind <> 'joint' and j.kind in ('federal', 'state', 'territory', 'district')`;
const ON_COMMITTEE = (param: string) => `exists (
  select 1 from core.committee_members cm
   where cm.person_id = r.person_id and cm.committee_id = any(${param}) and ${seated("cm")}
     and cm.session_id = (select s.id from core.committee_members cm2 join core.sessions s on s.id = cm2.session_id
                           where cm2.committee_id = cm.committee_id order by s.start_date desc nulls last, s.identifier desc limit 1))`;
const SEARCH = (param: string) => `not exists (
  select 1 from unnest(${param}::text[]) w(word)
   where not coalesce(case
     when w.word ~ '^[0-9]+[a-z]?$' then
       lower(d.code) = w.word
       or (w.word ~ '^[0-9]+$' and ltrim(substring(d.code from '[0-9]+'), '0') = ltrim(w.word, '0'))
     else
       p.full_name ilike '%' || w.word || '%'
       or d.name ilike '%' || w.word || '%'
       or exists (select 1 from core.committee_members cm join core.committees k on k.id = cm.committee_id
                   where cm.person_id = r.person_id and ${seated("cm")} and k.active
                     and k.name ilike '%' || w.word || '%')
   end, false))`;
const STORED_SINCE = `case when a.listed_role_id = r.id and a.service_since is not null then a.service_since else ${SINCE_SQL} end`;
const LEGISLATURE_NAME = `case when j.kind = 'federal' then ${CONGRESS_SQL} else j.name end`;

type Row = Record<string, unknown>;

/** The directory's count and one page as directoryPage read them before K-440. */
async function oldDirectory(f: DirectoryQuery, chamber: DirectoryQuery["chamber"], committees: string[], size: number) {
  const params: unknown[] = [];
  const where = [PUBLIC_CHAMBERS, LISTED[f.status]];
  if (f.leg.length > 0) {
    params.push(f.leg);
    where.push(`j.abbr = any($${params.length}::text[])`);
  }
  if (chamber === "lower") where.push("c.kind = 'lower'");
  if (chamber === "upper") where.push("c.kind in ('upper', 'unicameral')");
  if (f.party === "dem") where.push(DEM);
  if (f.party === "rep") where.push(REP);
  if (f.party === "ind") where.push(`not ${DEM} and not ${REP}`);
  if (committees.length > 0) {
    params.push(committees);
    where.push(ON_COMMITTEE(`$${params.length}::uuid[]`));
  }
  const words = f.q.split(" ").filter((w) => /[\p{L}\p{Nd}]/u.test(w));
  if (words.length > 0) {
    params.push(words);
    where.push(SEARCH(`$${params.length}`));
  }
  const from = `from core.person_roles r
       join core.people p on p.id = r.person_id
       join core.chambers c on c.id = r.chamber_id
       join core.jurisdictions j on j.id = c.jurisdiction_id
       left join core.districts d on d.id = r.district_id
       left join ml.member_activity a on a.person_id = r.person_id
      where ${where.join(" and ")}`;
  const total = (await web.query<{ n: number }>(`select count(*)::int as n ${from}`, params)).rows[0]?.n ?? 0;
  const pages = Math.max(1, Math.ceil(total / size));
  const page = Math.min(Math.max(1, f.page), pages);
  params.push(size, (page - 1) * size);
  const since = f.sort === "tenure" ? `${STORED_SINCE} as since,` : "";
  const { rows } = await web.query<Row>(
    `select m.*, ${f.sort === "tenure" ? "" : `${SINCE_SQL} as since,`}
            (select run.adapter from ingest.runs run where run.id = p.last_run_id) as adapter
       from (select m.* from (
         select r.id as "roleId", p.id as "personId", p.full_name as name, p.sort_name as "sortName", r.party,
                ${CHAMBER_KIND_SQL} as kind, c.name as "chamberName", j.abbr, j.timezone as "timeZone",
                j.id as "jurisdictionId",
                ${LEGISLATURE_NAME} as legislature,
                d.code as district, r.seat_label as "seatLabel", r.title, ${since}
                ${sitting("r", "j.timezone")} as current, r.end_date as "endDate",
                a.sponsored, a.cosponsored, a.last_active_on as "lastActiveOn", a.computed_at as "computedAt"
           ${from}) m
          order by ${ORDERS[f.sort]}
          limit $${params.length - 1} offset $${params.length}) m
       join core.person_roles r on r.id = m."roleId"
       join core.people p on p.id = r.person_id
      order by ${ORDERS[f.sort]}`,
    params,
  );
  return { total, page, pages, rows };
}

const OLD_GRID_FROM = `
       from core.votes v
      where v.removed_at is null and v.record_kind = 'roll_call' and v.committee_id is null
        and exists (select 1 from core.vote_casts c where c.vote_id = v.id and c.person_id = any($1::uuid[]))
        and v.session_id in (
          select distinct on (s2.jurisdiction_id) s2.id from core.sessions s2
           where s2.id in (select v2.session_id from core.vote_casts c2 join core.votes v2 on v2.id = c2.vote_id
                            where c2.person_id = any($1::uuid[]))
           order by s2.jurisdiction_id, s2.start_date desc nulls last, s2.identifier desc)`;
const GRID_KEY = `(v.voted_on, coalesce(v.voted_at, '-infinity'::timestamptz), coalesce(v.day_seq, -1), v.id)`;
const CURSOR_KEY = `(select cv.voted_on, coalesce(cv.voted_at, '-infinity'::timestamptz), coalesce(cv.day_seq, -1), cv.id from core.votes cv where cv.id = $2::uuid)`;

/** The vote grid's figures and one page as sessionVoteGrid read them before K-440. */
async function oldGrid(personIds: string[], before: string | null, limit: number) {
  const counts = (
    await web.query<{ total: number; skipped: number }>(
      `select count(*)::int as total,
              count(*) filter (where $2::uuid is not null and ${GRID_KEY} >= ${CURSOR_KEY})::int as skipped
       ${OLD_GRID_FROM}`,
      [personIds, before],
    )
  ).rows[0]!;
  if (counts.total === 0) return { ...counts, votes: [], casts: [], older: null };
  const { rows } = await web.query<Row & { casts: { personId: string; position: string }[] | null }>(
    `select p.id as "voteId", p.voted_on as "votedOn", p.motion,
            -- K-605 (F19) added the stored motion kind, result, and cast counts to each row.
            p.motion_kind as "motionKind", p.result,
            (select count(*)::int from core.vote_casts c where c.vote_id = p.id and c.position = 'aye') as aye,
            (select count(*)::int from core.vote_casts c where c.vote_id = p.id and c.position = 'nay') as nay,
            ${billLabelSql()} as "billIdentifier",
            ${BILL_PATH} as "billPath", p.chamber_id as "chamberId", ch.name as "chamberName",
            (select json_agg(json_build_object('personId', c.person_id, 'position', c.position))
               from core.vote_casts c where c.vote_id = p.id and c.person_id = any($1::uuid[])) as casts
       from (select v.* ${OLD_GRID_FROM}
               and ($2::uuid is null or ${GRID_KEY} < ${CURSOR_KEY})
             order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
             limit $3) p
       join core.chambers ch on ch.id = p.chamber_id
       left join core.bills b on b.id = p.bill_id
       left join core.jurisdictions j on j.id = b.jurisdiction_id
       left join core.sessions s on s.id = b.session_id
       left join ingest.runs run on run.id = p.last_run_id
      order by p.voted_on desc, p.voted_at desc nulls last, p.day_seq desc nulls last, p.id desc`,
    [personIds, before, limit + 1],
  );
  const page = rows.slice(0, limit);
  return {
    ...counts,
    votes: page.map(({ casts, ...v }) => {
      void casts;
      return v;
    }),
    casts: page.map((r) => [r.voteId, (r.casts ?? []).map((x) => [x.personId, x.position]).sort()]),
    older: rows.length > limit ? (page[page.length - 1]!.voteId as string) : null,
  };
}

// --- The seed ----------------------------------------------------------------------------------

beforeAll(async () => {
  c = await admin();
  web = await webClient();
  for (const [id, abbr] of [[J, ABBR], [J2, `y${t}`]]) {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'state', $1, $2, 'America/Los_Angeles', 'Test Legislature')`,
      [id, abbr],
    );
  }
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
     ($1, $4, 'lower', 'House', 'Representative', 30), ($2, $4, 'upper', 'Senate', 'Senator', 10),
     ($3, $4, 'joint', 'Joint', 'Member', null), ($5, $6, 'lower', 'House', 'Representative', 10)`,
    [LOWER, UPPER, JOINT, J, OTHER, J2],
  );
  for (const [jur, id, start] of [
    [J, "2025-2026", "2025-01-01"],
    [J, "2027-2028", "2027-01-01"],
    [J2, "2025-2026", "2025-01-01"],
  ] as const) {
    const r = await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)
       values ($1, $2, $2, 'biennium', true, $3::date, $3::date + interval '2 years' - interval '1 day') returning id`,
      [jur, id, start],
    );
    sessions.push(r.rows[0]!.id);
  }
  // Districts 1 to 9, 10, 1A, and AL in the House; the Senate's have no district.
  const districts: Record<string, string> = {};
  for (const code of ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "1A", "AL"]) {
    const r = await c.query<{ id: string }>(
      `insert into core.districts (chamber_id, plan_year, valid_from, code, name, geom, centroid)
       values ($1, 2022, '2022-01-01', $2, 'Lakeside ' || $2,
               st_multi(st_buffer(st_makepoint(-120, 45)::geometry, 0.1))::geography, st_makepoint(-120, 45)::geography)
       returning id`,
      [LOWER, code],
    );
    districts[code] = r.rows[0]!.id;
  }
  // Thirty people; two pairs share a name and sort name.
  const names = Array.from({ length: 30 }, (_, i) => (i === 7 || i === 8 ? "Pat Same" : i === 20 || i === 21 ? "Lee Twin" : `Member ${String.fromCharCode(65 + (i * 7) % 26)}${i}`));
  for (const name of names) {
    const r = await c.query<{ id: string }>(
      `insert into core.people (full_name, sort_name) values ($1, $2) returning id`,
      [`${name} ${t}`, `${name.split(" ").reverse().join(", ")} ${t}`],
    );
    people.push(r.rows[0]!.id);
  }
  const parties = ["Democratic", "Republican", "Independent", "D", "R", "Democrat"];
  const codes = Object.keys(districts);
  // Each person's roles: most sit in the House from 2019; some switched party (roles that meet),
  // came back after a gap, moved to the Senate, left in 2023 (former), sit until a later end, or
  // start next month (a member-elect, not yet sitting).
  for (let i = 0; i < people.length; i++) {
    const p = people[i]!;
    const party = parties[i % parties.length]!;
    const district = i % 9 === 4 ? null : districts[codes[i % codes.length]!]!;
    const role = (chamber: string, start: string, end: string | null, pty = party, d: string | null = district, seat: string | null = null) =>
      c.query(
        `insert into core.person_roles (person_id, chamber_id, district_id, party, start_date, end_date, seat_label)
         values ($1, $2, $3, $4, $5::date, $6::date, $7)`,
        [p, chamber, chamber === LOWER ? d : null, pty, start, end, seat],
      );
    if (i % 10 === 1) {
      await role(LOWER, "2015-01-01", "2019-01-01", "Democratic");
      await role(LOWER, "2019-01-01", null, "Republican");
    } else if (i % 10 === 2) {
      await role(LOWER, "2011-01-01", "2013-01-01");
      await role(LOWER, "2013-01-05", "2017-01-01");
      await role(LOWER, "2021-01-01", null);
    } else if (i % 10 === 3) {
      await role(LOWER, "2013-01-01", "2021-01-01");
      await role(UPPER, "2021-01-01", null);
    } else if (i % 10 === 4) {
      await role(LOWER, "2015-01-01", "2023-01-01");
    } else if (i % 10 === 5) {
      await role(UPPER, "2017-01-01", "2023-01-01");
      await role(LOWER, "2023-01-01", null, party, district, i % 4 === 1 ? "Position 1" : "Position 2");
    } else if (i % 10 === 6) {
      await role(LOWER, "2019-01-01", `${new Date().getUTCFullYear() + 1}-01-01`);
    } else if (i % 10 === 7) {
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)
         values ($1, $2, $3, $4, current_date + 30)`,
        [p, LOWER, district, party],
      );
    } else if (i % 10 === 8) {
      await role(UPPER, "2009-01-01", "2015-01-01");
      await role(LOWER, "2016-01-01", "2020-01-01");
    } else {
      await role(i < 15 ? LOWER : UPPER, `${2005 + (i % 5) * 4}-01-01`, null);
    }
    // A joint-chamber seat never lists.
    if (i % 6 === 0) {
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, $3, '2020-01-01')`,
        [p, JOINT, party],
      );
    }
  }
  // Stored activity, as kestrel_ml.members writes it, for all but every seventh person: the
  // listed seat is the current one, else the newest; counts with ties and nulls.
  await c.query(
    `insert into ml.member_activity (person_id, listed_role_id, current, sponsored, cosponsored, last_active_on,
                                     computed_at, service_since)
     select p.id, r.id, r.current, (n % 4) * 3, (n % 3) * 5,
            case when n % 5 = 0 then null else date '2026-06-01' - (n % 6)::int end, now(),
            case when n % 2 = 0 then r.start_date end
       from unnest($1::uuid[]) with ordinality u(id, n)
       join core.people p on p.id = u.id
       cross join lateral (
         select x.id, x.start_date, ${sitting("x", "'America/Los_Angeles'")} as current from core.person_roles x
          where x.person_id = p.id and x.chamber_id <> $2
          order by ${sitting("x", "'America/Los_Angeles'")} desc, x.start_date desc limit 1) r
      where n % 7 <> 0`,
    [people, JOINT],
  );
  committee = (
    await c.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name, active) values ($1, $2, 'Housing and Lakes', true) returning id`,
      [J, LOWER],
    )
  ).rows[0]!.id;
  await c.query(
    `insert into core.committee_members (committee_id, person_id, session_id, role)
     select $1, u.id, $2, case when n = 1 then 'chair' else 'member' end
       from unnest($3::uuid[]) with ordinality u(id, n) where n % 3 = 1`,
    [committee, sessions[0], people],
  );

  // Bills: twelve in each chamber, spread over the two sessions; one removed.
  for (let n = 0; n < 24; n++) {
    await c.query(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                               stage, introduced_on, last_action_on, content_hash, changed_at, removed_at)
       values ($1, $2, $3, $4, $5::int, $4 || ' ' || $5::int, 'A bill ' || $5::int, $6, '2025-02-01', '2026-02-01', '\\x00', now(), $7)`,
      [J, sessions[n % 2], n < 12 ? LOWER : UPPER, n < 12 ? "HB" : "SB", 1000 + n, n % 3 ? "introduced" : "enacted", n === 5 ? new Date() : null],
    );
  }

  // Roll calls: thirty House floor roll calls in 2025-2026, two on a day (every third with no
  // time), every seventh in committee, one removed, one a voice vote, every fourth on a bill; one
  // Senate roll call; in 2027-2028 only a committee roll call (still a session with a cast); and
  // eight in the other legislature.
  const bill = (await c.query<{ id: string }>(`select id from core.bills where jurisdiction_id = $1 limit 1`, [J])).rows[0]!.id;
  const vote = async (session: string, chamber: string, n: number, day: string, opts: { committee?: boolean; removed?: boolean; voice?: boolean } = {}) =>
    (
      await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, bill_id, committee_id, voted_on, voted_at, motion, motion_kind,
                                 direction, threshold, record_kind, result, source_key, removed_at)
         values ($1, $2, $3, $4, $5::date, case when $6 then null else $5::date + interval '9 hours' + $7 * interval '1 minute' end,
                 'Motion ' || $7, 'passage', 1, 'majority_elected', $8, 'pass', $9, $10) returning id`,
        [session, chamber, n % 4 === 0 ? bill : null, opts.committee ? committee : null, day, n % 3 === 0, n,
          opts.voice ? "voice" : "roll_call", `k440-${t}-${chamber}-${n}`, opts.removed ? new Date() : null],
      )
    ).rows[0]!.id;
  const cast = (v: string, p: string, position: string) =>
    c.query(`insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, $2, 'M', $3)`, [v, p, position]);
  for (let n = 0; n < 30; n++) {
    const day = new Date(Date.UTC(2025, 1, 1) + Math.floor(n / 2) * 20 * 86_400_000).toISOString().slice(0, 10);
    const v = await vote(sessions[0]!, LOWER, n, day, { committee: n % 7 === 3, removed: n === 11, voice: n === 13 });
    for (const [k, p] of people.slice(0, 6).entries()) {
      if ((n + k) % 5 === 4) continue;
      await cast(v, p, ["aye", "nay", "excused", "aye", "paired_nay"][(n + k) % 5]!);
    }
  }
  const senate = await vote(sessions[0]!, UPPER, 100, "2025-06-01");
  await cast(senate, people[3]!, "aye");
  const later = await vote(sessions[1]!, LOWER, 101, "2027-02-01", { committee: true });
  await cast(later, people[2]!, "nay");
  for (let n = 0; n < 8; n++) {
    const v = await vote(sessions[2]!, OTHER, 200 + n, `2025-0${1 + (n % 9)}-10`);
    await cast(v, people[4]!, n % 2 ? "aye" : "nay");
  }
});

afterAll(async () => {
  if (c) {
    await c.query(`delete from core.votes where source_key like $1`, [`k440-${t}-%`]);
    if (committee) await c.query(`delete from core.committee_members where committee_id = $1`, [committee]);
    await c.query(`delete from core.committees where jurisdiction_id = $1`, [J]);
    await c.query(`delete from ml.member_activity where person_id = any($1::uuid[])`, [people]);
    await c.query(`delete from core.person_roles where person_id = any($1::uuid[])`, [people]);
    await c.query(`delete from core.people where id = any($1::uuid[])`, [people]);
    await c.query(`delete from core.bills where jurisdiction_id = $1`, [J]);
    await c.query(`delete from core.districts where chamber_id = $1`, [LOWER]);
    await c.query(`delete from core.sessions where jurisdiction_id = any($1::text[])`, [[J, J2]]);
    await c.query(`delete from core.chambers where jurisdiction_id = any($1::text[])`, [[J, J2]]);
    await c.query(`delete from core.jurisdictions where id = any($1::text[])`, [[J, J2]]);
    await c.end();
  }
  await web?.end();
});

// --- The comparisons ---------------------------------------------------------------------------

const query = (f: Partial<DirectoryQuery>): DirectoryQuery => ({
  leg: [ABBR],
  chamber: "all",
  party: "all",
  status: "current",
  committee: [],
  sort: "name",
  q: "",
  page: 1,
  ...f,
});

/** The fields of a directory row both reads give, in one form. */
const rowOf = (r: Row) => ({
  roleId: r.roleId,
  personId: r.personId,
  name: r.name,
  party: r.party,
  kind: r.kind,
  chamberName: r.chamberName,
  abbr: r.abbr,
  legislature: r.legislature,
  timeZone: r.timeZone,
  district: r.district,
  seatLabel: r.seatLabel,
  title: r.title,
  since: r.since instanceof Date ? r.since.toISOString() : r.since,
  current: r.current,
  endDate: r.endDate instanceof Date ? r.endDate.toISOString() : r.endDate,
  sponsored: r.sponsored,
  cosponsored: r.cosponsored,
  lastActiveOn: r.lastActiveOn instanceof Date ? r.lastActiveOn.toISOString() : r.lastActiveOn,
});

describe("K-440 reads return what they returned before", () => {
  it("the legislature list (legislatures) matches the old read", async () => {
    const before = (await web.query<Row>(OLD_LEGISLATURES)).rows.filter((r) => r.abbr === ABBR);
    const after = (await legislatures(web)).filter((r) => r.abbr === ABBR);
    expect(before).toHaveLength(1);
    expect(after).toEqual(before);
  });

  it("every status and sort of the directory, every page, matches the old read", async () => {
    const all = await legislatures(web);
    let compared = 0;
    for (const status of ["current", "former", "all"] as const) {
      for (const sort of ["name", "district", "tenure", "sponsored", "cosponsored", "activity"] as const) {
        for (let page = 1; page <= 6; page++) {
          const f = query({ status, sort, page });
          const old = await oldDirectory(f, "all", [], 4);
          const now = await directoryPage(web, f, 4, all);
          expect(now.total).toBe(old.total);
          expect(now.page).toBe(old.page);
          expect(now.rows.map(rowOf)).toEqual(old.rows.map(rowOf));
          compared += old.rows.length;
          if (page >= old.pages) break;
        }
      }
    }
    expect(compared).toBeGreaterThan(300);
  });

  it("the party, chamber, committee, and search filters match the old read", async () => {
    const all = await legislatures(web);
    const cases: Partial<DirectoryQuery>[] = [
      { party: "dem" },
      { party: "rep", status: "all", sort: "district" },
      { party: "ind", status: "all" },
      { chamber: "lower", sort: "tenure" },
      { chamber: "upper", status: "former" },
      { committee: [committee], sort: "district" },
      { q: "member", status: "all" },
      { q: "lakeside 1", sort: "district" },
      { q: "1a", status: "all" },
      { q: "housing", sort: "activity" },
      { q: "pat", status: "all", sort: "tenure" },
      { q: "nobody" },
      { leg: [] , q: `${t}`, status: "all", sort: "district" },
    ];
    let rows = 0;
    for (const f of cases) {
      for (let page = 1; page <= 4; page++) {
        const q = query({ ...f, page });
        const chamber = q.chamber;
        const old = await oldDirectory(q, chamber, q.committee, 5);
        const now = await directoryPage(web, q, 5, all);
        expect({ f, total: now.total }).toEqual({ f, total: old.total });
        expect(now.rows.map(rowOf)).toEqual(old.rows.map(rowOf));
        rows += old.rows.length;
        if (page >= old.pages) break;
      }
    }
    expect(rows).toBeGreaterThan(60);
  });

  it("the members' vote grid (sessionVoteGrid), every page, matches the old read", async () => {
    const sets = [
      people.slice(0, 3),
      [people[2]!],
      [people[3]!, people[4]!],
      [people[4]!],
      people.slice(10, 12),
    ];
    let votes = 0;
    for (const ids of sets) {
      let before: string | null = null;
      for (let i = 0; i < 10; i++) {
        const old = await oldGrid(ids, before, 7);
        const now = await sessionVoteGrid(web, ids, { before, limit: 7 });
        expect(now.total).toBe(old.total);
        expect(now.skipped).toBe(old.skipped);
        expect(now.votes).toEqual(old.votes);
        expect([...now.casts].map(([id, m]) => [id, [...m].sort()])).toEqual(old.casts);
        expect(now.older).toBe(old.older);
        votes += now.votes.length;
        if (!now.older) break;
        before = now.older;
      }
    }
    // A cursor that names no vote gives an empty page in both.
    const none = await sessionVoteGrid(web, [people[0]!], { before: "00000000-0000-7000-8000-000000000000", limit: 7 });
    const oldNone = await oldGrid([people[0]!], "00000000-0000-7000-8000-000000000000", 7);
    expect(none.votes).toEqual(oldNone.votes);
    expect(none.total).toBe(oldNone.total);
    expect(votes).toBeGreaterThan(30);
  });

  it("a bill list's chamber totals count the bills a direct count finds", async () => {
    const direct = async (where: string, params: unknown[]) =>
      (await c.query<{ n: number }>(`select count(*)::int as n from core.bills b where b.removed_at is null and ${where}`, params)).rows[0]!.n;
    expect(await countBills(web, { abbrs: [ABBR], chamber: "lower" })).toBe(
      await direct("b.jurisdiction_id = $1 and b.origin_chamber_id = $2", [J, LOWER]),
    );
    expect(await countBills(web, { abbrs: [ABBR], chamber: "upper", session: "2025-2026" })).toBe(
      await direct("b.session_id = $1 and b.origin_chamber_id = $2", [sessions[0], UPPER]),
    );
    expect(await countBills(web, { abbrs: [ABBR], chamber: "lower", stages: ["enacted"] })).toBe(
      await direct("b.jurisdiction_id = $1 and b.origin_chamber_id = $2 and b.stage = 'enacted'", [J, LOWER]),
    );
    const rows = await listBills(web, { abbrs: [ABBR], chamber: "lower", limit: 50 });
    expect(rows.map((r) => r.identifier).sort()).toEqual(
      Array.from({ length: 12 }, (_, n) => `HB ${1000 + n}`).filter((x) => x !== "HB 1005").sort(),
    );
    const def = (
      await c.query<{ def: string }>("select indexdef as def from pg_indexes where schemaname = 'core' and indexname = 'bills_chamber_session'")
    ).rows[0]?.def;
    expect(def).toMatch(/ON core\.bills USING btree \(origin_chamber_id, session_id, jurisdiction_id\) WHERE \(removed_at IS NULL\)/);
  });
});
