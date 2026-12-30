// Everything the vote page and the chamber page show (spec section 15; design spec sections 5
// and 6). Derived values for one vote come from the core views (vote_tallies, vote_party_majorities,
// vote_changed_sides, vote_split_districts), never from page-time arithmetic over the whole chamber.
// Party unity covers every roll call of the session, so it is read from ml.member_party_unity,
// which kestrel_ml.members writes by the rules of the core.party_unity view; no page reads that
// view, which timed out on a U.S. House roll call (AGENTS.md rule 25; K-462, decision 0515).
//
// The readers take any connection holder, so the public site (K-40, decision 0048) reads the
// same rows through its shared cache. Public reads pass `unity: false` and show no unity.
import { together } from "@/lib/together";
import { billLabelSql } from "@/lib/data/billLabel";
import type { ClientBase } from "pg";
import type { WorkspaceTx } from "@/lib/db";
import { billItems, type Vote } from "@/lib/data/bills";
import type { CommitteeKind, CommitteeSeat, CommitteeSeats, Seat, Tile } from "@/lib/seats";
import { committeeIndex, nonvotingTitle, seatCount, senateTiles, shortName, shortTitle } from "@/lib/seats";
import { SINCE_SQL } from "@/lib/data/people";
import { reportedTally } from "@/lib/votes";
import { chamberZone, sitting } from "@/lib/data/roles";
import { canKeep, kept, lookUp, type Found } from "@/lib/kept";

/** A connection to read on: a workspace transaction, or a public read-only client wrapped. */
export type Reader = { client: ClientBase };

/** Whether to read party unity and the party-break count this session (workspace only). */
export type SeatOptions = {
  unity: boolean;
  /**
   * The chamber's makeup only: also read each committee's seats as indexes into the seats (K-427),
   * so a page can highlight any committee in place, and leave out the district map's tiles and key,
   * which the people page's chart does not draw.
   */
  inPlace?: boolean;
};

export type VoteHead = Vote & {
  billId: string | null;
  billIdentifier: string | null;
  committeeId: string | null;
  sessionId: string;
  memberTitle: string;
  termYears: number | null;
  needed: number | null;
  casts: number;
  aye: number;
  nay: number;
  notVoting: number;
  /** The chamber's legislature's zone, for the page's times (decision 0114). */
  timeZone: string;
  /** For the public page's crumbs and title (K-325, once voteById's own read): the legislature, the
   * vote's session, and the bill's full label (with any Washington prefix), title, and address. */
  abbr: string;
  sessionName: string;
  billLabel: string | null;
  billTitle: string | null;
  billPath: string | null;
};

/** A seat on a vote. `fullName` is the printed name, kept for the roll call search; `name` is the chart label. */
export type RollRow = Seat & { partyMajority: string | null; breaksThisSession: number; fullName: string };

export type ChangedSides = {
  rollCalls: { id: string; votedOn: string; motion: string }[];
  members: { personId: string; name: string; party: string | null; district: string | null; positions: Record<string, string> }[];
};

export type CommitteeOption = { id: string; name: string };

export type { CommitteeSeat, CommitteeSeats } from "@/lib/seats";

type SeatRow = {
  key: string;
  personId: string | null;
  given: string | null;
  family: string | null;
  printed: string;
  party: string | null;
  district: string | null;
  position: string | null;
  brokeWithParty: boolean | null;
  partyMajority: string | null;
  committeeKind: CommitteeKind | null;
  tenureYears: number | null;
  unity: string | number | null;
  breaksThisSession: number | null;
  onCommittee: boolean | null;
  chair: boolean | null;
  /** A U.S. senator's state, from the seat label "WA, Class 1" (decision 0292). */
  state: string | null;
};

// The committee kind of each person's seats this session: Rules, then fiscal, then policy.
const KIND_SQL = `(select case max(case k.kind when 'rules' then 3 when 'fiscal' then 2 else 1 end)
                          when 3 then 'rules' when 2 then 'fiscal' when 1 then 'policy' end
                     from core.committee_members m join core.committees k on k.id = m.committee_id
                    where m.person_id = $PERSON and m.session_id = $SESSION)`;

// Years of unbroken service in the chamber, read from recorded roles the same way as the
// directory's "in office since" (SINCE_SQL in lib/data/people.ts): $ROLE is the role held on the
// day, and the count is whole years from the start of that run of service to $ON.
const SERVICE_YEARS_SQL = `greatest(0, floor(($ON::date - ${SINCE_SQL}) / 365.25))::int`;

// The same, for a vote: the role the member held in the vote's chamber on the day of the vote.
const VOTE_TENURE_SQL = `(select ${SERVICE_YEARS_SQL}
                            from core.person_roles r
                           where r.person_id = $PERSON and r.chamber_id = $CHAMBER and r.start_date <= $ON::date
                             and (r.end_date is null or r.end_date >= $ON::date)
                           order by r.start_date desc limit 1)`;

/** Puts column expressions into a SQL fragment's $NAME slots. */
function fill(sql: string, slots: Record<string, string>): string {
  return Object.entries(slots).reduce((out, [name, expr]) => out.split(`$${name}`).join(expr), sql);
}

function seatFrom(r: SeatRow, title: string, termYears: number | null): RollRow {
  const name = shortName(r.given, r.family, r.printed);
  return {
    key: r.key,
    personId: r.personId,
    name,
    fullName: r.printed || name,
    title,
    party: r.party,
    district: r.district,
    position: r.position,
    brokeWithParty: Boolean(r.brokeWithParty),
    committeeKind: r.committeeKind ?? "none",
    tenureYears: r.tenureYears === null ? null : Number(r.tenureYears),
    termYears,
    unity: r.unity === null ? null : Number(r.unity),
    onCommittee: r.onCommittee,
    chair: Boolean(r.chair),
    partyMajority: r.partyMajority,
    breaksThisSession: Number(r.breaksThisSession ?? 0),
    state: r.state ?? null,
  };
}

/**
 * The live roll call that replaced a retired copy (core.votes.replaced_by), so a link to the
 * copy still leads to the vote: a primary source or a state's own roll call feed took it over
 * (decisions 0014 and 0095). Null when the id is live, unknown, or replaced by nothing live.
 */
export async function voteReplacement(tx: Reader, voteId: string): Promise<string | null> {
  const { rows } = await tx.client.query<{ id: string }>(
    `select n.id from core.votes v join core.votes n on n.id = v.replaced_by
      where v.id = $1 and v.removed_at is not null and n.removed_at is null`,
    [voteId],
  );
  return rows[0]?.id ?? null;
}

export async function voteHead(tx: Reader, voteId: string): Promise<VoteHead | null> {
  const { rows } = await tx.client.query<VoteHead>(
    `select v.id, v.chamber_id as "chamberId", ch.name as "chamberName", ch.seats as "chamberSeats",
            ch.member_title as "memberTitle", ch.term_years as "termYears",
            cm.name as "committeeName", v.committee_id as "committeeId", v.session_id as "sessionId",
            v.voted_on::text as "votedOn", v.motion, v.motion_kind as "motionKind", v.threshold,
            v.record_kind as "recordKind", v.result, v.reported_counts as "reportedCounts",
            v.counts_match as "countsMatch", v.bill_id as "billId",
            ${billLabelSql("b.bill_type || ' ' || b.base_number")} as "billIdentifier",
            t.needed, t.casts, t.aye, t.nay, t.not_voting as "notVoting",
            r.adapter,
            (select max(x.finished_at) from ingest.runs x
              where x.adapter = r.adapter and x.status = 'succeeded'
                and (x.jurisdiction_id = ch.jurisdiction_id or x.jurisdiction_id is null)) as "asOf",
            j.timezone as "timeZone", j.abbr, vs.name as "sessionName",
            ${billLabelSql()} as "billLabel",
            coalesce(b.short_title, b.title) as "billTitle",
            case when b.id is null then null else
              '/bills/' || j.abbr || '/' || bs.identifier || '/' || lower(b.bill_type) || '-' || b.base_number end as "billPath"
       from core.votes v
       join core.chambers ch on ch.id = v.chamber_id
       join core.jurisdictions j on j.id = ch.jurisdiction_id
       join core.sessions vs on vs.id = v.session_id
       join core.vote_tallies t on t.vote_id = v.id
       left join core.committees cm on cm.id = v.committee_id
       left join core.bills b on b.id = v.bill_id
       left join core.sessions bs on bs.id = b.session_id
       left join ingest.runs r on r.id = v.last_run_id
      where v.id = $1 and v.removed_at is null`,
    [voteId],
  );
  return rows[0] ?? null;
}

/**
 * Every cast on the vote as a seat, with its party majority and, with `unity`, the member's
 * breaks this session. Party and district come from core.cast_roles: the cast's stored copy, or
 * else the member's role in the chamber on the vote date, so the page never waits on a fill job
 * (K-225, decision 0306). The party break is the vote_cast_flags rule, read from
 * vote_party_majorities for this vote alone, so it never groups other roll calls.
 */
export async function voteSeats(
  tx: Reader,
  head: VoteHead,
  committeeId: string | null,
  { unity }: SeatOptions = { unity: true },
): Promise<RollRow[]> {
  const { rows } = await tx.client.query<SeatRow>(
    `select c.cast_id as key, c.person_id as "personId", p.given_name as given, p.family_name as family,
            coalesce(p.full_name, c.name_raw) as printed, c.party, c.district, c.position,
            case when v.chamber_id = 'us-upper' then coalesce(
              (select split_part(r.seat_label, ',', 1) from core.person_roles r
                where r.person_id = c.person_id and r.chamber_id = v.chamber_id and r.seat_label is not null
                order by (v.voted_on >= r.start_date and (r.end_date is null or v.voted_on < r.end_date)) desc,
                         abs(v.voted_on - r.start_date)
                limit 1),
              substring(c.name_raw from '-([A-Z]{2})[)]$')) end as state,
            (c.position in ('aye', 'nay') and pm.majority is not null and c.position <> pm.majority) as "brokeWithParty",
            pm.majority as "partyMajority",
            ${fill(KIND_SQL, { PERSON: "c.person_id", SESSION: "v.session_id" })} as "committeeKind",
            ${fill(VOTE_TENURE_SQL, { PERSON: "c.person_id", CHAMBER: "v.chamber_id", ON: "v.voted_on" })} as "tenureYears",
            ${unity ? `u.unity, u.broke_with_party` : `null::numeric as unity, null::int`} as "breaksThisSession",
            case when $2::uuid is null then null
                 else exists (select from core.committee_members m
                               where m.committee_id = $2::uuid and m.person_id = c.person_id
                                 and m.session_id = v.session_id) end as "onCommittee",
            exists (select from core.committee_members m
                     where m.committee_id = coalesce($2::uuid, v.committee_id) and m.person_id = c.person_id
                       and m.session_id = v.session_id and m.role = 'chair') as chair
       from core.cast_roles c
       join core.votes v on v.id = c.vote_id
       left join core.people p on p.id = c.person_id
       left join core.vote_party_majorities pm on pm.vote_id = c.vote_id and pm.party = c.party
       ${
         unity
           ? `left join ml.member_party_unity u on u.person_id = c.person_id and u.session_id = v.session_id
                                         and u.chamber_id = v.chamber_id`
           : ""
       }
      where c.vote_id = $1
      order by coalesce(p.sort_name, c.name_raw)`,
    [head.id, committeeId],
  );
  const title = shortTitle(head.memberTitle);
  return rows.map((r) => seatFrom(r, title, head.termYears));
}

/** The chamber's true-shape map on the dashboards (its `ml.district_maps` key), or null. */
export async function shapeMapKey(tx: Reader, chamberId: string): Promise<string | null> {
  const { rows } = await tx.client.query<{ key: string }>(
    `select map_key as key from ml.district_maps where chamber_id = $1 limit 1`,
    [chamberId],
  );
  return rows[0]?.key ?? null;
}

export type Plan = { year: number; spans: { from: string; to: string | null }[]; tiles: Tile[] };

/** The plan in effect on the day, else the one that starts nearest to it, as chamberTiles picks it. */
export function planOn(plans: readonly Plan[], on: string): Plan | null {
  const day = Date.parse(on);
  let best: { plan: Plan; covers: boolean; gap: number } | null = null;
  for (const plan of plans) {
    for (const { from, to } of plan.spans) {
      const covers = from <= on && (to === null || to > on);
      const gap = Math.abs(Date.parse(from) - day);
      if (!best || (covers && !best.covers) || (covers === best.covers && gap < best.gap)) best = { plan, covers, gap };
    }
  }
  return best?.plan ?? null;
}

/** One line that changes when any of the chamber's plans, or a tile on one, does. */
async function tilesStamp(tx: Reader, chamberId: string): Promise<string> {
  const { rows } = await tx.client.query<{ stamp: string }>(
    `select count(*)::text || ' ' ||
            coalesce(sum(hashtextextended(row(d.id, d.plan_year, d.valid_from, d.valid_to, d.code, d.seats, t.col, t.row)::text, 0)), 0)::text as stamp
       from core.districts d left join core.district_tiles t on t.district_id = d.id
      where d.chamber_id = $1`,
    [chamberId],
  );
  return rows[0]!.stamp;
}

/**
 * chamberTiles for the public pages (K-1052): every plan of the chamber, kept under its stamp, so a
 * roll call page is not sent the chamber's whole district plan again.
 */
async function keptTiles(tx: Reader, chamberId: string, on: string): Promise<Tile[]> {
  if (chamberId === "us-upper") return senateTiles();
  // Nothing to keep every plan in: read the one plan, in one statement.
  if (!canKeep()) return chamberTiles(tx, chamberId, on);
  const plans = await kept(["chamber-tiles", chamberId], {
    version: () => tilesStamp(tx, chamberId),
    read: async () => {
      const spans = await tx.client.query<{ year: number; from: string; to: string | null }>(
        `select distinct plan_year as year, valid_from::text as "from", valid_to::text as "to"
           from core.districts where chamber_id = $1 order by 1, 2, 3`,
        [chamberId],
      );
      const tiles = await tx.client.query<Tile & { year: number }>(
        `select d.plan_year as year, d.code as district, t.col, t.row, d.seats
           from core.districts d join core.district_tiles t on t.district_id = d.id
          where d.chamber_id = $1
          order by d.plan_year, t.row, t.col`,
        [chamberId],
      );
      return [...new Set(spans.rows.map((r) => r.year))].map((year) => ({
        year,
        spans: spans.rows.filter((r) => r.year === year).map(({ from, to }) => ({ from, to })),
        tiles: tiles.rows
          .filter((r) => r.year === year)
          .map((r) => ({ district: r.district, col: Number(r.col), row: Number(r.row), seats: Number(r.seats) })),
      }));
    },
  });
  return planOn(plans, on)?.tiles ?? [];
}

/** The chamber's district tiles for the plan in effect on the day (or the nearest plan). */
export async function chamberTiles(tx: Reader, chamberId: string, on: string): Promise<Tile[]> {
  // Senators represent states: the Senate's map is the state grid, two seats a tile (decision 0292).
  if (chamberId === "us-upper") return senateTiles();
  const { rows } = await tx.client.query<Tile>(
    `with plan as (
       select plan_year from core.districts
        where chamber_id = $1
        order by (valid_from <= $2::date and (valid_to is null or valid_to > $2::date)) desc,
                 abs(valid_from - $2::date)
        limit 1)
     select d.code as district, t.col, t.row, d.seats
       from core.districts d join core.district_tiles t on t.district_id = d.id
      where d.chamber_id = $1 and d.plan_year = (select plan_year from plan)
      order by t.row, t.col`,
    [chamberId, on],
  );
  return rows.map((r) => ({ ...r, col: Number(r.col), row: Number(r.row), seats: Number(r.seats) }));
}

export async function splitDistricts(tx: Reader, voteId: string): Promise<{ district: string; aye: number; nay: number }[]> {
  const { rows } = await tx.client.query<{ district: string; aye: number; nay: number }>(
    `select district, aye, nay from core.vote_split_districts where vote_id = $1
      order by nullif(regexp_replace(district, '\\D', '', 'g'), '')::int nulls last, district`,
    [voteId],
  );
  return rows;
}

/**
 * The standing roll calls of bill $1, read once into a CTE named bill_votes: a bill has a few,
 * so each member's reads below probe vote_casts_person for those few votes only.
 */
export const BILL_ROLL_CALLS = `bill_votes as materialized (
       select v.id, v.voted_on, v.voted_at, v.day_seq, v.chamber_id from core.votes v
        where v.bill_id = $1 and v.record_kind = 'roll_call' and v.removed_at is null)`;

/**
 * The party and district a member had on their newest cast among bill_votes, as core.cast_roles
 * gives them (the stored copy, else the role on the vote date), for a lateral join on `person`.
 * It replaces two core.vote_cast_flags reads a member (K-430, decision 0500): each computed every
 * flag of the member's casts and could start from all of a long-serving member's casts, and they
 * could pick different roll calls on a tie. The role is read only for a cast missing a copy
 * (`coalesce` stops at the stored one); one role at most covers a date (the exclusion constraint).
 */
export const lastCastRoleSql = (person: string) => {
  const role = (column: string) =>
    `(select ${column} from core.person_roles r left join core.districts d on d.id = r.district_id
       where r.person_id = k.person_id and r.chamber_id = k.chamber_id
         and r.start_date <= k.voted_on and (r.end_date is null or r.end_date > k.voted_on))`;
  return `(
       select coalesce(k.party_at_vote, ${role("r.party")}) as party,
              coalesce(k.district_at_vote, ${role("d.code")}) as district
         from (select c.person_id, c.party_at_vote, c.district_at_vote, v.chamber_id, v.voted_on
                 from bill_votes v
                 join core.vote_casts c on c.vote_id = v.id and c.person_id = ${person}
                order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
                limit 1) k)`;
};

/** Members whose lean flipped across the bill's roll calls in this chamber. */
export async function changedSides(tx: Reader, head: VoteHead): Promise<ChangedSides> {
  if (!head.billId) return { rollCalls: [], members: [] };
  const members = (
    await tx.client.query<{ personId: string; name: string; party: string | null; district: string | null }>(
      `with ${BILL_ROLL_CALLS}
       select s.person_id as "personId", p.full_name as name, f.party, f.district
         from core.vote_changed_sides s join core.people p on p.id = s.person_id
         left join lateral ${lastCastRoleSql("s.person_id")} f on true
        where s.bill_id = $1 and s.chamber_id = $2
        order by p.sort_name`,
      [head.billId, head.chamberId],
    )
  ).rows;
  if (members.length === 0) return { rollCalls: [], members: [] };
  const rollCalls = (
    await tx.client.query<{ id: string; votedOn: string; motion: string }>(
      `select v.id, v.voted_on::text as "votedOn", v.motion from core.votes v
        where v.bill_id = $1 and v.chamber_id = $2 and v.record_kind = 'roll_call' and v.removed_at is null
          and v.direction is not null
        order by v.voted_on, v.voted_at nulls last, v.day_seq nulls last, v.id`,
      [head.billId, head.chamberId],
    )
  ).rows;
  const casts = (
    await tx.client.query<{ voteId: string; personId: string; position: string }>(
      `select c.vote_id as "voteId", c.person_id as "personId", c.position from core.vote_casts c
        where c.vote_id = any($1::uuid[]) and c.person_id = any($2::uuid[])`,
      [rollCalls.map((r) => r.id), members.map((m) => m.personId)],
    )
  ).rows;
  return {
    rollCalls,
    members: members.map((m) => ({
      ...m,
      positions: Object.fromEntries(casts.filter((c) => c.personId === m.personId).map((c) => [c.voteId, c.position])),
    })),
  };
}

export type OtherVote = {
  id: string;
  votedOn: string;
  motion: string;
  chamberName: string;
  /** The committee a committee vote was taken in, named before the chamber (K-340). */
  committeeName: string | null;
  aye: number;
  nay: number;
  recordKind: string;
};

/**
 * The bill's other votes. A roll call stored with official totals but no named casts shows those
 * totals, as the result box does (lib/votes tally), rather than 0 to 0.
 */
export async function otherVotes(tx: Reader, head: VoteHead): Promise<OtherVote[]> {
  if (!head.billId) return [];
  const { rows } = await tx.client.query<OtherVote & { casts: number; reportedCounts: Record<string, unknown> | null }>(
    `select v.id, v.voted_on::text as "votedOn", v.motion, ch.name as "chamberName", cm.name as "committeeName",
            t.aye, t.nay, t.casts, v.reported_counts as "reportedCounts", v.record_kind as "recordKind"
       from core.votes v join core.chambers ch on ch.id = v.chamber_id
       join core.vote_tallies t on t.vote_id = v.id
       left join core.committees cm on cm.id = v.committee_id
      where v.bill_id = $1 and v.id <> $2 and v.removed_at is null
      order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc`,
    [head.billId, head.id],
  );
  return rows.map(({ casts, reportedCounts, ...o }) => {
    if (Number(casts) > 0) return { ...o, aye: Number(o.aye), nay: Number(o.nay) };
    const t = reportedTally(reportedCounts);
    return { ...o, aye: t.aye, nay: t.nay };
  });
}

export async function chamberCommittees(tx: Reader, chamberId: string, sessionId: string): Promise<CommitteeOption[]> {
  const { rows } = await tx.client.query<CommitteeOption>(
    `select k.id, k.name from core.committees k
      where k.chamber_id = $1 and k.active
        and exists (select from core.committee_members m where m.committee_id = k.id and m.session_id = $2)
      order by k.name`,
    [chamberId, sessionId],
  );
  return rows;
}

/**
 * The seats the vote's members hold on `committeeIds` in the vote's session: a few hundred rows at
 * most, read once, so the page highlights any of the chamber's committees in place (K-326).
 */
export async function committeeSeats(tx: Reader, head: VoteHead, committeeIds: string[]): Promise<CommitteeSeat[]> {
  if (committeeIds.length === 0) return [];
  const { rows } = await tx.client.query<CommitteeSeat>(
    `select m.committee_id as "committeeId", m.person_id as "personId", bool_or(m.role = 'chair') as chair
       from core.committee_members m
      where m.committee_id = any($1::uuid[]) and m.session_id = $2
        and m.person_id in (select c.person_id from core.vote_casts c where c.vote_id = $3 and c.person_id is not null)
      group by m.committee_id, m.person_id
      order by m.committee_id, m.person_id`,
    [committeeIds, head.sessionId, head.id],
  );
  return rows;
}

export type Roster = { committees: CommitteeOption[]; seats: CommitteeSeat[] };

/** One line that changes when any committee of the chamber, or any of its seats this session, does. */
async function rosterStamp(tx: Reader, chamberId: string, sessionId: string): Promise<string> {
  const { rows } = await tx.client.query<{ stamp: string }>(
    `select count(*)::text || ' ' ||
            coalesce(sum(hashtextextended(concat_ws('|', k.id, k.name, m.person_id, m.role), 0)), 0)::text as stamp
       from core.committees k join core.committee_members m on m.committee_id = k.id and m.session_id = $2
      where k.chamber_id = $1 and k.active`,
    [chamberId, sessionId],
  );
  return rows[0]!.stamp;
}

/**
 * The chamber's committees this session and everyone on them, for the public pages (K-1052). Every
 * roll call of a chamber was sent its members' committee seats again; now they are sent once for
 * the chamber, and a page asks only for `stamp`.
 */
function keptRoster(tx: Reader, chamberId: string, sessionId: string, stamp: () => Promise<string> = () => rosterStamp(tx, chamberId, sessionId)): Promise<Roster> {
  return kept(["chamber-roster", chamberId, sessionId], {
    version: stamp,
    read: async () => {
      const committees = await chamberCommittees(tx, chamberId, sessionId);
      return { committees, seats: await committeeMembers(tx, committees.map((c) => c.id), sessionId) };
    },
  });
}

/**
 * One line that changes when anything `VoteCore` shows or orders by does (decision 0920 lists each
 * column). It covers this roll call and the bill's others alike, because `changedSides` and
 * `otherVotes` read them all: the votes, their casts with each party and district as
 * core.cast_roles gives them, and the names of everyone who cast one. For this roll call's own
 * members it adds what a seat is coloured by: their terms in the chamber and committee seats.
 */
async function voteStamp(tx: Reader, head: VoteHead): Promise<string> {
  const sum = (columns: string) => `select coalesce(sum(hashtextextended(row(${columns})::text, 0)), 0)::text`;
  const { rows } = await tx.client.query<{ stamp: string }>(
    `with v as materialized (
       select v.id, v.chamber_id, ch.name as chamber, v.committee_id, cm.name as committee, v.voted_on, v.voted_at, v.day_seq,
              v.motion, v.direction, v.record_kind, v.reported_counts
         from core.votes v join core.chambers ch on ch.id = v.chamber_id
         left join core.committees cm on cm.id = v.committee_id
        where v.id = $1 or (v.bill_id = $2 and v.removed_at is null)),
     c as materialized (
       select c.cast_id, c.vote_id, c.person_id, c.name_raw, c.position, c.party, c.district
         from core.cast_roles c where c.vote_id = any(array(select id from v))),
     own as materialized (select person_id from c where vote_id = $1 and person_id is not null)
     select concat_ws(' ',
       (${sum("v.*")} from v),
       (${sum("c.*")} from c),
       (${sum("p.id, p.given_name, p.family_name, p.full_name, p.sort_name")}
          from core.people p where p.id = any(array(select distinct person_id from c))),
       (${sum("r.person_id, r.start_date, r.end_date, r.seat_label")}
          from core.person_roles r where r.person_id = any(array(select person_id from own)) and r.chamber_id = $3),
       (${sum("m.person_id, m.committee_id, m.role, k.kind")}
          from core.committee_members m join core.committees k on k.id = m.committee_id
         where m.person_id = any(array(select person_id from own)) and m.session_id = $4)) as stamp`,
    [head.id, head.billId, head.chamberId, head.sessionId],
  );
  return rows[0]!.stamp;
}

/** A roll call's seats and the lists beside them: what a page's own version covers. */
export type VoteCore = {
  seats: RollRow[];
  split: { district: string; aye: number; nay: number }[];
  changed: ChangedSides;
  others: OtherVote[];
};

const voteKey = (voteId: string) => ["vote-core", voteId.toLowerCase()] as const;

/** The public page's roll call (K-1052): the head read now, the rest kept until its stamp moves. */
async function keptVoteBody(tx: Reader, head: VoteHead, found: Found<"vote-core">) {
  const opts = { unity: false };
  const roster = rosterStamp(tx, head.chamberId, head.sessionId);
  const version = Promise.all([voteStamp(tx, head), roster]).then((stamps) =>
    JSON.stringify([...stamps, head.memberTitle, head.termYears, head.votedOn]),
  );
  const own = head.committeeId;
  const [core, { committees, seats: members }, tiles, shapeMap] = await together([
    kept(found, {
      version,
      read: async () => {
        const [seats, split, changed, others] = await together([
          voteSeats(tx, head, null, opts),
          splitDistricts(tx, head.id),
          changedSides(tx, head),
          otherVotes(tx, head),
        ]);
        return { seats, split, changed, others };
      },
    }),
    keptRoster(tx, head.chamberId, head.sessionId, () => roster),
    keptTiles(tx, head.chamberId, head.votedOn),
    shapeMapKey(tx, head.chamberId),
  ]);
  // The vote's own committee can be a joint or a closed one, which the chamber's list leaves out.
  const extra = own && !committees.some((c) => c.id === own) ? await committeeSeats(tx, head, [own]) : [];
  const rows = extra.length ? [...members, ...extra].sort((a, b) => (a.committeeId < b.committeeId ? -1 : a.committeeId > b.committeeId ? 1 : 0)) : members;
  return { head, ...core, tiles, shapeMap, committees, picked: null as string | null, memberships: committeeIndex(core.seats, rows) };
}

/** The vote page, or null when the vote does not exist or this reader may not see its bill. */
export async function votePage(tx: WorkspaceTx, voteId: string, committeeId: string | null) {
  const head = await voteHead(tx, voteId);
  if (!head) return null;
  // A client guest reads only their client's bills (spec section 6).
  if (tx.ws.role === "guest") {
    if (!head.billId) return null;
    if ((await billItems(tx, head.billId)).length === 0) return null;
  }
  return { ws: tx.ws, ...(await voteBody(tx, head, committeeId, { unity: true })) };
}

/** The public vote page (K-40): the same rows, without party unity. Null for no such vote. */
export async function publicVotePage(tx: Reader, voteId: string, committeeId: string | null) {
  const found = committeeId === null && canKeep() ? lookUp(voteKey(voteId)) : null;
  const head = await voteHead(tx, voteId);
  if (!head) return null;
  if (found && head.recordKind === "roll_call") return keptVoteBody(tx, head, found);
  return voteBody(tx, head, committeeId, { unity: false });
}

export type VoteBody = Awaited<ReturnType<typeof voteBody>>;

async function voteBody(tx: Reader, head: VoteHead, committeeId: string | null, opts: SeatOptions) {
  // With no committee picked (the public pages) nothing here waits on another answer but the
  // committee seats, so a pipelined connection sends the reads together (K-935).
  if (committeeId === null && head.recordKind === "roll_call") {
    const [committees, seats, tiles, shapeMap, split, changed, others] = await together([
      chamberCommittees(tx, head.chamberId, head.sessionId),
      voteSeats(tx, head, null, opts),
      chamberTiles(tx, head.chamberId, head.votedOn),
      shapeMapKey(tx, head.chamberId),
      splitDistricts(tx, head.id),
      changedSides(tx, head),
      otherVotes(tx, head),
    ]);
    const memberships = committeeIndex(seats, await committeeSeats(tx, head, seatCommittees(head, committees)));
    return { head, seats, tiles, shapeMap, split, changed, others, committees, picked: null, memberships };
  }
  const committees = await chamberCommittees(tx, head.chamberId, head.sessionId);
  const picked = committees.some((c) => c.id === committeeId) ? committeeId : null;
  const seats = await voteSeats(tx, head, picked, opts);
  if (head.recordKind !== "roll_call") {
    // A report shows its signatures, and a voice vote no names.
    const others = await otherVotes(tx, head);
    const tiles: Tile[] = [];
    const shapeMap: string | null = null;
    const split: { district: string; aye: number; nay: number }[] = [];
    const changed: ChangedSides = { rollCalls: [], members: [] };
    const memberships: CommitteeSeats[] = [];
    return { head, seats, tiles, shapeMap, split, changed, others, committees, picked, memberships };
  }
  const tiles = await chamberTiles(tx, head.chamberId, head.votedOn);
  const shapeMap = await shapeMapKey(tx, head.chamberId);
  const split = await splitDistricts(tx, head.id);
  const changed = await changedSides(tx, head);
  const others = await otherVotes(tx, head);
  const memberships = committeeIndex(seats, await committeeSeats(tx, head, seatCommittees(head, committees)));
  return { head, seats, tiles, shapeMap, split, changed, others, committees, picked, memberships };
}

/** The chamber's committees and the vote's own, which names the chair ring with no committee picked. */
const seatCommittees = (head: VoteHead, committees: readonly { id: string }[]) => [
  ...new Set([...committees.map((c) => c.id), ...(head.committeeId ? [head.committeeId] : [])]),
];

// ----- Chamber page --------------------------------------------------------------------------

export type ChamberHead = {
  id: string;
  name: string;
  seats: number | null;
  memberTitle: string;
  termYears: number | null;
  sessionId: string | null;
  sessionName: string | null;
  asOf: Date | null;
  adapter: string | null;
  /** The legislature's zone, for the page's times (decision 0114). */
  timeZone: string;
};

export async function chamberPage(tx: WorkspaceTx, chamberId: string, committeeId: string | null) {
  const makeup = await chamberMakeup(tx, chamberId, committeeId, { unity: true });
  return makeup ? { ws: tx.ws, ...makeup } : null;
}

export type ChamberMakeup = NonNullable<Awaited<ReturnType<typeof chamberMakeup>>>;

/**
 * The sitting members of a chamber as seats, its committees this session, and its district
 * tiles. With `committeeId` (one of the chamber's committees), its members are highlighted and
 * its chair marked. Null for no such chamber.
 */
export async function chamberMakeup(tx: Reader, chamberId: string, committeeId: string | null, { unity, inPlace = false }: SeatOptions) {
  const head = (
    await tx.client.query<ChamberHead>(
      `select ch.id, ch.name, ch.seats, ch.member_title as "memberTitle", ch.term_years as "termYears",
              s.id as "sessionId", s.name as "sessionName",
              r.adapter, r.finished_at as "asOf",
              (select j.timezone from core.jurisdictions j where j.id = ch.jurisdiction_id) as "timeZone"
         from core.chambers ch
         left join lateral (select id, name from core.sessions
                             where jurisdiction_id = ch.jurisdiction_id and parent_id is null
                             order by start_date desc nulls last, identifier desc limit 1) s on true
         -- The seats' own source (decision 0393): the adapter that wrote most of the sitting
         -- members' records, with its newest read of this legislature. Never the newest run of
         -- any adapter, which is often a bill text loader.
         left join lateral (select pr.adapter from core.person_roles m
                              join core.people p on p.id = m.person_id
                              join ingest.runs pr on pr.id = p.last_run_id
                             where m.chamber_id = ch.id and ${sitting("m", chamberZone("$1"))}
                             group by pr.adapter order by count(*) desc, pr.adapter limit 1) a on true
         left join lateral (select a.adapter,
                                   (select max(x.finished_at) from ingest.runs x
                                     where x.adapter = a.adapter and x.status = 'succeeded'
                                       and (x.jurisdiction_id = ch.jurisdiction_id or x.jurisdiction_id is null))
                                     as finished_at) r on true
        where ch.id = $1`,
      [chamberId],
    )
  ).rows[0];
  if (!head) return null;
  const roster = inPlace && head.sessionId ? await keptRoster(tx, chamberId, head.sessionId) : null;
  const committees = roster?.committees ?? (head.sessionId ? await chamberCommittees(tx, chamberId, head.sessionId) : []);
  const picked = committees.some((c) => c.id === committeeId) ? committeeId : null;
  const { rows } = await tx.client.query<SeatRow & { voting: boolean }>(
    `select r.id as key, r.person_id as "personId", p.given_name as given, p.family_name as family,
            p.full_name as printed, r.party, d.code as district, null as position, r.voting,
            case when r.chamber_id = 'us-upper' then split_part(r.seat_label, ',', 1) end as state,
            false as "brokeWithParty", null as "partyMajority",
            ${fill(KIND_SQL, { PERSON: "r.person_id", SESSION: "$2::uuid" })} as "committeeKind",
            ${fill(SERVICE_YEARS_SQL, { ON: "current_date" })} as "tenureYears",
            ${unity ? `u.unity, u.broke_with_party` : `null::numeric as unity, null::int`} as "breaksThisSession",
            case when $3::uuid is null then null
                 else exists (select from core.committee_members m where m.committee_id = $3::uuid
                               and m.person_id = r.person_id and m.session_id = $2::uuid) end as "onCommittee",
            exists (select from core.committee_members m where m.committee_id = $3::uuid
                     and m.person_id = r.person_id and m.session_id = $2::uuid and m.role = 'chair') as chair
       from core.person_roles r
       join core.people p on p.id = r.person_id
       left join core.districts d on d.id = r.district_id
       ${
         unity
           ? `left join ml.member_party_unity u on u.person_id = r.person_id and u.session_id = $2::uuid
                                         and u.chamber_id = r.chamber_id`
           : ""
       }
      where r.chamber_id = $1 and ${sitting("r", chamberZone("$1"))}
      order by p.sort_name`,
    [chamberId, head.sessionId, picked],
  );
  const title = shortTitle(head.memberTitle);
  // Seats are the chamber's voting seats; delegates without a floor vote are shown apart and
  // never counted in the total, the majority, or party control (decision 0263).
  const seats = rows.filter((r) => r.voting).map((r) => seatFrom(r, title, head.termYears));
  const delegates = rows
    .filter((r) => !r.voting)
    .map((r) => seatFrom(r, nonvotingTitle(title, r.district), head.termYears));
  const count = seatCount(head.seats, seats.length, delegates.length);
  if (inPlace) {
    // Every committee's seats, a few thousand at most for the U.S. House, kept for the chamber.
    const memberships = committeeIndex(seats, roster?.seats ?? []);
    return { head, seats, delegates, count, tiles: [] as Tile[], shapeMap: null as string | null, committees, picked, memberships };
  }
  const today = new Date().toISOString().slice(0, 10);
  const tiles = await (unity ? chamberTiles : keptTiles)(tx, chamberId, today);
  const shapeMap = await shapeMapKey(tx, chamberId);
  return { head, seats, delegates, count, tiles, shapeMap, committees, picked, memberships: [] as CommitteeSeats[] };
}

/** The members of `committeeIds` in a session, one row a member, the chair marked (K-427). */
async function committeeMembers(tx: Reader, committeeIds: string[], sessionId: string): Promise<CommitteeSeat[]> {
  if (committeeIds.length === 0) return [];
  const { rows } = await tx.client.query<CommitteeSeat>(
    `select m.committee_id as "committeeId", m.person_id as "personId", bool_or(m.role = 'chair') as chair
       from core.committee_members m
      where m.committee_id = any($1::uuid[]) and m.session_id = $2
      group by m.committee_id, m.person_id
      order by m.committee_id, m.person_id`,
    [committeeIds, sessionId],
  );
  return rows;
}

/**
 * The chamber of a legislature on one side: "lower" is the House (or Assembly), "upper" the
 * Senate, or a one-house legislature's only chamber. Null when it has none.
 */
export async function chamberIdFor(tx: Reader, abbr: string, side: "lower" | "upper"): Promise<string | null> {
  const { rows } = await tx.client.query<{ id: string }>(
    `select c.id from core.chambers c join core.jurisdictions j on j.id = c.jurisdiction_id
      where j.abbr = $1 and j.kind in ('federal', 'state', 'territory', 'district')
        and (case when $2 = 'lower' then c.kind = 'lower' else c.kind in ('upper', 'unicameral') end)
      order by c.id limit 1`,
    [abbr, side],
  );
  return rows[0]?.id ?? null;
}
