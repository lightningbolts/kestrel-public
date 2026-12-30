// Legislators for the public site: the reader's members, profiles, committee rolls, and votes
// (spec sections 8 and 17). Every read is of core and ml, through readPublic or a public
// transaction, so no workspace data can appear here.
import { billLabelSql } from "@/lib/data/billLabel";
import type { ClientBase } from "pg";
import { CHAMBER_KIND_SQL, type DistrictChoice } from "@/lib/data/districts";
import { districtLabel as chamberDistrictLabel } from "@/lib/chambers";
import { billAfter, billOrder } from "@/lib/paging";
import { seated, sitting, upcoming } from "@/lib/data/roles";

export type Office = { voice?: string; fax?: string; address?: string; classification?: string; name?: string };
export type Contact = { email?: string; offices?: Office[]; contact_form?: string; url?: string };
export type PersonLink = { url: string; note?: string };

export type Member = {
  personId: string;
  name: string;
  party: string;
  chamberId: string;
  chamberName: string;
  /** The chamber's legislature: the key an empty panel's newest read and the sponsor check use. */
  jurisdictionId: string;
  memberTitle: string;
  /** "congress", "us-senate", "upper", or "lower". */
  kind: string;
  district: string | null;
  seatLabel: string | null;
  title: string | null;
  imageUrl: string | null;
  contact: Contact;
  links: PersonLink[];
  /** The first day of unbroken service in this chamber. */
  since: string;
  adapter: string | null;
  asOf: Date | null;
  /** The chamber's legislature's zone, for the member's source lines (decision 0114). */
  timeZone: string;
  /**
   * The chamber's legislature: its name ("Washington", "United States"), code, and kind, so a
   * profile names the state (decision 0407). Absent from records built outside MEMBER_SELECT.
   */
  jurisdictionName?: string;
  jurisdictionAbbr?: string;
  jurisdictionKind?: string;
};

/**
 * The start of the unbroken stretch of service in this chamber that holds role `r`. Roles split
 * at party and district changes, and the ingest ends the old role on the new one's start_date
 * (person_roles ranges are [start, end)), so those splits are continuous. The ingest also counts
 * a gap of up to 7 days as one stretch (older records use the day a Congress convened, not
 * January 3; backfill/roles.py merge_stretches), and so does this. A stretch starts at a role
 * that no earlier role reaches; the latest such start at or before r's own start is where r's
 * stretch began. A member who left and came back counts from the return.
 */
export const SINCE_SQL = `(select max(x.start_date) from core.person_roles x
           where x.person_id = r.person_id and x.chamber_id = r.chamber_id and x.start_date <= r.start_date
             and not exists (
               select 1 from core.person_roles y
                where y.person_id = x.person_id and y.chamber_id = x.chamber_id
                  and y.start_date < x.start_date and (y.end_date is null or y.end_date + 7 >= x.start_date)))`;

const MEMBER_SELECT = `
  select p.id as "personId", p.full_name as name, r.party, r.chamber_id as "chamberId",
         c.name as "chamberName", c.jurisdiction_id as "jurisdictionId", c.member_title as "memberTitle", ${CHAMBER_KIND_SQL} as kind,
         d.code as district, r.seat_label as "seatLabel", r.title, p.image_url as "imageUrl",
         p.contact, p.links,
         ${SINCE_SQL} as since,
         run.adapter,
         (select max(y.finished_at) from ingest.runs y
           where y.adapter = run.adapter and y.status = 'succeeded'
             and (y.jurisdiction_id = c.jurisdiction_id or y.jurisdiction_id is null)) as "asOf",
         (select j.timezone from core.jurisdictions j where j.id = c.jurisdiction_id) as "timeZone",
         mj.name as "jurisdictionName", mj.abbr as "jurisdictionAbbr", mj.kind as "jurisdictionKind"
    from core.person_roles r
    join core.people p on p.id = r.person_id
    join core.chambers c on c.id = r.chamber_id
    join core.jurisdictions mj on mj.id = c.jurisdiction_id
    left join core.districts d on d.id = r.district_id
    left join ingest.runs run on run.id = p.last_run_id`;

// State house, state senate, U.S. House, U.S. Senate: the order of the "Your legislators" page.
const ORDER = `order by case ${CHAMBER_KIND_SQL} when 'lower' then 1 when 'upper' then 2
  when 'congress' then 3 else 4 end, r.seat_label nulls first, p.sort_name`;

/** The current members for the reader's districts, and the state's two U.S. senators. */
export async function membersFor(client: ClientBase, choice: DistrictChoice): Promise<Member[]> {
  const kinds = choice.districts.map((d) => d.kind);
  const codes = choice.districts.map((d) => d.code);
  const { rows } = await client.query<Member>(
    `${MEMBER_SELECT}
      where ${sitting("r", "mj.timezone")}
        and (
          (r.chamber_id = 'us-upper' and r.seat_label like upper($1) || ',%')
          or exists (
            select 1 from unnest($2::text[], $3::text[]) w(kind, code)
             where w.code = d.code
               and w.kind = ${CHAMBER_KIND_SQL}
               and (r.chamber_id = 'us-lower'
                    or c.jurisdiction_id = (select j.id from core.jurisdictions j
                                             where j.abbr = $1 and j.kind <> 'federal'
                                             -- A county or city can share a legislature's code (K-926).
                                             order by j.kind in ('county', 'city'), j.kind <> 'state', j.id
                                             limit 1)))
        )
      ${ORDER}`,
    [choice.stateAbbr, kinds, codes],
  );
  return rows;
}

/**
 * A profile's seat: the one held today, else the next one, else the last. `upcoming` is a
 * member-elect's seat that starts on `startDate`; `endDate` is the day a former member's seat ended.
 */
export type ProfileMember = Member & { current: boolean; upcoming: boolean; startDate: string; endDate: string | null };

export async function memberById(client: ClientBase, personId: string): Promise<ProfileMember | null> {
  const { rows } = await client.query<ProfileMember>(
    `${MEMBER_SELECT.replace("select p.id", `select ${sitting("r", "mj.timezone")} as current, ${upcoming("r", "mj.timezone")} as upcoming, r.start_date as "startDate", r.end_date as "endDate", p.id`)}
      where r.person_id = $1
      -- The seat held today, else the next one (a member-elect's), else the last one.
      order by ${sitting("r", "mj.timezone")} desc, ${upcoming("r", "mj.timezone")} desc, r.start_date desc
      limit 1`,
    [personId],
  );
  return rows[0] ?? null;
}

/**
 * The surviving profile of a merged one (core.people.merged_into, decision 0107): the repair keeps
 * a duplicate a workspace follows, with no roles, pointing at the survivor. Null when the person
 * has a role (their own page shows), is not merged, or is unknown. One hop: a survivor that was
 * itself merged later redirects again from its own page.
 */
export async function personSurvivor(client: ClientBase, personId: string): Promise<string | null> {
  const { rows } = await client.query<{ id: string }>(
    `select p.merged_into as id from core.people p
      where p.id = $1 and p.merged_into is not null and p.merged_into <> p.id
        and not exists (select 1 from core.person_roles r where r.person_id = p.id)`,
    [personId],
  );
  return rows[0]?.id ?? null;
}

export type Source = { adapter: string | null; asOf: Date | null };

/**
 * "As of ... from ..." for a panel whose rows name their adapters: each distinct adapter with its
 * newest successful run, in one query. A panel with rows but no recorded run says so. With
 * `jurisdictions`, only runs of those legislatures (or runs that name none) count, so a
 * multi-state adapter shows this page's legislature's read, not whichever state ran last
 * (decision 0393).
 */
export async function sourcesFor(
  client: ClientBase,
  adapters: (string | null)[],
  jurisdictions: readonly string[] | null = null,
): Promise<Source[]> {
  const named = [...new Set(adapters.filter((a): a is string => !!a))];
  const out: Source[] = [];
  if (named.length > 0) {
    const { rows } = await client.query<{ adapter: string; asOf: Date | null }>(
      `select a.adapter, (select max(r.finished_at) from ingest.runs r
                           where r.adapter = a.adapter and r.status = 'succeeded'
                             and ($2::text[] is null or r.jurisdiction_id = any($2::text[])
                                  or r.jurisdiction_id is null)) as "asOf"
         from unnest($1::text[]) a(adapter) order by a.adapter`,
      [named, jurisdictions ? [...new Set(jurisdictions)] : null],
    );
    out.push(...rows);
  }
  if (adapters.some((a) => !a)) out.push({ adapter: null, asOf: null });
  return out;
}

export type CommitteeRole = { committeeId: string; name: string; role: string; chamberName: string | null; adapter: string | null };

/** Committee seats in the newest session the person served on a committee. */
export async function committeesFor(client: ClientBase, personIds: string[]): Promise<Map<string, CommitteeRole[]>> {
  const out = new Map<string, CommitteeRole[]>();
  if (personIds.length === 0) return out;
  const { rows } = await client.query<CommitteeRole & { personId: string }>(
    `select m.person_id as "personId", cm.id as "committeeId", cm.name, m.role, ch.name as "chamberName",
            run.adapter
       from core.committee_members m
       join core.committees cm on cm.id = m.committee_id
       left join core.chambers ch on ch.id = cm.chamber_id
       left join ingest.runs run on run.id = cm.last_run_id
       -- The member's newest session with seats. A session with no start date (the Washington
       -- feed's two-year session has none) sorts by identifier, so a null date never drops every
       -- seat: comparing start dates with = matched nothing when both were null.
       join lateral (select m2.session_id from core.committee_members m2
                       join core.sessions s2 on s2.id = m2.session_id
                      where m2.person_id = m.person_id
                      order by s2.start_date desc nulls last, s2.identifier desc limit 1) newest
         on newest.session_id = m.session_id
      where m.person_id = any($1::uuid[]) and ${seated("m")} and cm.active
        -- The Washington roster writes a member row for every seat and the committee reports add a
        -- titled row for officers: show the title only.
        and not (m.role = 'member' and exists (select 1 from core.committee_members t
                   where t.committee_id = m.committee_id and t.person_id = m.person_id
                     and t.session_id = m.session_id and ${seated("t")} and t.role <> 'member'))
      order by case m.role when 'chair' then 1 when 'vice_chair' then 2 when 'ranking' then 3 else 4 end, cm.name`,
    [personIds],
  );
  for (const r of rows) {
    const list = out.get(r.personId) ?? [];
    list.push({ committeeId: r.committeeId, name: r.name, role: r.role, chamberName: r.chamberName, adapter: r.adapter });
    out.set(r.personId, list);
  }
  return out;
}

export type MemberVote = {
  personId: string;
  voteId: string;
  votedOn: string;
  motion: string;
  position: string;
  billId: string | null;
  billIdentifier: string | null;
  billPath: string | null;
  result: "pass" | "fail" | null;
  adapter: string | null;
};

export const BILL_PATH = `case when b.id is null then null else
  '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number end`;

/**
 * Each person's most recent recorded votes, newest first, `per` each. For each chamber the person
 * holds or held a seat in, and its legislature's joint chamber (whose roll calls the cast linker
 * links to members of either chamber), the read walks that chamber's standing roll calls newest first
 * (votes_chamber_roll_calls) and keeps the first `per` the person has a cast in, then keeps the
 * newest `per` of those across chambers. Only those rows are joined to their bills and runs, so a
 * member with thousands of casts reads a few dozen roll calls, not every cast (K-192).
 *
 * The pick reads only index columns: the roll call's date, time, and id from votes_chamber_roll_calls
 * and the person's cast from vote_casts_person_lookup, both index-only. When the planner matches
 * all the person's casts against all the chamber's roll calls (a long-serving or former member),
 * it reads two indexes in order instead of a heap page for every cast and roll call, which held
 * production for seconds (K-430, decision 0500). The motion, the result, and the position are read
 * for the picked rows only.
 */
export async function recentVotes(client: ClientBase, personIds: string[], per = 3): Promise<MemberVote[]> {
  if (personIds.length === 0) return [];
  const { rows } = await client.query<MemberVote>(
    `with picked as materialized (
       select pc.person_id, v.id, v.voted_on, v.voted_at, v.day_seq
         from (select distinct r.person_id, ch.id as chamber_id
                 from core.person_roles r
                 join core.chambers rc on rc.id = r.chamber_id
                 join core.chambers ch on ch.id = rc.id
                                       or (ch.jurisdiction_id = rc.jurisdiction_id and ch.kind = 'joint')
                where r.person_id = any($1::uuid[])) pc
        cross join lateral (
          select v.id, v.voted_on, v.voted_at, v.day_seq
            from core.votes v
            join core.vote_casts c on c.vote_id = v.id and c.person_id = pc.person_id
           where v.chamber_id = pc.chamber_id and v.removed_at is null and v.record_kind = 'roll_call'
             and not exists (select 1 from core.bills ab
                              where ab.id = v.bill_id and ab.classification && array['appointment'])
           order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
           limit $2) v
     ), ranked as (
       select p.*, row_number() over (partition by p.person_id order by p.voted_on desc, p.voted_at desc nulls last, p.day_seq desc nulls last, p.id desc) as n
         from picked p
     )
     select k.person_id as "personId", v.id as "voteId", v.voted_on as "votedOn", v.motion,
            c.position, b.id as "billId", ${billLabelSql()} as "billIdentifier", ${BILL_PATH} as "billPath",
            v.result, run.adapter
       from ranked k
       join core.votes v on v.id = k.id
       join core.vote_casts c on c.vote_id = k.id and c.person_id = k.person_id
       left join ingest.runs run on run.id = v.last_run_id
       left join core.bills b on b.id = v.bill_id
       left join core.jurisdictions j on j.id = b.jurisdiction_id
       left join core.sessions s on s.id = b.session_id
      where k.n <= $2
      order by "personId", k.voted_on desc, k.voted_at desc nulls last, k.day_seq desc nulls last, k.id desc`,
    [personIds, per],
  );
  return rows;
}

export type VoteGrid = {
  votes: {
    voteId: string;
    votedOn: string;
    motion: string;
    /** The stored motion kind, result, and counts, for a plain label (K-605, finding F19). */
    motionKind?: string;
    result?: "pass" | "fail" | null;
    aye?: number;
    nay?: number;
    billIdentifier: string | null;
    billPath: string | null;
    chamberId: string;
    chamberName: string;
  }[];
  casts: Map<string, Map<string, string>>;
  /** Every floor roll call in the session for these members, across all pages. */
  total: number;
  /** How many newer roll calls come before this page (0 on the first page). */
  skipped: number;
  /** The cursor for the next, older page: the last vote's id, or null on the last page. */
  older: string | null;
  sources: Source[];
};

/** The page size of the session grid: enough to read, small enough to render on a Worker. */
export const GRID_PAGE = 40;

// Floor roll calls in the newest session (per jurisdiction) where any of the members voted.
// $1 is the members' ids. Keyset order: newest day first, then time and source order (none last), then id.
// The sessions come from the members' casts through votes_session_of (K-440, decision 0498), so
// neither step reads the votes table: each session's roll calls are then read from
// votes_session_roll_calls (`offset 0` keeps Postgres from turning the lateral read back into a
// join). Before, Postgres read every vote twice, once for the sessions and once to match the casts.
const GRID_FROM = `
       from (select distinct on (s2.jurisdiction_id) s2.id from core.sessions s2
              where s2.id in (select v2.session_id from core.vote_casts c2 join core.votes v2 on v2.id = c2.vote_id
                               where c2.person_id = any($1::uuid[]))
              order by s2.jurisdiction_id, s2.start_date desc nulls last, s2.identifier desc) gs
       cross join lateral (
         select v.* from core.votes v
          where v.session_id = gs.id and v.removed_at is null and v.record_kind = 'roll_call' and v.committee_id is null
         offset 0) v
      where exists (select 1 from core.vote_casts c where c.vote_id = v.id and c.person_id = any($1::uuid[]))`;
const GRID_COLUMNS = (alias: string) =>
  `${alias}.voted_on, coalesce(${alias}.voted_at, '-infinity'::timestamptz), coalesce(${alias}.day_seq, -1), ${alias}.id`;
const GRID_KEY = (alias: string) => `(${GRID_COLUMNS(alias)})`;
const CURSOR_KEY = `(select ${GRID_COLUMNS("cv")} from core.votes cv where cv.id = $2::uuid)`;

/**
 * One page of the session's floor roll calls for these members, newest first, with each one's
 * vote. `before` is the `older` cursor of the page above; a cursor that names no vote gives an
 * empty page.
 */
export async function sessionVoteGrid(
  client: ClientBase,
  personIds: string[],
  opts: { before?: string | null; limit?: number } = {},
): Promise<VoteGrid> {
  const grid: VoteGrid = { votes: [], casts: new Map(), total: 0, skipped: 0, older: null, sources: [] };
  if (personIds.length === 0) return grid;
  const before = opts.before ?? null;
  const limit = opts.limit ?? GRID_PAGE;
  const counts = await client.query<{ total: number; skipped: number }>(
    `select count(*)::int as total,
            count(*) filter (where $2::uuid is not null and ${GRID_KEY("v")} >= ${CURSOR_KEY})::int as skipped
     ${GRID_FROM}`,
    [personIds, before],
  );
  grid.total = counts.rows[0]?.total ?? 0;
  grid.skipped = counts.rows[0]?.skipped ?? 0;
  if (grid.total === 0) return grid;
  const { rows } = await client.query<
    VoteGrid["votes"][number] & {
      casts: { personId: string; position: string }[] | null;
      adapter: string | null;
      jurisdictionId: string;
    }
  >(
    `select p.id as "voteId", p.voted_on as "votedOn", p.motion, p.motion_kind as "motionKind", p.result,
            (select count(*)::int from core.vote_casts c where c.vote_id = p.id and c.position = 'aye') as aye,
            (select count(*)::int from core.vote_casts c where c.vote_id = p.id and c.position = 'nay') as nay,
            ${billLabelSql()} as "billIdentifier",
            ${BILL_PATH} as "billPath", p.chamber_id as "chamberId", ch.name as "chamberName", run.adapter,
            ch.jurisdiction_id as "jurisdictionId",
            (select json_agg(json_build_object('personId', c.person_id, 'position', c.position))
               from core.vote_casts c where c.vote_id = p.id and c.person_id = any($1::uuid[])) as casts
       from (select v.* ${GRID_FROM}
               and ($2::uuid is null or ${GRID_KEY("v")} < ${CURSOR_KEY})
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
  for (const r of page) {
    const { casts, adapter, jurisdictionId, ...vote } = r;
    void adapter;
    void jurisdictionId;
    grid.votes.push(vote);
    grid.casts.set(r.voteId, new Map((casts ?? []).map((c) => [c.personId, c.position])));
  }
  grid.older = rows.length > limit ? page[page.length - 1]!.voteId : null;
  grid.sources = await sourcesFor(
    client,
    page.map((r) => r.adapter),
    page.map((r) => r.jurisdictionId),
  );
  return grid;
}

export type SponsoredBill = {
  billId: string;
  identifier: string;
  title: string;
  stage: string;
  lastActionOn: string | null;
  kind: string;
  abbr: string;
  path: string;
  adapter: string | null;
};

/** Bills this person is prime sponsor of, in bill-list order, after the bill id `after` if given. */
/** How many bills the person is prime sponsor of, for the pager's total. */
export async function countSponsoredBills(client: ClientBase, personId: string): Promise<number> {
  const { rows } = await client.query<{ n: number }>(
    `select count(*)::int as n from core.bill_sponsors sp
       join core.bills b on b.id = sp.bill_id and b.removed_at is null
      where sp.person_id = $1 and sp.removed_on is null and sp.kind = 'primary'`,
    [personId],
  );
  return rows[0]?.n ?? 0;
}

export async function sponsoredBills(
  client: ClientBase,
  personId: string,
  limit = 25,
  after: string | null = null,
): Promise<SponsoredBill[]> {
  const { rows } = await client.query<SponsoredBill>(
    `select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, b.stage,
            b.last_action_on as "lastActionOn", sp.kind, j.abbr, ${BILL_PATH} as path, run.adapter
       from core.bill_sponsors sp
       join core.bills b on b.id = sp.bill_id and b.removed_at is null
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
       left join ingest.runs run on run.id = b.last_run_id
      where sp.person_id = $1 and sp.removed_on is null and sp.kind = 'primary'
        and ($3::uuid is null or ${billAfter("b", 3)})
      order by ${billOrder("b")}
      limit $2`,
    [personId, limit, after],
  );
  return rows;
}

export type Scores = {
  /** The session the scores cover: the voting record's session when a figure links to its roll calls. */
  sessionId: string;
  sessionName: string;
  /** The session's identifier, for a link to the bill list ("2025-2026"). */
  sessionIdentifier: string;
  idealPoint: number | null;
  partyUnity: number | null;
  missedVoteRate: number | null;
  bipartisanCosponsorRate: number | null;
  /** The model that computed the scores, and when it was trained: the panel's source line. */
  modelName: string;
  modelVersion: string;
  trainedAt: Date;
};

/** The newest ml.legislator_scores row for the person, from the newest model. */
export async function scoresFor(client: ClientBase, personId: string): Promise<Scores | null> {
  const { rows } = await client.query<Scores>(
    `select s.id as "sessionId", s.name as "sessionName", s.identifier as "sessionIdentifier", ls.ideal_point as "idealPoint", ls.party_unity as "partyUnity",
            ls.missed_vote_rate as "missedVoteRate", ls.bipartisan_cosponsor_rate as "bipartisanCosponsorRate",
            m.name as "modelName", m.version as "modelVersion", m.trained_at as "trainedAt"
       from ml.legislator_scores ls
       join core.sessions s on s.id = ls.session_id
       join ml.models m on m.id = ls.model_id
      where ls.person_id = $1
      order by s.start_date desc nulls last, m.trained_at desc
      limit 1`,
    [personId],
  );
  return rows[0] ?? null;
}

/**
 * "District 34" for a state chamber, "California's 33rd Congressional District" for the House,
 * "At large" (or "Alaska, at large") for an at-large seat.
 */
export function districtLabel(m: Pick<Member, "kind" | "district" | "seatLabel">): string {
  if (m.kind === "us-senate") return m.seatLabel ?? "";
  if (!m.district) return m.seatLabel ?? "";
  return chamberDistrictLabel(m.kind, m.district);
}

/** Whole years since a date, for "in office since 2019 (7 years)". */
export function yearsSince(date: string, now = new Date()): number {
  const [y, m, d] = date.split("-").map(Number);
  let years = now.getUTCFullYear() - y!;
  if (now.getUTCMonth() + 1 < m! || (now.getUTCMonth() + 1 === m! && now.getUTCDate() < d!)) years -= 1;
  return Math.max(years, 0);
}

/**
 * The legislatures, of those given, whose sponsor records are not loaded: the newest session with
 * bills has bills, but none of their sponsor rows is linked to a member. A member there shows "0
 * bills sponsored" only because the load has not matched the names yet (UI test 2026-11-25, F-04;
 * decision 0115), so the page says the records are not loaded instead of 0. A legislature with no
 * bills at all is left out: its pages already say it has no bills.
 */
export async function sponsorsNotLoaded(client: ClientBase, jurisdictionIds: string[]): Promise<Set<string>> {
  const ids = [...new Set(jurisdictionIds)];
  if (ids.length === 0) return new Set();
  const { rows } = await client.query<{ id: string }>(
    `select j.id from unnest($1::text[]) j(id)
       cross join lateral (
         select s.id from core.sessions s
          where s.jurisdiction_id = j.id
            and exists (select 1 from core.bills b where b.session_id = s.id and b.removed_at is null)
          order by coalesce(s.start_date, case when s.identifier ~ '^[0-9]{4}' then make_date(left(s.identifier, 4)::int, 1, 1) end)
                   desc nulls last, s.identifier desc limit 1) newest
      where not exists (
        select 1 from core.bills b join core.bill_sponsors sp on sp.bill_id = b.id
         where b.session_id = newest.id and b.removed_at is null
           and sp.person_id is not null and sp.removed_on is null)`,
    [ids],
  );
  return new Set(rows.map((r) => r.id));
}
