// A person's voting record (decision 0039): one session's roll calls, newest first, filtered to
// Aye or Nay, Aye, Nay, Not voting, or Broke with party, and searched by bill number or title
// words. The sessions, the session figures, and the roll calls behind a party break come from
// ml.member_session_votes and ml.member_party_breaks, which kestrel_ml.members counts by the rules
// of core.vote_cast_flags (K-192, decision 0279); only roll calls count, so committee report
// signatures stay out (rule 9). A page walks the session's roll calls newest first and stops at
// its last row, so no read joins every cast.
import { billLabelSql } from "@/lib/data/billLabel";
import type { ClientBase } from "pg";
import { one } from "@/lib/page";
import { rowNumber, uuidCursor } from "@/lib/paging";
import { formatCount, plural } from "@/lib/format";
import { BILL_PATH, sourcesFor, type Source } from "@/lib/data/people";
import { billSearchSql } from "@/lib/data/public";
import { shortTitleMatch } from "@/lib/data/stemCollision";

export const VOTE_FILTERS = [
  { value: "all", label: "All" },
  { value: "voted", label: "Aye or Nay" },
  { value: "aye", label: "Aye" },
  { value: "nay", label: "Nay" },
  { value: "nv", label: "Not voting" },
  { value: "broke", label: "Broke with party" },
] as const;

export type VoteFilter = (typeof VOTE_FILTERS)[number]["value"];

/**
 * The voting record filter behind each member score (decision 0396): the roll calls the figure
 * counts. Missed votes are the roll calls the member did not vote on. Party unity is the share of
 * the member's Aye and Nay votes cast with their party's majority, so its votes are every Aye and
 * Nay (the record's "Broke with party" count is the part that lowers it). The voting spectrum
 * score is fitted to the member's Aye and Nay votes.
 */
export const SCORE_FILTERS = {
  missedVoteRate: "nv",
  partyUnity: "voted",
  idealPoint: "voted",
} as const satisfies Record<string, VoteFilter>;

/** Roll calls per page, as in the session vote grid (design spec section 4). */
export const RECORD_PAGE = 40;

export type VoteRecordQuery = {
  /** A session id, or null for the session of the latest roll call. */
  session: string | null;
  filter: VoteFilter;
  /** Search words from voteSearch, or "". */
  q: string;
  /** The keyset cursor: the last roll call on the page above. */
  before: string | null;
  /** The row number of the first roll call on the page; it only labels the pager. */
  start: number;
};

/** Search words: letters, digits, spaces, periods, apostrophes, and hyphens, at most 80 characters. */
export function voteSearch(raw: string | undefined): string {
  return (raw ?? "")
    .normalize("NFC")
    .replace(/[^\p{L}\p{M}\p{N}\s.'-]/gu, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 80)
    .trim();
}

export function parseVoteRecord(sp: Record<string, string | string[] | undefined>): VoteRecordQuery {
  const filter = VOTE_FILTERS.find((f) => f.value === one(sp.vote))?.value ?? "all";
  const before = uuidCursor(sp.votesBefore);
  return {
    session: uuidCursor(sp.vsession),
    filter,
    q: voteSearch(one(sp.vq)),
    before,
    start: before ? rowNumber(sp.votesN) : 1,
  };
}

export type VoteStats = { total: number; voted: number; aye: number; nay: number; missed: number; broke: number };

/**
 * The figures sentence in pieces. A piece with a filter is a number, and the page links it to the
 * roll calls behind it (AGENTS.md section 8).
 */
export function statsParts(s: VoteStats, sessionName: string): { text: string; filter?: VoteFilter }[] {
  return [
    { text: "Voted on " },
    { text: plural(s.voted, "roll call"), filter: s.voted > 0 ? "voted" : undefined },
    { text: ` in the ${sessionName}, missed ` },
    { text: s.missed === 0 ? "none" : formatCount(s.missed), filter: s.missed > 0 ? "nv" : undefined },
    { text: s.broke === 0 ? ", and never broke with party." : ", and broke with party on " },
    ...(s.broke === 0 ? [] : [{ text: formatCount(s.broke), filter: "broke" as const }, { text: "." }]),
  ];
}

/** "Voted on 412 roll calls in the 2027-28 session, missed 6, and broke with party on 18." */
export function statsSentence(s: VoteStats, sessionName: string): string {
  return statsParts(s, sessionName)
    .map((p) => p.text)
    .join("");
}

export type RecordSession = { id: string; name: string; rollCalls: number };

export type RecordRow = {
  voteId: string;
  votedOn: string;
  motion: string;
  motionKind: string;
  result: "pass" | "fail" | null;
  position: string;
  broke: boolean;
  partyMajority: string | null;
  billIdentifier: string | null;
  billTitle: string | null;
  billPath: string | null;
  chamberName: string;
  committeeName: string | null;
  aye: number;
  nay: number;
};

export type VoteRecord = {
  sessions: RecordSession[];
  session: RecordSession | null;
  /** The whole session, without the search. */
  stats: VoteStats;
  /** Each filter's count within the search. */
  counts: Record<VoteFilter, number>;
  rows: RecordRow[];
  more: boolean;
  /** The cursor for the next, older page, or null on the last page. */
  older: string | null;
  sources: Source[];
};

// Aye and paired aye count as aye, nay and paired nay as nay, and every other position as not
// voting, as in the vote page's roll call filter.
const SIDE = `case when f.position in ('aye', 'paired_aye') then 'aye'
                   when f.position in ('nay', 'paired_nay') then 'nay' else 'nv' end`;

const FILTER_SQL: Record<VoteFilter, string> = {
  all: "true",
  voted: `${SIDE} in ('aye', 'nay')`,
  aye: `${SIDE} = 'aye'`,
  nay: `${SIDE} = 'nay'`,
  nv: `${SIDE} = 'nv'`,
  broke: "pb.vote_id is not null",
};

// Keyset order, newest first: day, time and source order (none last), then id. A cursor that names
// no vote compares as null, so it gives an empty page.
const KEY = `(v.voted_on, coalesce(v.voted_at, '-infinity'::timestamptz), coalesce(v.day_seq, -1), v.id)`;

const EMPTY_STATS: VoteStats = { total: 0, voted: 0, aye: 0, nay: 0, missed: 0, broke: 0 };

export async function voteRecord(
  client: ClientBase,
  personId: string,
  query: Omit<VoteRecordQuery, "start">,
  limit = RECORD_PAGE,
): Promise<VoteRecord> {
  // The job's rows stand for the person only once it has counted every legislature the person
  // holds or held a seat in. Until then (the first hours after K-192 deployed, or a new
  // legislature) the record counts from core.vote_cast_flags on open, as it did before.
  const ready =
    (
      await client.query<{ ready: boolean }>(
        `select coalesce(bool_and(r.jurisdiction_id is not null), false) as ready
           from (select distinct c.jurisdiction_id
                   from core.person_roles pr join core.chambers c on c.id = pr.chamber_id
                  where pr.person_id = $1) pj
           left join ml.member_vote_refreshes r on r.jurisdiction_id = pj.jurisdiction_id`,
        [personId],
      )
    ).rows[0]?.ready ?? false;
  // Sessions the person cast a roll call vote in, the latest roll call first, with their figures.
  const counted = (
    await client.query<RecordSession & { aye: number; nay: number; notVoting: number; broke: number }>(
      ready
        ? `select s.id, s.name, m.roll_calls as "rollCalls", m.aye, m.nay, m.not_voting as "notVoting", m.broke
             from ml.member_session_votes m
             join core.sessions s on s.id = m.session_id
            where m.person_id = $1
            order by m.last_voted_on desc, s.id desc`
        : `select s.id, s.name, count(*)::int as "rollCalls",
                  count(*) filter (where f.position in ('aye', 'paired_aye'))::int as aye,
                  count(*) filter (where f.position in ('nay', 'paired_nay'))::int as nay,
                  count(*) filter (where f.position not in ('aye', 'paired_aye', 'nay', 'paired_nay'))::int as "notVoting",
                  count(*) filter (where f.broke_with_party)::int as broke
             from core.vote_cast_flags f
             join core.sessions s on s.id = f.session_id
            where f.person_id = $1
            group by s.id, s.name
            order by max(f.voted_on) desc, s.id desc`,
      [personId],
    )
  ).rows;
  const sessions: RecordSession[] = counted.map(({ id, name, rollCalls }) => ({ id, name, rollCalls }));
  const picked = counted.find((s) => s.id === query.session) ?? counted[0] ?? null;
  const empty = { all: 0, voted: 0, aye: 0, nay: 0, nv: 0, broke: 0 };
  if (!picked) return { sessions, session: null, stats: EMPTY_STATS, counts: empty, rows: [], more: false, older: null, sources: [] };
  const session: RecordSession = { id: picked.id, name: picked.name, rollCalls: picked.rollCalls };

  // f is the person's cast; b, j, and s are the bill, its jurisdiction, and its session, as
  // BILL_PATH and billSearchSql expect; pb is the cast's party break, if it is one.
  const joins = `from core.votes v
       join core.vote_casts f on f.vote_id = v.id and f.person_id = $1
       left join core.bills b on b.id = v.bill_id
       left join core.jurisdictions j on j.id = b.jurisdiction_id
       left join core.sessions s on s.id = b.session_id
       left join ${
         ready
           ? "ml.member_party_breaks pb on pb.person_id = $1 and pb.session_id = $2 and pb.vote_id = v.id"
           : `(select fl.vote_id from core.vote_cast_flags fl
                where fl.person_id = $1 and fl.session_id = $2 and fl.broke_with_party) pb on pb.vote_id = v.id`
       }`;
  const mine = "v.session_id = $2 and v.removed_at is null and v.record_kind = 'roll_call'";
  const count = async (search: string, params: unknown[]) =>
    (
      await client.query<Record<VoteFilter, number>>(
        `select count(*)::int as "all",
                count(*) filter (where ${FILTER_SQL.voted})::int as voted,
                count(*) filter (where ${FILTER_SQL.aye})::int as aye,
                count(*) filter (where ${FILTER_SQL.nay})::int as nay,
                count(*) filter (where ${FILTER_SQL.nv})::int as nv,
                count(*) filter (where ${FILTER_SQL.broke})::int as broke
           ${joins} where ${mine} and ${search}`,
        params,
      )
    ).rows[0] ?? empty;

  const stats: VoteStats = {
    total: picked.rollCalls,
    voted: picked.aye + picked.nay,
    aye: picked.aye,
    nay: picked.nay,
    missed: picked.notVoting,
    broke: picked.broke,
  };
  const whole: Record<VoteFilter, number> = {
    all: stats.total,
    voted: stats.voted,
    aye: stats.aye,
    nay: stats.nay,
    nv: stats.missed,
    broke: stats.broke,
  };
  const params: unknown[] = [personId, session.id];
  // The jurisdiction's abbreviation tells the bill-number matcher whether Washington prefixes apply.
  const abbr = !query.q
    ? null
    : (
      await client.query<{ abbr: string }>(
        "select j.abbr from core.sessions s join core.jurisdictions j on j.id = s.jurisdiction_id where s.id = $1",
        [session.id],
      )
    ).rows[0]?.abbr ?? null;
  // The record shows the short title when there is one, and the shared search vector leaves it
  // out, so a word that appears only in the short title matches here too.
  const qAt = params.length + 1;
  const shortQuery = `websearch_to_tsquery('english', $${qAt})`;
  const search = query.q
    ? `(${billSearchSql(query.q, abbr, params)}
        or ${shortTitleMatch("b", query.q, shortQuery)})`
    : "true";
  const counts = query.q ? await count(search, params) : whole;

  const rowParams = [...params];
  let after = "true";
  if (query.before) {
    rowParams.push(query.before);
    after = `${KEY} < (select cv.voted_on, coalesce(cv.voted_at, '-infinity'::timestamptz), coalesce(cv.day_seq, -1), cv.id
                          from core.votes cv where cv.id = $${rowParams.length}::uuid)`;
  }
  rowParams.push(limit + 1);
  // With no search and no filter, every key is a row, so the walk stops once the page is full:
  // the session's roll calls newest first (votes_session_roll_calls), each checked for the
  // person's cast (vote_casts_person). Reading all the person's casts first took 2.9 s for a New
  // York member with 15,525 casts, past the 2 s statement limit (K-470, decision 0523).
  const unfiltered = !query.q && query.filter === "all";
  // The page is chosen first, walking the session's roll calls newest first, and only its roll
  // calls are tallied: one grouped read of vote_casts by vote and party for the page's votes, which
  // gives both each vote's tally and each row's party majority for its own vote and party, as
  // core.vote_cast_flags reads it (one pass over the casts, K-325; it was a tally and a lookup per row).
  //
  // The session's roll calls the person has a cast in are found first, from two indexes alone:
  // votes_session_roll_calls (the day, time, source order, and id) and the person's cast on each
  // (vote_casts_person). Only then, newest first, are the votes, casts, and bills read, until
  // the page is full. Read in one step, the planner could start from every cast of the person's
  // career and read each one's vote and bill before sorting: seconds for a long-serving member on
  // production (K-430, decision 0500).
  const { rows } = await client.query<RecordRow & { adapter: string | null; jurisdictionId: string }>(
    `with keys as materialized (
       select v.id, v.voted_on, v.voted_at, v.day_seq
         from core.votes v
        where ${mine} and ${after}
          and exists (select from core.vote_casts f where f.vote_id = v.id and f.person_id = $1)
        order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
        ${unfiltered ? `limit $${rowParams.length}` : ""}
     ), page as materialized (
       select v.id as "voteId", v.voted_on as "votedOn", v.voted_at, v.day_seq, v.motion, v.motion_kind as "motionKind", v.result,
              f.position, f.party_at_vote,
              ${billLabelSql()} as "billIdentifier", coalesce(b.short_title, b.title) as "billTitle", ${BILL_PATH} as "billPath",
              v.chamber_id, v.committee_id, v.last_run_id, b.jurisdiction_id
         from (select * from keys order by voted_on desc, voted_at desc nulls last, day_seq desc nulls last, id desc) k
         ${joins.replace("from core.votes v", "join core.votes v on v.id = k.id")}
        where ${search} and ${FILTER_SQL[query.filter]}
        order by k.voted_on desc, k.voted_at desc nulls last, k.day_seq desc nulls last, k.id desc
        limit $${rowParams.length}
     ), by_party as (
       select x.vote_id, x.party_at_vote,
              count(*) filter (where x.position = 'aye')::int as aye,
              count(*) filter (where x.position = 'nay')::int as nay
         from core.vote_casts x
        where x.vote_id in (select "voteId" from page)
        group by x.vote_id, x.party_at_vote
     ), tally as (
       select vote_id, sum(aye)::int as aye, sum(nay)::int as nay from by_party group by vote_id
     )
     select p."voteId", p."votedOn", p.motion, p."motionKind", p.result, p.position,
            (p.position in ('aye', 'nay') and pm.majority is not null and p.position <> pm.majority) as broke,
            pm.majority as "partyMajority",
            p."billIdentifier", p."billTitle", p."billPath",
            ch.name as "chamberName", cm.name as "committeeName",
            coalesce(t.aye, 0) as aye, coalesce(t.nay, 0) as nay,
            (select run.adapter from ingest.runs run where run.id = p.last_run_id) as adapter,
            -- The legislature the row's source line names a run of: the bill's, else the chamber's (K-340).
            coalesce(p.jurisdiction_id, ch.jurisdiction_id) as "jurisdictionId"
       from page p
       join core.chambers ch on ch.id = p.chamber_id
       left join core.committees cm on cm.id = p.committee_id
       left join tally t on t.vote_id = p."voteId"
       left join lateral (
         select case when y.aye > y.nay then 'aye' when y.nay > y.aye then 'nay' end as majority
           from by_party y
          where y.vote_id = p."voteId" and y.party_at_vote = p.party_at_vote
            and p.party_at_vote !~* '^(independent|nonpartisan|no party)') pm on true
      order by p."votedOn" desc, p.voted_at desc nulls last, p.day_seq desc nulls last, p."voteId" desc`,
    rowParams,
  );
  const more = rows.length > limit;
  const page = rows.slice(0, limit);
  // Each adapter's newest run of the member's own legislature, never another state's (K-340).
  const sources = page.length
    ? await sourcesFor(
        client,
        page.map((r) => r.adapter),
        page.map((r) => r.jurisdictionId),
      )
    : [];
  return {
    sessions,
    session,
    stats,
    counts,
    rows: page.map(({ adapter, jurisdictionId, ...r }) => {
      void adapter;
      void jurisdictionId;
      return { ...r, broke: Boolean(r.broke) };
    }),
    more,
    older: more ? page[page.length - 1]!.voteId : null,
    sources,
  };
}
