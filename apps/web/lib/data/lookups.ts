// The four precise public lookup reads (K-734, decision 0710): filtered bill search, exact
// grouped counts, vote comparison, and lobbying filings. They are the MCP tools' own reads and
// are also available to the assistant through the same ToolContext. Every statement filters in
// SQL, keys every page on an index, and caps what it sends (decision 0687, AGENTS.md rule 25).
import type { ClientBase } from "pg";
import { appointmentSql } from "@/lib/data/billLabel";
import {
  BILL_PATH_SQL,
  LEGISLATURE_KINDS,
  SORT_LIMIT,
  billListWhere,
  legislatureIdSql,
  type BillListFilters,
} from "@/lib/data/public";
import { isStage, stageLabel } from "@/lib/stages";
import { nameCase } from "@/lib/nameCase";

/** A bill lookup's filters, already validated and normalized by the tool. */
export type BillLookupFilters = {
  /** A person_id whose live sponsorship (primary or cosponsor) a bill must have. */
  sponsor: string | null;
  /** The stored stages a bill may have; null means any. */
  stages: string[] | null;
  /** A committee that acted on, voted on, or sponsored the bill. */
  committee: string | null;
  introducedFrom: string | null;
  introducedTo: string | null;
  lastActionFrom: string | null;
  lastActionTo: string | null;
  /** A dashboard bill-type group's classification values, or null. */
  classifications: string[] | null;
  /** A source bill type such as HB or SB, upper case, or null. */
  billType: string | null;
  /** Up to ten two-letter legislature codes, lower case; empty means every legislature. */
  states: string[];
  /** Free search words, or null. */
  query: string | null;
};

/** The keyset position of a bill: the order is last action (nulls last), identifier, then id. */
export type BillCursor = { date: string | null; identifier: string; id: string };

export type BillLookupRow = {
  id: string;
  identifier: string;
  title: string;
  state: string;
  jurisdiction: string;
  session: string;
  stage: string;
  billType: string;
  introducedOn: string | null;
  lastActionOn: string | null;
  lastAction: string | null;
  path: string;
  changedAt: Date;
};

/** A cap on a total we would not read a whole table to make exact. */
export const LOOKUP_TOTAL_CAP = 10_000;
/** Grouped counts return at most this many groups; the counts shown stay exact. */
export const LOOKUP_GROUPS_CAP = 200;

/** The bill list filters the lookup tools share. The sponsor role is "any": live prime or cosponsor. */
function asBillListFilters(f: BillLookupFilters): BillListFilters {
  return {
    abbrs: f.states,
    q: f.query,
    billTypes: f.classifications ?? undefined,
    stages: f.stages ?? undefined,
    sponsors: f.sponsor ? [f.sponsor] : undefined,
    sponsorRole: "any",
    from: f.lastActionFrom,
    to: f.lastActionTo,
  };
}

/**
 * The WHERE list for a bill lookup, built on the public list's own predicate so appointments,
 * search, dates, and legislatures behave as they do on /bills (decision 0624). `b` is
 * core.bills. The lookup-only filters (source bill type, committee, introduction dates) follow.
 */
function billLookupWhere(f: BillLookupFilters, params: unknown[]): string[] {
  const where = billListWhere(asBillListFilters(f), params);
  if (f.billType) {
    params.push(f.billType);
    where.push(`b.bill_type = $${params.length}`);
  }
  if (f.committee) {
    params.push(f.committee);
    const p = `$${params.length}`;
    where.push(
      `b.id in (
         select a.bill_id from core.bill_actions a
          where a.committee_id = ${p} and a.removed_at is null
         union
         select v.bill_id from core.votes v
          where v.committee_id = ${p} and v.removed_at is null and v.bill_id is not null
         union
         select sp.bill_id from core.bill_sponsors sp
          where sp.committee_id = ${p} and sp.removed_on is null)`,
    );
  }
  // Written on bills_list_introduced's own expression, so the range bounds that index (K-734
  // review). A bill with no introduction date has -infinity and no upper-bound range includes it.
  const introduced = "coalesce(b.introduced_on, '-infinity'::date)";
  if (f.introducedFrom) {
    params.push(f.introducedFrom);
    where.push(`${introduced} >= $${params.length}::date`);
  }
  if (f.introducedTo) {
    params.push(f.introducedTo);
    where.push(`b.introduced_on is not null and ${introduced} <= $${params.length}::date`);
  }
  return where;
}

/** True when the filters bound a read to a legislature or a date range. */
export function billLookupBounded(f: BillLookupFilters): boolean {
  return Boolean(
    f.states.length || f.introducedFrom || f.introducedTo || f.lastActionFrom || f.lastActionTo,
  );
}

const BILL_FROM = `from core.bills b
  join core.jurisdictions j on j.id = b.jurisdiction_id
  join core.sessions s on s.id = b.session_id`;

const BILL_KEY = "coalesce(b.last_action_on, '-infinity'::date)";
const BILL_ORDER = `${BILL_KEY} desc, b.identifier, b.id`;

const BILL_COLUMNS = `b.id, b.identifier, coalesce(b.short_title, b.title) as title, j.abbr as state,
  j.name as jurisdiction, s.name as session, b.stage, b.bill_type as "billType",
  b.introduced_on as "introducedOn", b.last_action_on as "lastActionOn",
  (select a.description from core.bill_actions a
    where a.bill_id = b.id and a.removed_at is null and a.acted_on <= b.last_action_on
    order by a.acted_on desc, a.ordinal desc limit 1) as "lastAction",
  ${BILL_PATH_SQL} as path, b.changed_at as "changedAt"`;

/** The columns the count-then-sort subquery materializes; the joins read the rest. */
const LIST_COLUMNS =
  "b.id, b.identifier, b.short_title, b.title, b.stage, b.introduced_on, b.last_action_on, " +
  "b.jurisdiction_id, b.session_id, b.bill_type, b.base_number, b.changed_at";

/**
 * One page of bills in latest-action order, starting strictly after `cursor` when given. The
 * filters are the public list's, so a rare filter is counted first and sorted from its own
 * matches instead of walking the order index (listBills, decision 0284). The cursor uses that
 * order's own form: a later identifier on the same date follows, earlier or equal rows do not.
 */
export async function findBills(
  client: ClientBase,
  filters: BillLookupFilters,
  cursor: BillCursor | null,
  limit: number,
): Promise<BillLookupRow[]> {
  const params: unknown[] = [];
  const where = billLookupWhere(filters, params);
  const { rows: counted } = await client.query<{ n: number }>(
    `select count(*)::int as n from (select 1 from core.bills b where ${where.join(" and ")}
       limit ${SORT_LIMIT + 1}) x`,
    params,
  );
  const sorted = (counted[0]?.n ?? 0) <= SORT_LIMIT;
  if (cursor) {
    params.push(cursor.date, cursor.identifier, cursor.id);
    const at = params.length - 2;
    where.push(
      `${BILL_KEY} <= coalesce($${at}::date, '-infinity'::date)
        and (${BILL_KEY} < coalesce($${at}::date, '-infinity'::date)
             or (b.identifier, b.id) > ($${at + 1}, $${at + 2}::uuid))`,
    );
  }
  params.push(limit);
  // The few matches are fetched once (materialized), then joined and sorted.
  const from = sorted
    ? `(with m as materialized (select ${LIST_COLUMNS} from core.bills b where ${where.join(" and ")})
        select * from m) b`
    : "core.bills b";
  const { rows } = await client.query<BillLookupRow>(
    `select ${BILL_COLUMNS} from ${from}
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      ${sorted ? "" : `where ${where.join(" and ")}`}
      order by ${BILL_ORDER} limit $${params.length}`,
    params,
  );
  return rows;
}

/**
 * The number of bills matching the filters, read no deeper than one past the cap: 10,001 rows at
 * most, so an unbounded count never becomes a table walk. `capped` says the true total is larger.
 */
export async function countBillTotal(
  client: ClientBase,
  filters: BillLookupFilters,
): Promise<{ total: number; capped: boolean }> {
  const params: unknown[] = [];
  const where = billLookupWhere(filters, params);
  params.push(LOOKUP_TOTAL_CAP + 1);
  const { rows } = await client.query<{ n: number }>(
    `select count(*)::int as n from (select 1 from core.bills b where ${where.join(" and ")}
       limit $${params.length}) x`,
    params,
  );
  const n = rows[0]?.n ?? 0;
  return n > LOOKUP_TOTAL_CAP ? { total: LOOKUP_TOTAL_CAP, capped: true } : { total: n, capped: false };
}

export type BillGroup = {
  groupBy: "stage" | "state" | "committee" | "sponsor_party" | "month";
  key: string;
  label: string;
  committeeId: string | null;
  count: number;
};

export type BillCounts = {
  total: number;
  groups: BillGroup[];
  groupsCapped: boolean;
  changedAt: Date | null;
};

/** True when the filters are only the facets ml.bill_facet_counts stores. */
function onlyByFacets(f: BillLookupFilters): boolean {
  return !(
    f.query ||
    f.sponsor ||
    f.committee ||
    f.billType ||
    f.introducedFrom ||
    f.introducedTo ||
    f.lastActionFrom ||
    f.lastActionTo
  );
}

function sqlConditions(alias: "c" | "b", f: BillLookupFilters, params: unknown[]): string[] {
  const conditions: string[] = [];
  // The appointment rule on ml rows and on bills alike (decision 0624).
  if (!(f.classifications ?? []).includes("appointment")) conditions.push(`not ${appointmentSql(alias)}`);
  if (f.states.length === 1) {
    // The same one legislature the bill filters read for one code (legislatureIdSql).
    conditions.push(`${alias}.jurisdiction_id = ${legislatureIdSql(push(params, f.states[0]))}`);
  } else if (f.states.length) {
    const n = push(params, f.states);
    conditions.push(
      `${alias}.jurisdiction_id = any(array(select id from core.jurisdictions
          where abbr = any(${n}::text[]) and ${LEGISLATURE_KINDS}))`,
    );
  }
  if (f.classifications?.length) {
    const n = push(params, f.classifications);
    conditions.push(`${alias}.classification && ${n}::text[]`);
  }
  if (f.stages?.length) {
    const n = push(params, f.stages);
    conditions.push(`${alias}.stage = any(${n}::text[])`);
  }
  return conditions;
}

function push(params: unknown[], value: unknown): string {
  params.push(value);
  return `$${params.length}`;
}

/**
 * Stage and state groupings from the stored facet counts (rule 25, as facetCountedBills does),
 * plus a live count of only the legislatures the dashboards job has not counted yet. The groups
 * and the total come from one statement; the total stays exact when the group rows are capped.
 */
async function facetGroups(
  client: ClientBase,
  f: BillLookupFilters,
  groupBy: "stage" | "state",
): Promise<BillCounts> {
  const params: unknown[] = [];
  const facet = sqlConditions("c", f, params);
  const live = sqlConditions("b", f, params);
  const key = groupBy === "stage" ? "c.stage" : "j.abbr";
  const liveKey = groupBy === "stage" ? "b.stage" : "j.abbr";
  const query = `
    with facet_groups as (
      select ${key} as key, sum(c.bills)::int as count, max(c.counted_at) as changed_at
        from ml.bill_facet_counts c
        join core.jurisdictions j on j.id = c.jurisdiction_id
       where j.${LEGISLATURE_KINDS}
         ${facet.length ? `and ${facet.join(" and ")}` : ""}
       group by 1),
    live_groups as (
      select ${liveKey} as key, count(*)::int as count, max(b.changed_at) as changed_at
        from core.bills b
        join core.jurisdictions j on j.id = b.jurisdiction_id
       where j.${LEGISLATURE_KINDS} and b.removed_at is null
         and not exists (select 1 from ml.bill_facet_counts c where c.jurisdiction_id = b.jurisdiction_id)
         ${live.length ? `and ${live.join(" and ")}` : ""}
       group by 1),
    all_groups as (
      select key, sum(count)::int as count, max(changed_at) as changed_at
        from (select * from facet_groups union all select * from live_groups) g
       group by key),
    stats as (select coalesce(sum(count), 0)::int as n, max(changed_at) as changed_at from all_groups)
    select g.key, g.count, g.changed_at, s.n as total, s.changed_at as "allChangedAt"
      from stats s left join all_groups g on true
     order by g.count desc nulls last, g.key asc nulls last
     limit $${params.length + 1}`;
  params.push(LOOKUP_GROUPS_CAP + 1);
  const { rows } = await client.query<{
    key: string | null;
    count: number | null;
    changed_at: Date | null;
    total: number;
    allChangedAt: Date | null;
  }>(query, params);
  return groupsFromRows(rows.filter((r) => r.key !== null), rows[0]?.total ?? 0, groupBy);
}

/**
 * Exact counts for the same filters, grouped by one field. Every group's count is a count of
 * distinct matching bills. A committee grouping counts a bill once for each committee that acted
 * on, voted on, or sponsored it, so its groups may add to more than the total; a bill with no
 * committee is in the "No committee" group. Stage and state groupings without other filters
 * read the stored facet counts. Grouped rows are capped at LOOKUP_GROUPS_CAP and the cap is
 * reported; the counts of the groups returned stay exact, and the total is computed alongside.
 */
export async function countBills(
  client: ClientBase,
  filters: BillLookupFilters,
  groupBy: BillGroup["groupBy"],
): Promise<BillCounts> {
  if ((groupBy === "stage" || groupBy === "state") && onlyByFacets(filters)) {
    return facetGroups(client, filters, groupBy);
  }
  const params: unknown[] = [];
  const where = billLookupWhere(filters, params);
  const matched = `with matched as (
    select b.id as bill_id, b.stage, b.introduced_on, b.jurisdiction_id, j.abbr as state, b.changed_at
      ${BILL_FROM} where ${where.join(" and ")})`;
  let sql: string;
  let fromGroups: string;
  if (groupBy === "stage" || groupBy === "state" || groupBy === "month") {
    const key =
      groupBy === "stage" ? "stage" : groupBy === "state" ? "state" : "to_char(introduced_on, 'YYYY-MM')";
    fromGroups = `${matched},
      grouped as (select ${key} as key, count(*)::int as count from matched group by 1)`;
    sql = `${fromGroups}
      select g.key, g.count, s.n as total, s."allChangedAt"
        from (select count(*)::int as n, max(changed_at) as "allChangedAt" from matched) s
        left join grouped g on true
       order by g.count desc nulls last, g.key asc nulls last
       limit $${params.length + 1}`;
  } else if (groupBy === "committee") {
    fromGroups = `${matched},
      links as (
        select m.bill_id, x.committee_id
          from matched m
          cross join lateral (
            select a.committee_id from core.bill_actions a
             where a.bill_id = m.bill_id and a.committee_id is not null and a.removed_at is null
            union
            select v.committee_id from core.votes v
             where v.bill_id = m.bill_id and v.committee_id is not null and v.removed_at is null
            union
            select sp.committee_id from core.bill_sponsors sp
             where sp.bill_id = m.bill_id and sp.committee_id is not null and sp.removed_on is null) x),
      grouped as (
        select c.id::text as key, c.id as "committeeId", c.name as label,
               count(distinct l.bill_id)::int as count
          from links l join core.committees c on c.id = l.committee_id
         group by c.id, c.name
        union all
        -- COPY: Neon
        select 'No committee' as key, null as "committeeId", 'No committee' as label,
               count(*)::int as count
          from matched m
         where not exists (select 1 from links l where l.bill_id = m.bill_id))`;
    sql = `${fromGroups}
      select g.key, g."committeeId", g.label, g.count, s.n as total, s."allChangedAt"
        from (select count(*)::int as n, max(changed_at) as "allChangedAt" from matched) s
        left join grouped g on true
       order by g.count desc nulls last, g.label asc nulls last
       limit $${params.length + 1}`;
  } else {
    // The first-listed primary sponsor's party in the bill's own legislature, at introduction.
    // A role that does not cover the introduction date leaves the bill "Unknown"; the latest role
    // is never used as a fallback (decision 0710).
    // COPY: Neon
    fromGroups = `${matched},
      grouped as (
        select coalesce(party.party, 'Unknown') as key, count(*)::int as count
          from matched m
          left join lateral (
            select pr.party
              from core.bill_sponsors sp
              join core.person_roles pr on pr.person_id = sp.person_id
              join core.chambers ch on ch.id = pr.chamber_id
             where sp.bill_id = m.bill_id and sp.kind = 'primary' and sp.removed_on is null
               and sp.person_id is not null and ch.jurisdiction_id = m.jurisdiction_id
               and pr.start_date <= coalesce(m.introduced_on, current_date)
               and (pr.end_date is null or pr.end_date > coalesce(m.introduced_on, current_date))
             order by sp.ordinal, pr.start_date desc
             limit 1) party on true
         group by 1)`;
    sql = `${fromGroups}
      select g.key, g.count, s.n as total, s."allChangedAt"
        from (select count(*)::int as n, max(changed_at) as "allChangedAt" from matched) s
        left join grouped g on true
       order by g.count desc nulls last, g.key asc nulls last
       limit $${params.length + 1}`;
  }
  params.push(LOOKUP_GROUPS_CAP + 1);
  const { rows } = await client.query<{
    key: string | null;
    label: string | null;
    committeeId: string | null;
    count: number | null;
    total: number;
    allChangedAt: Date | null;
  }>(sql, params);
  return groupsFromRows(rows.filter((r) => r.key !== null), rows[0]?.total ?? 0, groupBy);
}

function groupsFromRows(
  rows: { key: string | null; label?: string | null; committeeId?: string | null; count: number | null; allChangedAt?: Date | null }[],
  total: number,
  groupBy: BillGroup["groupBy"],
): BillCounts {
  const capped = rows.length > LOOKUP_GROUPS_CAP;
  const shown = rows.slice(0, LOOKUP_GROUPS_CAP);
  const groups: BillGroup[] = shown.map((r) => ({
    groupBy,
    // COPY: Neon
    key: r.key ?? "unknown",
    label:
      groupBy === "committee"
        ? // COPY: Neon
          (r.label ?? r.key ?? "No committee")
        : groupBy === "stage"
          ? // COPY: Neon
            isStage(r.key) ? stageLabel(r.key) : "Unknown"
          : // COPY: Neon
            (r.key ?? "Unknown"),
    committeeId: r.committeeId ?? null,
    count: r.count ?? 0,
  }));
  const changedAt = shown.reduce<Date | null>(
    (newest, r) => (r.allChangedAt && (!newest || r.allChangedAt > newest) ? r.allChangedAt : newest),
    null,
  );
  return { total, groups, groupsCapped: capped, changedAt };
}

// ---------------------------------------------------------------------------------------------
// Vote comparison

export type VoteComparisonOptions = {
  personId: string;
  /** The second person for a two-person comparison; null compares the first with their party. */
  otherPersonId: string | null;
  sessionId: string;
  /** How many disagreements (or breaks) to list; the counts stay full. */
  limit: number;
};

export type VoteComparisonRow = {
  voteId: string;
  votedOn: string;
  motion: string;
  result: string | null;
  identifier: string | null;
  billId: string | null;
  position: string;
  otherPosition: string | null;
  partyMajority: string | null;
};

export type VoteComparison = {
  session: { id: string; name: string; identifier: string };
  people: { id: string; name: string }[];
  /** The member's party in this session's legislature, or null when no role is stored. */
  party: string | null;
  /** The newest roll call compared, as a legislative date. */
  asOf: string | null;
  /** Aye and Nay only; every other position is counted in `otherPositions`. */
  summary: {
    shared: number;
    compared: number;
    agreed: number;
    disagreed: number;
    withParty: number;
    broke: number;
    eligible: number;
    noPartyMajority: number;
  };
  otherPositions: { personId: string; position: string; count: number }[];
  signatures: { personId: string; count: number }[];
  rollCalls: VoteComparisonRow[];
};

/** The session's name and identifier, or null when no session has that id. */
export async function voteSession(
  client: ClientBase,
  sessionId: string,
): Promise<{ id: string; name: string; identifier: string } | null> {
  const { rows } = await client.query<{ id: string; name: string; identifier: string }>(
    "select id, name, identifier from core.sessions where id = $1",
    [sessionId],
  );
  return rows[0] ?? null;
}

/** The people that exist among the given ids, in the order asked. */
export async function peopleByIds(
  client: ClientBase,
  ids: readonly string[],
): Promise<{ id: string; name: string }[]> {
  const { rows } = await client.query<{ id: string; name: string }>(
    "select id, full_name as name from core.people where id = any($1::uuid[])",
    [ids],
  );
  const byId = new Map(rows.map((r) => [r.id, r]));
  return ids.flatMap((id) => {
    const row = byId.get(id);
    return row ? [row] : [];
  });
}

/** The person's party in the session's legislature, from the latest role there. */
async function personParty(client: ClientBase, personId: string, sessionId: string): Promise<string | null> {
  const { rows } = await client.query<{ party: string | null }>(
    `select r.party
       from core.person_roles r
       join core.chambers c on c.id = r.chamber_id
      where r.person_id = $1
        and c.jurisdiction_id = (select jurisdiction_id from core.sessions where id = $2)
      order by (r.start_date <= current_date and (r.end_date is null or r.end_date > current_date)) desc,
               r.start_date desc
      limit 1`,
    [personId, sessionId],
  );
  return rows[0]?.party ?? null;
}

/** Non-Aye/Nay roll-call casts per person in the session; committee signatures stay separate. */
async function otherPositions(
  client: ClientBase,
  personIds: readonly string[],
  sessionId: string,
  signatures: boolean,
): Promise<{ personId: string; position: string; count: number }[]> {
  const { rows } = await client.query<{ personId: string; position: string; count: number }>(
    signatures
      ? `select c.person_id as "personId", c.position, count(*)::int as count
           from core.vote_casts c join core.votes v on v.id = c.vote_id
          where c.person_id = any($1::uuid[]) and v.session_id = $2 and v.removed_at is null
            and v.record_kind = 'committee_report'
          group by c.person_id, c.position order by 1, 2`
      : `select c.person_id as "personId", c.position, count(*)::int as count
           from core.vote_casts c join core.votes v on v.id = c.vote_id
          where c.person_id = any($1::uuid[]) and v.session_id = $2 and v.removed_at is null
            and v.record_kind = 'roll_call' and c.position not in ('aye', 'nay')
          group by c.person_id, c.position order by 1, 2`,
    [personIds, sessionId],
  );
  return rows;
}

/**
 * Two people's shared roll calls, or one person against their party majority. Only Aye and Nay
 * are compared; excused and every other roll-call position, and committee report signatures, are
 * returned as separate counts (AGENTS.md rule 9). A cast with no party majority (a tied party, or
 * an independent with no other cast) is counted in `noPartyMajority`, so every shared cast is
 * accounted for. The listed roll calls are the disagreements (or the breaks from party), newest
 * first, at most `limit`.
 */
export async function compareVotes(
  client: ClientBase,
  opts: VoteComparisonOptions,
  known?: {
    session: { id: string; name: string; identifier: string };
    people: { id: string; name: string }[];
  },
): Promise<VoteComparison | null> {
  const session = known?.session ?? (await voteSession(client, opts.sessionId));
  if (!session) return null;
  const ids = opts.otherPersonId ? [opts.personId, opts.otherPersonId] : [opts.personId];
  const people = known?.people ?? (await peopleByIds(client, ids));
  if (people.length !== ids.length) return null;
  const party = await personParty(client, opts.personId, opts.sessionId);

  const other = await otherPositions(client, ids, opts.sessionId, false);
  const signatures = await otherPositions(client, ids, opts.sessionId, true);

  if (opts.otherPersonId) {
    const { rows } = await client.query<{
      voteId: string;
      votedOn: string;
      motion: string;
      result: string | null;
      identifier: string | null;
      billId: string | null;
      aPosition: string;
      bPosition: string;
    }>(
      `with a as (
         select c.vote_id, c.position from core.vote_casts c
           join core.votes v on v.id = c.vote_id
          where c.person_id = $1 and v.session_id = $3 and v.removed_at is null
            and v.record_kind = 'roll_call'),
       b as (
         select c.vote_id, c.position from core.vote_casts c
           join core.votes v on v.id = c.vote_id
          where c.person_id = $2 and v.session_id = $3 and v.removed_at is null
            and v.record_kind = 'roll_call')
       select v.id as "voteId", v.voted_on as "votedOn", v.motion, v.result,
              b2.identifier, v.bill_id as "billId", a.position as "aPosition", b.position as "bPosition"
         from a join b using (vote_id)
         join core.votes v on v.id = a.vote_id
         left join core.bills b2 on b2.id = v.bill_id
        order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc`,
      [opts.personId, opts.otherPersonId, opts.sessionId],
    );
    const compared = rows.filter((r) => isAyeNay(r.aPosition) && isAyeNay(r.bPosition));
    const agreed = compared.filter((r) => r.aPosition === r.bPosition).length;
    const disagreed = compared.length - agreed;
    const listed = rows
      .filter((r) => isAyeNay(r.aPosition) && isAyeNay(r.bPosition) && r.aPosition !== r.bPosition)
      .slice(0, opts.limit ?? 50)
      .map<VoteComparisonRow>((r) => ({
        voteId: r.voteId,
        votedOn: r.votedOn,
        motion: r.motion,
        result: r.result,
        identifier: r.identifier,
        billId: r.billId,
        position: r.aPosition,
        otherPosition: r.bPosition,
        partyMajority: null,
      }));
    return {
      session,
      people,
      party,
      asOf: rows[0]?.votedOn ?? null,
      summary: {
        shared: rows.length,
        compared: compared.length,
        agreed,
        disagreed,
        withParty: 0,
        broke: 0,
        eligible: 0,
        noPartyMajority: 0,
      },
      otherPositions: other,
      signatures,
      rollCalls: listed,
    };
  }

  const flags = await client.query<{
    voteId: string;
    votedOn: string;
    motion: string;
    result: string | null;
    identifier: string | null;
    billId: string | null;
    position: string;
    partyMajority: string | null;
    broke: boolean;
  }>(
    `select f.vote_id as "voteId", f.voted_on as "votedOn", v.motion, v.result,
            b.identifier, f.bill_id as "billId", f.position, f.party_majority as "partyMajority",
            f.broke_with_party as broke
       from core.vote_cast_flags f
       join core.votes v on v.id = f.vote_id
       left join core.bills b on b.id = f.bill_id
      where f.person_id = $1 and f.session_id = $2
      order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc`,
    [opts.personId, opts.sessionId],
  );
  const ayeNay = flags.rows.filter((r) => isAyeNay(r.position));
  const eligible = ayeNay.filter((r) => r.partyMajority !== null);
  const noPartyMajority = ayeNay.length - eligible.length;
  const withParty = eligible.filter((r) => r.position === r.partyMajority).length;
  const broke = eligible.length - withParty;
  const listed = flags.rows
    .filter((r) => r.broke)
    .slice(0, opts.limit ?? 50)
    .map<VoteComparisonRow>((r) => ({
      voteId: r.voteId,
      votedOn: r.votedOn,
      motion: r.motion,
      result: r.result,
      identifier: r.identifier,
      billId: r.billId,
      position: r.position,
      otherPosition: null,
      partyMajority: r.partyMajority,
    }));
  return {
    session,
    people,
    party,
    asOf: flags.rows[0]?.votedOn ?? null,
    summary: {
      shared: flags.rows.length,
      compared: eligible.length,
      agreed: withParty,
      disagreed: broke,
      withParty,
      broke,
      eligible: eligible.length,
      noPartyMajority,
    },
    otherPositions: other,
    signatures,
    rollCalls: listed,
  };
}

function isAyeNay(position: string): boolean {
  return position === "aye" || position === "nay";
}

// ---------------------------------------------------------------------------------------------
// Lobbying filings

export type LobbyFilters = {
  /** An organization id, or words in the client's published name. */
  client: string | null;
  /** Words in the filer's or firm's published name. */
  filer: string | null;
  billId: string | null;
  /** An LDA issue code, upper case, as LDA.gov publishes it. */
  issue: string | null;
  periodFrom: string | null;
  periodTo: string | null;
};

export type LobbyRow = {
  id: string;
  state: string;
  jurisdiction: string;
  orgId: string | null;
  client: string;
  filer: string;
  periodStart: string;
  periodEnd: string;
  compensation: string | null;
  expenses: string | null;
  /** A pay range (decision 0861); a null `compensationHigh` beside a low end is "or more". */
  compensationLow: string | null;
  compensationHigh: string | null;
  /** Pay from a lobbying firm, already counted in the firm's own reports. */
  passedThrough: boolean;
  /** The bills a report names; `position` only where its source states one (SOURCE_STATES_POSITIONS). */
  positions: { session: string; type: string; number: number; position?: string; as_written?: string }[];
  subLobbyistPayments: string | null;
  income: string | null;
  subjects: string[];
  issues: string[];
  sourceUrl: string | null;
  sourceKey: string;
  reportId: string | null;
  changedAt: Date;
  filingUuid: string | null;
  filingType: string | null;
  documentUrl: string | null;
  postedAt: Date | null;
};

/** A LIKE pattern for a name search: the input's `\`, `%`, and `_` are literal. */
function likePattern(value: string): string {
  return `%${value.replace(/\\/g, "\\\\").replace(/%/g, "\\%").replace(/_/g, "\\_")}%`;
}

/**
 * Lobbying filings already stored: Washington PDC L-2 reports, federal LD-2 filings, and every
 * other state's reports or registrations (K-978), whose pay can be a range or not given. The
 * federal reports are also core.lobby_reports rows (written by the LDA store), so one read serves
 * both; the LDA filing joins in for its document link and filed amounts. A bill filter matches
 * only a report link whose evidence names this very report: a PDC source_key, or an LDA filing
 * behind the report. No testimony evidence, and no name from a testimony record, is selected
 * (AGENTS.md rule 11).
 */
export async function findLobbying(
  client: ClientBase,
  f: LobbyFilters,
  limit: number,
): Promise<LobbyRow[]> {
  const params: unknown[] = [];
  const where = ["r.removed_at is null"];
  if (f.client) {
    if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(f.client)) {
      params.push(f.client);
      where.push(`r.org_id = $${params.length}::uuid`);
    } else {
      params.push(likePattern(f.client));
      where.push(`r.client_name_raw ilike $${params.length} escape '\\'`);
    }
  }
  if (f.filer) {
    params.push(likePattern(f.filer));
    where.push(`r.lobbyist_name ilike $${params.length} escape '\\'`);
  }
  if (f.billId) {
    params.push(f.billId);
    where.push(
      `exists (select 1 from core.lobby_bill_links l
                where l.bill_id = $${params.length} and l.org_id = r.org_id
                  and l.period_start = r.period_start and l.via = 'report'
                  and (l.evidence->'reports' @> jsonb_build_array(jsonb_build_object('source_key', r.source_key))
                       or exists (select 1 from core.lda_filings lf
                                   where lf.report_id = r.id
                                     and exists (select 1
                                                   from jsonb_array_elements(coalesce(l.evidence->'filings', '[]'::jsonb)) e
                                                  where e->>'filing_uuid' = lf.filing_uuid::text))))`,
    );
  }
  if (f.issue) {
    params.push([f.issue]);
    where.push(`r.subjects @> $${params.length}::text[]`);
  }
  if (f.periodFrom) {
    params.push(f.periodFrom);
    where.push(`r.period_end >= $${params.length}::date`);
  }
  if (f.periodTo) {
    params.push(f.periodTo);
    where.push(`r.period_start <= $${params.length}::date`);
  }
  params.push(limit);
  const { rows } = await client.query<LobbyRow>(
    `select r.id, j.abbr as state, j.name as jurisdiction, r.org_id as "orgId",
            r.client_name_raw as client, r.lobbyist_name as filer,
            r.period_start as "periodStart", r.period_end as "periodEnd",
            r.compensation, r.expenses, r.sub_lobbyist_payments as "subLobbyistPayments",
            r.compensation_low as "compensationLow", r.compensation_high as "compensationHigh",
            r.passed_through as "passedThrough", r.positions,
            lf.income, r.subjects, r.issues, r.source_url as "sourceUrl", r.source_key as "sourceKey",
            r.report_id::text as "reportId", r.changed_at as "changedAt",
            lf.filing_uuid as "filingUuid", lf.filing_type as "filingType",
            lf.document_url as "documentUrl", lf.posted_at as "postedAt"
       from core.lobby_reports r
       join core.jurisdictions j on j.id = r.jurisdiction_id
       left join lateral (
         select f.filing_uuid, f.filing_type, f.document_url, f.posted_at, f.income
           from core.lda_filings f
          where f.report_id = r.id
          order by f.posted_at desc, f.filing_uuid desc limit 1) lf on true
      where ${where.join(" and ")}
      order by r.period_start desc, r.period_end desc, r.id
      limit $${params.length}`,
    params,
  );
  return rows.map((r) => ({ ...r, client: r.client && nameCase(r.client), filer: r.filer && nameCase(r.filer) }));
}
