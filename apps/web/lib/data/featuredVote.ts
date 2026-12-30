// The home page's featured vote (design spec section 1, "Home") and its mixed national vote list
// (audit 2026-12-06, findings 22). Both read core.votes and its casts through the indexes the vote
// lists already use: votes_floor_roll_calls per chamber, vote_casts_vote per vote. Nothing here
// sorts the whole votes table or scans a chamber's casts, so the home page opens on an index read
// (AGENTS.md rule 25).
import type { ClientBase } from "pg";
import { billLabelSql } from "@/lib/data/billLabel";
import { BILL_PATH_SQL, FLOOR_ROLL_CALL_SQL, runAsOfSql } from "@/lib/data/public";
import type { Seat } from "@/lib/seats";

/** The floor roll calls the list counts: not a committee vote, not a hand-entered record, not removed.
 * `kinds` names the jurisdiction kinds a caller counts (a test uses its own kind, so it never leaks
 * into a national read another test is making). */
export const DEFAULT_KINDS = ["federal", "state", "district", "territory"] as const;

export type FeaturedVoteParty = {
  /** The party as stored, such as "Democratic" or "Republican". */
  party: string;
  aye: number;
  nay: number;
  notVoting: number;
};

/** One floor roll call, with the facts the home band shows and the seats its arc draws. */
export type FeaturedVote = {
  id: string;
  votedOn: string;
  motion: string;
  motionKind: string;
  result: "pass" | "fail" | null;
  billIdentifier: string | null;
  billPath: string | null;
  billTitle: string | null;
  abbr: string;
  chamberName: string;
  chamberSeats: number | null;
  aye: number;
  nay: number;
  notVoting: number;
  /** True when at least one member voted against their party's majority. */
  broke: boolean;
  parties: FeaturedVoteParty[];
  seats: Seat[];
  adapter: string | null;
  asOf: Date | null;
  timeZone: string;
};

/** A candidate's tally and whether any member broke with their party. */
type Candidate = {
  id: string;
  votedOn: string;
  votedAt: Date | null;
  abbr: string;
  aye: number;
  nay: number;
  notVoting: number;
  broke: boolean;
};

export type HomeFloorVote = Omit<FeaturedVote, "parties" | "seats"> & {
  casts: number;
  reportedCounts: Record<string, number>;
};

/**
 * The newest floor roll calls in every legislature, at most `perLegislature` of each, newest first.
 * Each chamber's newest rows come from votes_floor_roll_calls (one index read per chamber), then
 * the two chambers of a legislature share its cap, so no one legislature fills the list.
 */
export async function mixedFloorVotes(
  client: ClientBase,
  limit = 6,
  perLegislature = 2,
  kinds: readonly string[] = DEFAULT_KINDS,
  abbr: string | null = null,
): Promise<HomeFloorVote[]> {
  const { rows } = await client.query<HomeFloorVote>(
    `with newest as (
       select x.id, x.voted_on, x.voted_at, x.day_seq, j.abbr,
              row_number() over (partition by j.abbr order by x.voted_on desc, x.voted_at desc nulls last, x.day_seq desc nulls last, x.id desc) as rn
         from core.chambers ch
         join core.jurisdictions j on j.id = ch.jurisdiction_id and j.kind = any($3::text[])
          and ($4::text is null or j.abbr = $4)
         cross join lateral (
           select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v
            where v.chamber_id = ch.id and v.committee_id is null and v.record_kind = 'roll_call' and v.removed_at is null
            order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
            limit $2) x
     )
     select v.id, ch.name as "chamberName", ch.seats as "chamberSeats",
            v.voted_on as "votedOn", v.motion, v.motion_kind as "motionKind", v.result,
            v.reported_counts as "reportedCounts",
            n.abbr, j.timezone as "timeZone", r.adapter,
            ${runAsOfSql("r.adapter", "ch.jurisdiction_id")} as "asOf",
            ${billLabelSql()} as "billIdentifier",
            case when b.id is null then null else ${BILL_PATH_SQL} end as "billPath",
            coalesce(b.short_title, b.title) as "billTitle",
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'aye') as aye,
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'nay') as nay,
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id
              and c.position in ('present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay')) as "notVoting",
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id) as casts,
            exists (select 1 from core.vote_cast_flags f where f.vote_id = v.id and f.broke_with_party) as broke
       from newest n
       join core.votes v on v.id = n.id
       join core.chambers ch on ch.id = v.chamber_id
       join core.jurisdictions j on j.id = ch.jurisdiction_id
       left join core.bills b on b.id = v.bill_id
       left join core.sessions s on s.id = b.session_id
       left join ingest.runs r on r.id = v.last_run_id
      where n.rn <= $2
      order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
      limit $1`,
    [limit, perLegislature, [...kinds], abbr],
  );
  // The query selects the fields the home list shows, in its own order.
  return rows;
}

/**
 * The latest notable floor vote across legislatures: the most recent floor roll call in the last
 * `days` days with a margin of 10 or fewer, or with at least one member who broke with their party.
 * When none is notable, the most recent floor roll call. Null when no floor roll call is stored.
 *
 * `perChamber` bounds the candidates each chamber offers (votes_floor_roll_calls), and the vote's
 * casts are read only for the chosen row, so the whole table is never sorted or scanned.
 */
export async function featuredVote(
  client: ClientBase,
  opts: { days?: number; perChamber?: number; now?: Date; kinds?: readonly string[]; abbr?: string | null } = {},
): Promise<FeaturedVote | null> {
  const days = opts.days ?? 14;
  const perChamber = opts.perChamber ?? 20;
  const now = opts.now ?? new Date();
  const kinds = opts.kinds ?? DEFAULT_KINDS;
  const abbr = opts.abbr ?? null;
  const { rows: candidates } = await client.query<Candidate>(
    `with newest as (
       select x.id, x.voted_on, x.voted_at, x.day_seq, j.abbr,
              row_number() over (partition by j.abbr order by x.voted_on desc, x.voted_at desc nulls last, x.day_seq desc nulls last, x.id desc) as rn
         from core.chambers ch
         join core.jurisdictions j on j.id = ch.jurisdiction_id and j.kind = any($4::text[])
          and ($5::text is null or j.abbr = $5)
         cross join lateral (
           select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v
            where v.chamber_id = ch.id and v.committee_id is null and v.record_kind = 'roll_call' and v.removed_at is null
              and v.voted_on >= (($3::timestamptz at time zone j.timezone)::date - $1::int)
            order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
            limit $2) x
     )
     select n.id, n.voted_on as "votedOn", n.voted_at as "votedAt", n.abbr,
            (select count(*)::int from core.vote_casts c where c.vote_id = n.id and c.position = 'aye') as aye,
            (select count(*)::int from core.vote_casts c where c.vote_id = n.id and c.position = 'nay') as nay,
            (select count(*)::int from core.vote_casts c where c.vote_id = n.id
              and c.position in ('present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay')) as "notVoting",
            exists (select 1 from core.vote_cast_flags f where f.vote_id = n.id and f.broke_with_party) as broke
       from newest n
      where n.rn <= $2
      order by n.voted_on desc, n.voted_at desc nulls last, n.day_seq desc nulls last, n.id desc`,
    [days, perChamber, now.toISOString(), [...kinds], abbr],
  );
  const notable = candidates.find((c) => Math.abs(c.aye - c.nay) <= 10 || c.broke);
  // Fall back to the most recent floor roll call of any date when the last 14 days hold no vote.
  const chosen = notable ?? candidates[0] ?? (await mostRecentFloorVote(client, kinds, abbr));
  if (!chosen) return null;
  return loadVote(client, chosen.id);
}

/** The newest floor roll call in any legislature, for the fallback when the window is empty. */
async function mostRecentFloorVote(
  client: ClientBase,
  kinds: readonly string[],
  abbr: string | null,
): Promise<Candidate | null> {
  const { rows } = await client.query<Candidate>(
    `with newest as (
       select x.id, x.voted_on, x.voted_at, x.day_seq, j.abbr
         from core.chambers ch
         join core.jurisdictions j on j.id = ch.jurisdiction_id and j.kind = any($1::text[])
          and ($2::text is null or j.abbr = $2)
         cross join lateral (
           select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v
            where v.chamber_id = ch.id and v.committee_id is null and v.record_kind = 'roll_call' and v.removed_at is null
            order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
            limit 1) x
     )
     select n.id, n.voted_on as "votedOn", n.voted_at as "votedAt", n.abbr,
            (select count(*)::int from core.vote_casts c where c.vote_id = n.id and c.position = 'aye') as aye,
            (select count(*)::int from core.vote_casts c where c.vote_id = n.id and c.position = 'nay') as nay,
            (select count(*)::int from core.vote_casts c where c.vote_id = n.id
              and c.position in ('present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay')) as "notVoting",
            exists (select 1 from core.vote_cast_flags f where f.vote_id = n.id and f.broke_with_party) as broke
       from newest n
      order by n.voted_on desc, n.voted_at desc nulls last, n.day_seq desc nulls last, n.id desc
      limit 1`,
    [[...kinds], abbr],
  );
  return rows[0] ?? null;
}

/** The chosen vote's facts, party table, and seats. */
async function loadVote(client: ClientBase, id: string): Promise<FeaturedVote | null> {
  const { rows } = await client.query<Omit<FeaturedVote, "parties" | "seats" | "broke"> & { broke: boolean }>(
    `select v.id, v.voted_on as "votedOn", v.motion, v.motion_kind as "motionKind", v.result,
            ch.name as "chamberName", ch.seats as "chamberSeats", j.abbr, j.timezone as "timeZone",
            r.adapter, ${runAsOfSql("r.adapter", "ch.jurisdiction_id")} as "asOf",
            ${billLabelSql()} as "billIdentifier",
            case when b.id is null then null else ${BILL_PATH_SQL} end as "billPath",
            coalesce(b.short_title, b.title) as "billTitle",
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'aye') as aye,
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'nay') as nay,
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id
              and c.position in ('present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay')) as "notVoting",
            exists (select 1 from core.vote_cast_flags f where f.vote_id = v.id and f.broke_with_party) as broke
       from core.votes v
       join core.chambers ch on ch.id = v.chamber_id
       join core.jurisdictions j on j.id = ch.jurisdiction_id
       left join core.bills b on b.id = v.bill_id
       left join core.sessions s on s.id = b.session_id
       left join ingest.runs r on r.id = v.last_run_id
      where v.id = $1 and ${FLOOR_ROLL_CALL_SQL}`,
    [id],
  );
  const vote = rows[0];
  if (!vote) return null;
  const [parties, seats] = await Promise.all([partyTable(client, id), seatList(client, id)]);
  return { ...vote, parties, seats };
}

/** Aye, nay, and not voting by party, in Democrat, independent, Republican order. */
async function partyTable(client: ClientBase, id: string): Promise<FeaturedVoteParty[]> {
  const { rows } = await client.query<FeaturedVoteParty>(
    `select coalesce(f.party_at_vote, 'Independent') as party,
            count(*) filter (where f.position = 'aye')::int as aye,
            count(*) filter (where f.position = 'nay')::int as nay,
            count(*) filter (where f.position in ('present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay'))::int as "notVoting"
       from core.vote_cast_flags f
      where f.vote_id = $1
      group by 1
      order by case when lower(coalesce(f.party_at_vote, 'Independent')) similar to 'dem%' then 0
                    when lower(coalesce(f.party_at_vote, 'Independent')) similar to 'rep%' then 2 else 1 end,
               1`,
    [id],
  );
  return rows;
}

/** Every cast on the vote, as a seat the chart can draw. */
async function seatList(client: ClientBase, id: string): Promise<Seat[]> {
  const { rows } = await client.query<{
    castId: string;
    personId: string | null;
    name: string;
    title: string;
    party: string | null;
    district: string | null;
    position: string;
    broke: boolean;
  }>(
    `select c.id as "castId", c.person_id as "personId", coalesce(p.full_name, c.name_raw) as name,
            ch.member_title as title, f.party_at_vote as party, f.district_at_vote as district,
            c.position, coalesce(f.broke_with_party, false) as broke
       from core.vote_casts c
       join core.votes v on v.id = c.vote_id
       join core.chambers ch on ch.id = v.chamber_id
       left join core.people p on p.id = c.person_id
       left join core.vote_cast_flags f on f.cast_id = c.id
      where c.vote_id = $1
      order by c.id`,
    [id],
  );
  return rows.map((r) => ({
    key: r.castId,
    personId: r.personId,
    name: r.name,
    title: r.title ?? "",
    party: r.party,
    district: r.district,
    position: r.position,
    brokeWithParty: r.broke,
    committeeKind: null,
    tenureYears: null,
    termYears: null,
    unity: null,
    onCommittee: null,
    chair: false,
  }));
}
