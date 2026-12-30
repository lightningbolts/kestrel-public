// Comparing a topic across legislatures (K-951): bill counts by legislature, session window,
// chamber, and status; code-heading counts; and the rows behind one number. Reads only core and
// ml, in the caller's public read-only transaction. Every value is a bound parameter.
import type { ClientBase } from "pg";
import { BILL_PATH_SQL, LEGISLATURE_KINDS } from "@/lib/data/public";
import { BUILTIN_CODES, statutePath } from "@/lib/data/statutes";
import { PIP_STAGES } from "@/lib/stages";
import { searchBillText, type TextHit } from "@/lib/data/textSearch";
import { billsQuery, type TopicPart } from "@/lib/topics/interpret";
import { collides, stemCollisionCondition } from "@/lib/data/stemCollision";

const ACTIVE_STAGES: readonly string[] = PIP_STAGES.filter((s) => s !== "enacted");

/** `b.search @@ query` for a topic, with the housing/house collision check when it applies. */
export function billSearchMatch(q: string, query: string): string {
  const base = `b.search @@ ${query}`;
  return collides(q) ? `(${base} and ${stemCollisionCondition("b", query)})` : base;
}
const ENDED_STAGES: readonly string[] = ["vetoed", "dead"];

export type Group = "enacted" | "open" | "ended";

/** Which bucket a bill belongs in: enacted always; open while its session runs; else ended. */
export function groupOf(stage: string, sessionOpen: boolean): Group {
  if (stage === "enacted") return "enacted";
  if (stage === "vetoed" || stage === "dead") return "ended";
  return sessionOpen ? "open" : "ended";
}

export type SessionDates = {
  identifier?: string | null;
  startDate?: string | Date | null;
  endDate?: string | Date | null;
  parentEndDate?: string | Date | null;
  start_date?: string | Date | null;
  end_date?: string | Date | null;
  parent_end_date?: string | Date | null;
};

function dateString(value: string | Date | null | undefined): string | null {
  if (value === null || value === undefined) return null;
  if (value instanceof Date) return value.toISOString().slice(0, 10);
  const s = String(value);
  const m = /^(\d{4}-\d{2}-\d{2})/.exec(s);
  return m ? m[1]! : null;
}

function yearOfDate(value: string | Date | null | undefined): number | null {
  const d = dateString(value);
  if (!d) return null;
  const y = Number(d.slice(0, 4));
  return Number.isFinite(y) ? y : null;
}

function firstYear(identifier: string | null | undefined): number | null {
  const m = /(?<!\d)(\d{4})(?!\d)/.exec(identifier ?? "");
  return m ? Number(m[1]) : null;
}

/** The two-year period containing the session's start year, odd to even: "2025-2026". */
export function windowOf(session: SessionDates): string | null {
  const year =
    yearOfDate(session.startDate ?? session.start_date) ?? firstYear(session.identifier ?? null);
  if (year === null) return null;
  const start = year % 2 === 0 ? year - 1 : year;
  return `${start}-${start + 1}`;
}

function lastYearEnd(identifier: string | null | undefined): string | null {
  const years = [...(identifier ?? "").matchAll(/(?<!\d)(\d{4})(?!\d)/g)].map((m) => Number(m[1]));
  if (years.length === 0) return null;
  const year = years[years.length - 1]!;
  return `${String(year).padStart(4, "0")}-12-31`;
}

function todayString(today: string | Date): string {
  if (today instanceof Date) return today.toISOString().slice(0, 10);
  return dateString(today) ?? String(today).slice(0, 10);
}

function sessionIsOver(session: SessionDates, today: string): boolean {
  const end =
    dateString(session.endDate ?? session.end_date) ??
    dateString(session.parentEndDate ?? session.parent_end_date) ??
    lastYearEnd(session.identifier);
  if (!end) return false;
  return end < today;
}

export type CubeCell = {
  abbr: string;
  window: string | null;
  chamber: "lower" | "upper" | "other";
  group: Group;
  bills: number;
  latest: string | null;
};

export type LoadedLegislature = { abbr: string; name: string; kind: string; timeZone: string };
export type TopicCube = { cells: CubeCell[]; windows: string[]; loaded: LoadedLegislature[]; /** When a kept count was made (K-1093). */ readAt?: string };

type SessionJson = {
  id: string;
  identifier: string;
  startDate: string | null;
  endDate: string | null;
  parentEndDate: string | null;
};

type ChamberJson = { id: string; kind: string };
type JurisdictionJson = LoadedLegislature & { id: string };

function chamberKind(kind: string | undefined): "lower" | "upper" | "other" {
  if (kind === "lower") return "lower";
  if (kind === "upper") return "upper";
  return "other";
}

function maxDate(a: string | null, b: string | null): string | null {
  if (!a) return b;
  if (!b) return a;
  return a >= b ? a : b;
}

/**
 * Every legislature's counts for one bill query, grouped by legislature, session, origin chamber,
 * and stage in one bitmap scan, then described by a second small read of sessions, chambers, and
 * jurisdictions. Plain JSON values only: the page caches the result with sharedRead.
 */
export async function topicCube(
  client: ClientBase,
  billsQuery: string,
  today: string | Date = new Date().toISOString().slice(0, 10),
): Promise<TopicCube> {
  // The bitmap scan visits about one table page a match. Asked for ahead, they do not wait for one
  // another (K-1052; textSearch.ts does the same). A word on 30,000 bills, not read lately, took more
  // than 8 s, so its first reader got no counts at all (K-1093).
  await client.query("set local statement_timeout = '18s'; set local effective_io_concurrency = 64");
  const match = billSearchMatch(billsQuery, "websearch_to_tsquery('english', $1)");
  const grouped = await client.query<{
    jurisdiction_id: string;
    session_id: string;
    origin_chamber_id: string | null;
    stage: string;
    bills: number;
    latest: string | null;
  }>(
    `select b.jurisdiction_id, b.session_id, b.origin_chamber_id, b.stage,
            count(*)::int as bills,
            to_char(max(b.last_action_on), 'YYYY-MM-DD') as latest
       from core.bills b
      where b.removed_at is null
        and ${match}
      group by b.jurisdiction_id, b.session_id, b.origin_chamber_id, b.stage`,
    [billsQuery],
  );

  const sessionIds = [...new Set(grouped.rows.map((r) => r.session_id))];
  const chamberIds = [
    ...new Set(grouped.rows.map((r) => r.origin_chamber_id).filter((id): id is string => id !== null)),
  ];
  const second = await client.query<{
    sessions: SessionJson[];
    chambers: ChamberJson[];
    jurisdictions: JurisdictionJson[];
  }>(
    `select
       coalesce((
         select json_agg(json_build_object(
           'id', s.id, 'identifier', s.identifier,
           'startDate', s.start_date, 'endDate', s.end_date,
           'parentEndDate', p.end_date) order by s.id)
           from core.sessions s
           left join core.sessions p on p.id = s.parent_id
          where s.id = any($1::uuid[])
       ), '[]'::json) as sessions,
       coalesce((
         select json_agg(json_build_object('id', c.id, 'kind', c.kind))
           from core.chambers c
          where c.id = any($2::text[])
       ), '[]'::json) as chambers,
       coalesce((
         select json_agg(json_build_object(
           'id', j.id, 'abbr', j.abbr, 'name', j.name,
           'kind', j.kind, 'timeZone', j.timezone)
           order by (j.kind = 'federal') desc, j.name)
           from core.jurisdictions j
          where j.${LEGISLATURE_KINDS}
            and exists (
              select 1 from core.bills b
               where b.jurisdiction_id = j.id and b.removed_at is null)
       ), '[]'::json) as jurisdictions`,
    [sessionIds, chamberIds],
  );

  const sessions = new Map(second.rows[0]?.sessions.map((s) => [s.id, s]) ?? []);
  const chambers = new Map(second.rows[0]?.chambers.map((c) => [c.id, c]) ?? []);
  const jurisdictions = new Map(second.rows[0]?.jurisdictions.map((j) => [j.id, j]) ?? []);
  const todayText = todayString(today);

  const byCell = new Map<string, CubeCell>();
  for (const row of grouped.rows) {
    const jurisdiction = jurisdictions.get(row.jurisdiction_id);
    const session = sessions.get(row.session_id);
    if (!jurisdiction || !session) continue;
    const open = !sessionIsOver(session, todayText);
    const group = groupOf(row.stage, open);
    const chamber = row.origin_chamber_id
      ? chamberKind(chambers.get(row.origin_chamber_id)?.kind)
      : "other";
    const window = windowOf(session);
    const key = [jurisdiction.abbr, window ?? "", chamber, group].join("\u0001");
    const existing = byCell.get(key);
    if (existing) {
      existing.bills += row.bills;
      existing.latest = maxDate(existing.latest, row.latest);
    } else {
      byCell.set(key, {
        abbr: jurisdiction.abbr,
        window,
        chamber,
        group,
        bills: row.bills,
        latest: row.latest,
      });
    }
  }

  const chamberOrder = { lower: 0, upper: 1, other: 2 } as const;
  const groupOrder = { enacted: 0, open: 1, ended: 2 } as const;
  const cells = [...byCell.values()].sort(
    (a, b) =>
      a.abbr.localeCompare(b.abbr) ||
      (a.window ?? "").localeCompare(b.window ?? "") ||
      chamberOrder[a.chamber] - chamberOrder[b.chamber] ||
      groupOrder[a.group] - groupOrder[b.group],
  );
  const windows = [
    ...new Set(cells.map((c) => c.window).filter((w): w is string => w !== null)),
  ].sort((a, b) => b.localeCompare(a));
  const loaded = (second.rows[0]?.jurisdictions ?? []).map((j) => ({
    abbr: j.abbr,
    name: j.name,
    kind: j.kind,
    timeZone: j.timeZone,
  }));
  return { cells, windows, loaded };
}

export type StateRow = {
  abbr: string;
  name: string;
  kind: string;
  enacted: number;
  open: number;
  ended: number;
  total: number;
  latest: string | null;
  headings: number | null;
};

export type StateFilters = {
  window?: string;
  chamber?: "lower" | "upper";
  status?: Group;
};

export type StateSort = "enacted" | "open" | "recent" | "total" | "name";

export type HeadingCountInput =
  | { counts: { abbr: string; headings: number }[]; codes?: { abbr: string }[] }
  | readonly { abbr: string; headings: number }[];

/** One row per loaded legislature: counts, newest action, and matching code headings. */
export function stateRows(
  cube: Pick<TopicCube, "cells" | "loaded">,
  headings: HeadingCountInput,
  filters: StateFilters,
  sort: StateSort,
): StateRow[] {
  const list: readonly { abbr: string; headings: number }[] = Array.isArray(headings)
    ? (headings as readonly { abbr: string; headings: number }[])
    : (headings as { counts: { abbr: string; headings: number }[] }).counts;
  const headingByAbbr = new Map(list.map((c) => [c.abbr, c.headings] as const));
  const phraseResult = Array.isArray(headings)
    ? null
    : (headings as { codes?: { abbr: string }[] });
  const loadedCodes = phraseResult && Array.isArray(phraseResult.codes)
    ? new Set(phraseResult.codes.map((c) => c.abbr))
    : null;

  const cellsByAbbr = new Map<string, CubeCell[]>();
  for (const cell of cube.cells) {
    const list = cellsByAbbr.get(cell.abbr);
    if (list) list.push(cell);
    else cellsByAbbr.set(cell.abbr, [cell]);
  }

  const rows: StateRow[] = cube.loaded.map((leg) => {
    const counts = { enacted: 0, open: 0, ended: 0 };
    let latest: string | null = null;
    for (const cell of cellsByAbbr.get(leg.abbr) ?? []) {
      if (filters.window && cell.window !== filters.window) continue;
      if (filters.chamber && cell.chamber !== filters.chamber) continue;
      counts[cell.group] += cell.bills;
      if (!filters.status || cell.group === filters.status) {
        latest = maxDate(latest, cell.latest);
      }
    }
    const total = filters.status ? counts[filters.status] : counts.enacted + counts.open + counts.ended;
    const headingCount = headingByAbbr.has(leg.abbr)
      ? headingByAbbr.get(leg.abbr)!
      : loadedCodes?.has(leg.abbr)
        ? 0
        : null;
    return {
      abbr: leg.abbr,
      name: leg.name,
      kind: leg.kind,
      enacted: counts.enacted,
      open: counts.open,
      ended: counts.ended,
      total,
      latest,
      headings: headingCount,
    };
  });

  const byName = (a: StateRow, b: StateRow) =>
    a.name.localeCompare(b.name) || a.abbr.localeCompare(b.abbr);
  const compareRecent = (a: StateRow, b: StateRow) => {
    if (a.latest === b.latest) return 0;
    if (a.latest === null) return 1;
    if (b.latest === null) return -1;
    return a.latest < b.latest ? 1 : -1;
  };

  rows.sort((a, b) => {
    if (sort !== "name") {
      const aZero = a.total === 0;
      const bZero = b.total === 0;
      if (aZero !== bZero) return aZero ? 1 : -1;
    }
    let diff = 0;
    if (sort === "name") diff = 0;
    else if (sort === "enacted") diff = b.enacted - a.enacted;
    else if (sort === "open") diff = b.open - a.open;
    else if (sort === "total") diff = b.total - a.total;
    else if (sort === "recent") diff = compareRecent(a, b);
    return diff !== 0 ? diff : byName(a, b);
  });
  return rows;
}

export type TopicHeadings = {
  counts: { abbr: string; headings: number }[];
  /** `sections` is null when no count is stored yet. */
  codes: { abbr: string; sections: number | null; headed: boolean }[];
  missing: { abbr: string; name: string }[];
};

/**
 * Codes whose stored sections are under 5% headed, from measured production rows: Maryland has 36
 * headings among 37,372 nodes on 2026-12-22. No table stores a heading count, so this one known
 * code avoids scanning core.statute_nodes on each call.
 */
const UNHEADED_CODES = new Set(["md"]);

/** Matching code headings per legislature, the codes' sizes, and legislatures with no code loaded. */
export async function topicHeadings(
  client: ClientBase,
  headingsQuery: string,
): Promise<TopicHeadings> {
  let counts: { abbr: string; headings: number }[] = [];
  if (headingsQuery.trim()) {
    await client.query("set local effective_io_concurrency = 64");
    const found = await client.query<{ abbr: string; headings: number }>(
      `select j.abbr, count(*)::int as headings
         from core.statute_nodes n
         join core.jurisdictions j on j.id = n.jurisdiction_id
        where n.removed_at is null
          and to_tsvector('simple', n.heading) @@ to_tsquery('simple', $1)
        group by j.abbr
        order by j.abbr`,
      [headingsQuery],
    );
    counts = found.rows;
  }

  // A code counts as loaded when sections are stored: the registry row and the nightly count can
  // each lag behind (Arizona and Maine on 2026-12-22).
  const { rows: codeRows } = await client.query<{ abbr: string; name: string; loaded: boolean; sections: number | null }>(
    `select j.abbr, j.name,
            exists (select 1 from core.statute_nodes n
                     where n.jurisdiction_id = j.id and n.removed_at is null) as loaded,
            nullif(greatest(l.code_sections, c.section_count, 0), 0)::int as sections
       from core.jurisdictions j
       left join core.statute_codes c on c.jurisdiction_id = j.id
       left join ml.law_counts l on l.jurisdiction_id = j.id
      where j.${LEGISLATURE_KINDS}
        and exists (select 1 from core.bills b
                     where b.jurisdiction_id = j.id and b.removed_at is null)
      order by j.name`,
  );
  const codes = codeRows
    .filter((row) => row.loaded)
    .map((row) => ({ abbr: row.abbr, sections: row.sections, headed: !UNHEADED_CODES.has(row.abbr) }));
  const missing = codeRows.filter((row) => !row.loaded).map(({ abbr, name }) => ({ abbr, name }));

  return { counts, codes, missing };
}

export type TopicBillRow = {
  id: string;
  identifier: string;
  title: string;
  stage: string;
  group: Group;
  session: string;
  href: string;
  lastActionOn: string | null;
  lastAction?: string | null;
};

type SessionRow = {
  id: string;
  identifier: string;
  startDate: string | null;
  endDate: string | null;
  parentEndDate: string | null;
};

/**
 * The bills behind one number, using exactly the cube's predicate. The status and window filters
 * turn into the sessions and stages the cube groups, so the list and counts always agree.
 */
export async function topicBills(
  client: ClientBase,
  opts: {
    q: string;
    abbr: string;
    group?: Group;
    window?: string;
    chamber?: "lower" | "upper";
    page?: number;
    pageSize?: number;
    today: string | Date;
  },
): Promise<{ rows: TopicBillRow[]; total: number }> {
  const page = Math.max(1, Math.floor(opts.page ?? 1));
  const pageSize = Math.max(1, Math.floor(opts.pageSize ?? 25));
  const today = todayString(opts.today);

  const sessionRes = await client.query<SessionRow>(
    `select s.id, s.identifier,
            s.start_date::text as "startDate",
            s.end_date::text as "endDate",
            p.end_date::text as "parentEndDate"
       from core.sessions s
       left join core.sessions p on p.id = s.parent_id
      where s.jurisdiction_id in (
        select id from core.jurisdictions
         where abbr = $1 and ${LEGISLATURE_KINDS})`,
    [opts.abbr],
  );
  const sessions = sessionRes.rows.map((s) => ({
    row: s,
    window: windowOf(s),
    open: !sessionIsOver(s, today),
  }));
  const openById = new Map(sessions.map((s) => [s.row.id, s.open]));
  const eligible = opts.window ? sessions.filter((s) => s.window === opts.window) : sessions;
  const allIds = eligible.map((s) => s.row.id);
  const openIds = eligible.filter((s) => s.open).map((s) => s.row.id);
  const closedIds = eligible.filter((s) => !s.open).map((s) => s.row.id);

  const params: unknown[] = [];
  const p = (value: unknown) => {
    params.push(value);
    return `$${params.length}`;
  };
  const qParam = p(opts.q);
  const where = [
    "b.removed_at is null",
    billSearchMatch(opts.q, `websearch_to_tsquery('english', ${qParam})`),
    `b.jurisdiction_id in (select id from core.jurisdictions where abbr = ${p(opts.abbr)} and ${LEGISLATURE_KINDS})`,
  ];

  if (opts.window) where.push(`b.session_id = any(${p(allIds)}::uuid[])`);
  if (opts.group === "enacted") {
    where.push(`b.session_id = any(${p(allIds)}::uuid[])`);
    where.push(`b.stage = any(${p(["enacted"])}::text[])`);
  } else if (opts.group === "open") {
    where.push(`b.session_id = any(${p(openIds)}::uuid[])`);
    where.push(`b.stage = any(${p([...ACTIVE_STAGES])}::text[])`);
  } else if (opts.group === "ended") {
    where.push(
      `((b.session_id = any(${p(closedIds)}::uuid[]) and b.stage = any(${p([...ACTIVE_STAGES])}::text[]))` +
        ` or (b.session_id = any(${p(allIds)}::uuid[]) and b.stage = any(${p([...ENDED_STAGES])}::text[])))`,
    );
  }
  if (opts.chamber) {
    where.push(`b.origin_chamber_id in (select id from core.chambers where kind = ${p(opts.chamber)})`);
  }

  const countRes = await client.query<{ n: number }>(
    `select count(*)::int as n from core.bills b where ${where.join(" and ")}`,
    params,
  );
  const total = countRes.rows[0]?.n ?? 0;
  const offset = (page - 1) * pageSize;
  if (total === 0 || offset >= total) return { rows: [], total };

  const rowParams = [...params, pageSize, offset];
  const limitParam = `$${params.length + 1}`;
  const offsetParam = `$${params.length + 2}`;
  const result = await client.query<TopicBillRow & { sessionId: string; lastAction: string | null }>(
    `select b.id, b.identifier, coalesce(b.short_title, b.title) as title, b.stage,
            b.session_id as "sessionId", s.identifier as session,
            ${BILL_PATH_SQL} as href,
            to_char(b.last_action_on, 'YYYY-MM-DD') as "lastActionOn",
            (select a.description from core.bill_actions a
              where a.bill_id = b.id and a.removed_at is null
                and a.acted_on <= b.last_action_on
              order by a.acted_on desc, a.ordinal desc limit 1) as "lastAction"
       from core.bills b
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      where ${where.join(" and ")}
      order by (to_tsvector('english', coalesce(b.short_title, b.title))
                 @@ websearch_to_tsquery('english', ${qParam})) desc,
               ts_rank(b.search, websearch_to_tsquery('english', ${qParam}), 1) desc,
               b.last_action_on desc nulls last,
               b.id
      limit ${limitParam} offset ${offsetParam}`,
    rowParams,
  );
  const rows = result.rows.map((row) => {
    const { sessionId, ...rest } = row;
    return { ...rest, group: groupOf(row.stage, openById.get(sessionId) ?? true) };
  });
  return { rows, total };
}

export type TopicSectionRow = {
  id: string;
  cite: string;
  heading: string | null;
  kind: string;
  href: string;
};

/**
 * Full-text hits whose bill does not also match the main query: the panel says the title does not
 * hold the words, so bills already counted in the table are left out. One extra read excludes them.
 * It matches stems even for "housing" (K-1040): the text index holds only stems, so a bill that says
 * only "House" would otherwise leave the table and come back here as a false mention.
 */
export async function topicFulltext(
  client: ClientBase,
  opts: { q: string; mainQuery: string; pageSize?: number; since?: readonly (string | null)[] },
): Promise<{ hits: TextHit[] }> {
  const pageSize = Math.max(1, Math.floor(opts.pageSize ?? 25));
  const result = await searchBillText({ client }, { q: opts.q, pageSize, since: opts.since });
  if (result.hits.length === 0) return { hits: [] };
  const ids = result.hits.map((hit) => hit.billId);
  const main = await client.query<{ id: string }>(
    `select b.id
       from core.bills b
      where b.id = any($1::uuid[])
        and b.removed_at is null
        and b.search @@ websearch_to_tsquery('english', $2)`,
    [ids, opts.mainQuery],
  );
  const matched = new Set(main.rows.map((row) => row.id));
  return { hits: result.hits.filter((hit) => !matched.has(hit.billId)) };
}

export type TopicSideBill = TopicBillRow;
export type TopicSideSection = TopicSectionRow;

export type TopicStateSide = {
  abbr: string;
  name: string;
  kind: string;
  timeZone: string;
  enacted: number;
  open: number;
  ended: number;
  latest: string | null;
  headings: number | null;
  headed: boolean;
  bills: TopicSideBill[];
  sections: TopicSideSection[];
};

/**
 * One state's side-by-side column (K-951): its counts under the filters, newest action, top five
 * bills and top five matching code headings, all in one statement. Reads only core in the caller's
 * read-only transaction.
 */
export async function topicStateSide(
  client: ClientBase,
  opts: {
    q: string;
    headingsQuery: string;
    abbr: string;
    filters?: StateFilters;
    today: string | Date;
  },
): Promise<TopicStateSide | null> {
  const today = todayString(opts.today);
  const filters = opts.filters ?? {};
  const match = billSearchMatch(opts.q, "websearch_to_tsquery('english', $2)");
  const { rows } = await client.query<{
    jur: { id: string; abbr: string; name: string; kind: string; timeZone: string } | null;
    sessions: SessionJson[];
    cells: {
      sessionId: string;
      originChamberId: string | null;
      stage: string;
      bills: number;
      latest: string | null;
      chamber: "lower" | "upper" | "other";
    }[];
    bills: (TopicBillRow & { sessionId: string })[];
    headings: { id: string; cite: string; heading: string | null; kind: string }[];
    headingTotal: number;
    codeLoaded: boolean;
    slugPrefix: string | null;
  }>(
    `with j as (
       select id, abbr, name, kind, timezone
         from core.jurisdictions
        where abbr = $1 and ${LEGISLATURE_KINDS}
     ),
     sess as (
       select s.id, s.identifier,
              s.start_date::text as "startDate",
              s.end_date::text as "endDate",
              p.end_date::text as "parentEndDate",
              case
                when s.start_date is not null then extract(year from s.start_date)::int
                else nullif(substring(s.identifier from '([0-9]{4})'), '')::int
              end as start_year,
              coalesce(
                s.end_date,
                p.end_date,
                (select make_date((m.match)[1]::int, 12, 31)
                   from regexp_matches(s.identifier, '([0-9]{4})', 'g') with ordinality as m(match, ord)
                  order by m.ord desc limit 1)
              ) as end_date
         from core.sessions s
         join j on s.jurisdiction_id = j.id
         left join core.sessions p on p.id = s.parent_id
     ),
     sess_calc as (
       select sess.*,
              case
                when start_year is null then null
                when start_year % 2 = 0 then (start_year - 1)::text || '-' || start_year::text
                else start_year::text || '-' || (start_year + 1)::text
              end as win,
              (end_date is null or end_date >= $4::date) as is_open
         from sess
     ),
     cells as (
       select b.session_id as "sessionId", b.origin_chamber_id as "originChamberId",
              b.stage, count(*)::int as bills,
              to_char(max(b.last_action_on), 'YYYY-MM-DD') as latest,
              case when ch.kind = 'lower' then 'lower' when ch.kind = 'upper' then 'upper' else 'other' end as chamber
         from core.bills b
         join j on b.jurisdiction_id = j.id
         join sess_calc sc on sc.id = b.session_id
         left join core.chambers ch on ch.id = b.origin_chamber_id
        where b.removed_at is null
          and ${match}
        group by b.session_id, b.origin_chamber_id, b.stage, ch.kind
     ),
     top_bills as (
       select b.id, b.identifier, coalesce(b.short_title, b.title) as title, b.stage,
              b.session_id as "sessionId", sc.identifier as session,
              ${BILL_PATH_SQL} as href,
              to_char(b.last_action_on, 'YYYY-MM-DD') as "lastActionOn",
              (select a.description from core.bill_actions a
                where a.bill_id = b.id and a.removed_at is null
                  and a.acted_on <= b.last_action_on
                order by a.acted_on desc, a.ordinal desc limit 1) as "lastAction"
         from core.bills b
         join j on b.jurisdiction_id = j.id
         join sess_calc sc on sc.id = b.session_id
         join core.sessions s on s.id = b.session_id
        where b.removed_at is null
          and ${match}
          and ($5::text is null or sc.win = $5)
          and ($6::text is null or b.origin_chamber_id in (
                select c.id from core.chambers c
                 where c.jurisdiction_id = (select id from j) and c.kind = $6))
          and (
            $7::text is null
            or ($7 = 'enacted' and b.stage = 'enacted')
            or ($7 = 'open' and sc.is_open and b.stage not in ('enacted', 'vetoed', 'dead'))
            or ($7 = 'ended' and (b.stage in ('vetoed', 'dead')
                 or (not sc.is_open and b.stage not in ('enacted', 'vetoed', 'dead'))))
          )
        order by (to_tsvector('english', coalesce(b.short_title, b.title))
                   @@ websearch_to_tsquery('english', $2)) desc,
                 ts_rank(b.search, websearch_to_tsquery('english', $2), 1) desc,
                 b.last_action_on desc nulls last,
                 b.id
        limit 5
     ),
     heading_rows as (
       select n.id, n.cite, n.heading, n.level as kind
         from core.statute_nodes n
         join j on n.jurisdiction_id = j.id
        where n.removed_at is null
          and to_tsvector('simple', n.heading) @@ to_tsquery('simple', nullif($3, ''))
     ),
     top_headings as (
       select id, cite, heading, kind from heading_rows
        order by case when kind = 'section' then 1 else 0 end, cite, id
        limit 5
     )
     select
       (select json_build_object('id', id, 'abbr', abbr, 'name', name, 'kind', kind, 'timeZone', timezone) from j) as jur,
       (select coalesce(json_agg(json_build_object(
                 'id', id, 'identifier', identifier, 'startDate', "startDate",
                 'endDate', "endDate", 'parentEndDate', "parentEndDate")), '[]'::json)
          from sess_calc) as sessions,
       (select coalesce(json_agg(json_build_object(
                 'sessionId', "sessionId", 'originChamberId', "originChamberId",
                 'stage', stage, 'bills', bills, 'latest', latest, 'chamber', chamber)), '[]'::json)
          from cells) as cells,
       (select coalesce(json_agg(json_build_object(
                 'id', id, 'identifier', identifier, 'title', title, 'stage', stage,
                 'sessionId', "sessionId", 'session', session, 'href', href,
                 'lastActionOn', "lastActionOn", 'lastAction', "lastAction")), '[]'::json)
          from top_bills) as bills,
       (select coalesce(json_agg(json_build_object(
                 'id', id, 'cite', cite, 'heading', heading, 'kind', kind)), '[]'::json)
          from top_headings) as headings,
       (select count(*)::int from heading_rows) as "headingTotal",
       exists (select 1 from core.statute_nodes n join j on n.jurisdiction_id = j.id
                where n.removed_at is null) as "codeLoaded",
       (select slug_prefix from core.statute_codes c where c.abbr = $1 limit 1) as "slugPrefix"`,
    [
      opts.abbr,
      opts.q,
      opts.headingsQuery,
      today,
      filters.window ?? null,
      filters.chamber ?? null,
      filters.status ?? null,
    ],
  );
  const row = rows[0];
  if (!row?.jur) return null;
  const sessions = new Map(row.sessions.map((s) => [s.id, s]));
  const counts = { enacted: 0, open: 0, ended: 0 };
  let latest: string | null = null;
  for (const cell of row.cells) {
    const session = sessions.get(cell.sessionId);
    if (!session) continue;
    const win = windowOf(session);
    const open = !sessionIsOver(session, today);
    const group = groupOf(cell.stage, open);
    if (filters.window && win !== filters.window) continue;
    if (filters.chamber && cell.chamber !== filters.chamber) continue;
    counts[group] += cell.bills;
    if (!filters.status || group === filters.status) latest = maxDate(latest, cell.latest);
  }
  const headed = !UNHEADED_CODES.has(opts.abbr);
  const headings = row.codeLoaded ? (headed ? row.headingTotal : 0) : null;
  const code =
    row.slugPrefix !== null
      ? { slugPrefix: row.slugPrefix }
      : Object.hasOwn(BUILTIN_CODES, opts.abbr)
        ? BUILTIN_CODES[opts.abbr]!
        : null;
  const bills = row.bills.map(({ sessionId, ...b }) => {
    const session = sessions.get(sessionId);
    return {
      ...b,
      group: groupOf(b.stage, session ? !sessionIsOver(session, today) : true),
    };
  });
  const sections = row.headings.map((s) => ({
    ...s,
    href: statutePath(opts.abbr, s.cite, code?.slugPrefix),
  }));
  return {
    abbr: row.jur.abbr,
    name: row.jur.name,
    kind: row.jur.kind,
    timeZone: row.jur.timeZone,
    ...counts,
    latest,
    headings,
    headed,
    bills,
    sections,
  };
}

/** Matching code headings, containers before sections and then cite order. */
export async function topicSections(
  client: ClientBase,
  opts: { q: string; abbr: string; page?: number; pageSize?: number },
): Promise<{ rows: TopicSectionRow[]; total: number }> {
  const page = Math.max(1, Math.floor(opts.page ?? 1));
  const pageSize = Math.max(1, Math.floor(opts.pageSize ?? 25));
  if (!opts.q.trim()) return { rows: [], total: 0 };
  const codeRes = await client.query<{ abbr: string; slugPrefix: string }>(
    `select abbr, slug_prefix as "slugPrefix" from core.statute_codes where abbr = $1`,
    [opts.abbr],
  );
  const code =
    codeRes.rows[0] ??
    (Object.hasOwn(BUILTIN_CODES, opts.abbr) ? BUILTIN_CODES[opts.abbr]! : null);
  const where = [
    "n.removed_at is null",
    "to_tsvector('simple', n.heading) @@ to_tsquery('simple', $1)",
    `n.jurisdiction_id in (select id from core.jurisdictions where abbr = $2 and ${LEGISLATURE_KINDS})`,
  ];
  const params = [opts.q, opts.abbr];
  const countRes = await client.query<{ n: number }>(
    `select count(*)::int as n from core.statute_nodes n where ${where.join(" and ")}`,
    params,
  );
  const total = countRes.rows[0]?.n ?? 0;
  const offset = (page - 1) * pageSize;
  if (total === 0 || offset >= total) return { rows: [], total };
  const rowParams = [...params, pageSize, offset];
  const found = await client.query<{
    id: string;
    cite: string;
    heading: string | null;
    kind: string;
  }>(
    `select n.id, n.cite, n.heading, n.level as kind
       from core.statute_nodes n
      where ${where.join(" and ")}
      order by case when n.level = 'section' then 1 else 0 end,
               n.cite, n.id
      limit $${params.length + 1} offset $${params.length + 2}`,
    rowParams,
  );
  return {
    rows: found.rows.map((row) => ({
      ...row,
      href: statutePath(opts.abbr, row.cite, code?.slugPrefix),
    })),
    total,
  };
}

/**
 * Bills per part alone under the page's filters. Each count is summed from the part's own cube, so
 * it equals the total of the page its link opens.
 */
export async function partCounts(
  cubeOf: (billsQuery: string) => Promise<TopicCube>,
  parts: readonly TopicPart[],
  filters: StateFilters = {},
): Promise<{ key: string; bills: number }[]> {
  const out: { key: string; bills: number }[] = [];
  for (const part of parts) {
    const q = billsQuery([part]);
    let bills = 0;
    if (q) {
      const { cells } = await cubeOf(q);
      for (const cell of cells) {
        if (filters.window && cell.window !== filters.window) continue;
        if (filters.chamber && cell.chamber !== filters.chamber) continue;
        if (filters.status && cell.group !== filters.status) continue;
        bills += cell.bills;
      }
    }
    out.push({ key: part.key, bills });
  }
  return out;
}

export type HeldPeriod = { abbr: string; window: string };

/** The two-year periods each legislature's bills are held for: without them a gap in what is held would read as a rise or a fall (K-1205). */
export async function heldPeriods(client: ClientBase): Promise<HeldPeriod[]> {
  const { rows } = await client.query<SessionDates & { abbr: string }>(
    `select j.abbr, s.identifier, s.start_date::text as "startDate" from core.sessions s
       join core.jurisdictions j on j.id = s.jurisdiction_id
      where j.${LEGISLATURE_KINDS} and exists (select 1 from core.bills b where b.session_id = s.id and b.removed_at is null)`,
  );
  const seen = new Map(rows.flatMap((r) => { const window = windowOf(r); return window ? [[`${r.abbr} ${window}`, { abbr: r.abbr, window }] as const] : []; }));
  return [...seen.values()].sort((a, b) => a.window.localeCompare(b.window) || a.abbr.localeCompare(b.abbr));
}

export type Proposal = { id: string; abbr: string; identifier: string; title: string; path: string };

/** One bill of each legislature that a search finds: its newest that says so in the title, since a match in a long summary is often a bill about much else. */
export async function newestBills(client: ClientBase, q: string): Promise<Proposal[]> {
  await client.query("set local statement_timeout = '18s'");
  const { rows } = await client.query<Proposal>(
    `select x.id, j.abbr, x.identifier, x.title, x.path from (
       select distinct on (b.jurisdiction_id) b.id, b.jurisdiction_id, b.identifier, b.title, ${BILL_PATH_SQL} as path
         from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id join core.sessions s on s.id = b.session_id
        where b.removed_at is null and ${billSearchMatch(q, "websearch_to_tsquery('english', $1)")}
        order by b.jurisdiction_id, (to_tsvector('english', b.title) @@ websearch_to_tsquery('english', $1)) desc, b.last_action_on desc nulls last, b.id) x
       join core.jurisdictions j on j.id = x.jurisdiction_id order by j.abbr`,
    [q],
  );
  return rows;
}

export type Trend = { earlier: string; later: string; /** Legislatures whose bills are held for both. */ both: number; was: { bills: number; places: number }; now: { bills: number; places: number } };

/** Bills on one search in the two newest periods that most legislatures are held for, counting only those held for both. Null without two. */
export function trendOf(cube: Pick<TopicCube, "cells" | "loaded">, held: readonly HeldPeriod[]): Trend | null {
  const inPeriod = (w: string) => new Set(held.filter((h) => h.window === w).map((h) => h.abbr));
  const [later, earlier] = [...new Set(held.map((h) => h.window))].sort().reverse().filter((w) => inPeriod(w).size * 2 > cube.loaded.length);
  if (!later || !earlier) return null;
  const was = inPeriod(earlier);
  const both = new Set([...inPeriod(later)].filter((a) => was.has(a)));
  const of = (w: string) => {
    const cells = cube.cells.filter((c) => c.window === w && both.has(c.abbr));
    return { bills: cells.reduce((n, c) => n + c.bills, 0), places: new Set(cells.map((c) => c.abbr)).size };
  };
  return { earlier, later, both: both.size, was: of(earlier), now: of(later) };
}
