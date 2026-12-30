// The public lobbying pages (K-939, decision 0840): Washington PDC and federal LDA lobbying, read
// only from the rollup tables the normalizer writes after each load (kestrel_ingest/lobbying/
// rollups.py), so no page adds up filings when a reader opens it (AGENTS.md rule 25). Every read
// here takes a public connection; nothing depends on a reader.
//
// Federal and Washington money are never added together: a period is a federal quarter or a
// Washington calendar year, and every figure belongs to one of the two.
//
// A federal or Washington disclosure names a bill but not a position on it, so nothing here says
// support or oppose for them. A position comes from testimony, shown as counts, or from a state whose
// reports state one (Colorado), shown as reported (K-978, decision 0875).
//
// A state's amounts can be exact, ranges, or not given (decision 0861); a range is never one figure
// here, and never sorts among exact amounts.
import type { ClientBase } from "pg";
import { BILL_PATH_SQL } from "@/lib/data/public";

/** A row without one column. */
function without<T extends object, K extends keyof T>(row: T, key: K): Omit<T, K> {
  const out = { ...row };
  delete out[key];
  return out;
}
import {
  LOBBY_CSV_CAP,
  LOBBY_PAGE_SIZE,
  LOBBY_PLACES,
  US_ID,
  amountKind,
  basisWords,
  billCountWords,
  filerKindLabel,
  filerNouns,
  isUuid,
  listedByFilers,
  namesBillsSql,
  notesOneReport,
  lobbyHref,
  orgHref,
  parseFilerKey,
  periodBillsSql,
  periodComplete,
  periodStarted,
  periodLabel,
  placeList,
  placeOfId,
  readsSpendingThrough,
  wholeSpendingYear,
  type AmountKind,
  type FilerKind,
  type LobbyPlace,
  type NamedPlace,
  type PlaceInfo,
  type ReportedPosition,
} from "@/lib/data/lobbyingLabels";

import { mayBeOneReport, oneKey, readOneReports, type OneReport } from "@/lib/data/lobbyingOneReport";
import { nameCase } from "@/lib/nameCase";

export * from "@/lib/data/lobbyingLabels";

export function likePattern(value: string): string {
  return `%${value.replace(/\\/g, "\\\\").replace(/%/g, "\\%").replace(/_/g, "\\_")}%`;
}

/** `orgs`: how many organizations named it that period; absent until the rollup refills the period (K-978). */
export type Issue = { code: string; label: string; reports: number; orgs?: number };
export type Change = { orgId: string; name: string; now: number | null; before: number | null };
export type PeriodTotals = {
  start: string;
  end: string;
  spend: number | null;
  /** A total that is a range (decision 0861): its two ends; `spendHigh` null is "or more". */
  spendLow: number | null;
  spendHigh: number | null;
  /** Reports that gave no amount; null where that is not counted (Congress, Washington). */
  noAmount: number | null;
  reports: number;
  orgs: number;
  filers: number;
  /** Null when Kestrel does not hold the bills of the period's session (periodBillsSql). */
  bills: number | null;
  /** Every reporting deadline has passed (the filing calendar, lobbyingLabels). */
  complete: boolean;
  /** At least one reporting deadline has fully passed, so the period holds real reports. */
  started: boolean;
};
export type JurisdictionPeriod = PeriodTotals & {
  issues: Issue[];
  changes: { basis: "quarter" | "year-to-date"; through: string; rows: Change[] } | null;
  readAt: Date | null;
  /** A rollup is writing this period now, so the list can be newer than the totals (K-978). */
  updating: boolean;
  /** The last day this year's and the year before's amounts cover, where a year is published in parts. */
  spendThrough?: string | null;
  priorThrough?: string | null;
};
export type Spender = {
  orgId: string;
  name: string;
  spend: number | null;
  spendLow: number | null;
  spendHigh: number | null;
  noAmount: number | null;
  basis: "lda-expenses" | "lda-income" | "pdc-l2" | "state-reports";
  income: number | null;
  expenses: number | null;
  employerTotal: number | null;
  reports: number;
  filers: number;
  /** Null when Kestrel does not hold the bills of the period's session (periodBillsSql). */
  bills: number | null;
  /** The one report that is more than half of `spend`, when there is one (lobbyingOneReport.ts). */
  one?: OneReport;
};
export type LobbyFilters = { place: string; period: string | null; q: string | null; issue: string | null; page: number };
export type Overview = {
  /** The place shown, from data (Washington and Congress always, other states once loaded). */
  place: PlaceInfo;
  /** Every place the Jurisdiction menu offers. */
  places: PlaceInfo[];
  periods: PeriodTotals[];
  /** What the place reports: exact amounts, ranges, or none. Null while it has no totals. */
  amounts: AmountKind | null;
  /** Some bill its reports name is matched (namesBillsSql). Null while it has no totals. */
  namesBills: boolean | null;
  period: JurisdictionPeriod | null;
  spenders: Spender[];
  total: number;
  page: number;
  /**
   * What the source table says when there are no totals: "none" (no source is registered), "unread"
   * (its loader has not finished a first read) or "read". Never a count of reports: that would read
   * core.lobby_reports, which has no index on its jurisdiction.
   */
  source: "none" | "unread" | "read";
  /** The source's newest finished read, for a place with no period to carry it. */
  readAt: Date | null;
};

/**
 * A period's figures; `bills` is the SQL of its count of bills. Whether it is complete comes from the
 * filing calendar (lobbyingLabels), not here.
 */
export const periodCols = (bills: string): string => `p.period_start::text as start, p.period_end::text as "end", p.spend::float8 as spend,
  p.spend_low::float8 as "spendLow", p.spend_high::float8 as "spendHigh", p.reports_no_amount as "noAmount",
  p.reports, p.orgs, p.filers, ${bills} as bills`;

/** A jurisdiction's id to its abbreviation and name: Washington and Congress, then every source's. */
export type Places = Map<string, { abbr: string; name: string }>;

/**
 * Each source's newest finished run (core.lobby_sources), with the jurisdiction it belongs to, so
 * any state added as data is named from its own rows (K-972). Washington and Congress keep the
 * names the site uses for them. What a source reports is read from its totals, so it is null, not
 * known, until its first rollup has written them.
 */
async function readTimes(client: ClientBase): Promise<{ sources: SourceRead[]; places: Places }> {
  const { rows } = await client.query<{ jid: string; abbr: string; name: string; adapter: string; readAt: string | null; registrations: boolean | null; namesBills: boolean | null }>(
    `select s.jurisdiction_id as jid, j.abbr, j.name, s.adapter, s.read_at as "readAt",
            t.registrations, ${namesBillsSql("s.jurisdiction_id")} as "namesBills"
       from core.lobby_sources s join core.jurisdictions j on j.id = s.jurisdiction_id
       left join lateral (
         select bool_and(p.spend is null and p.spend_low is null and coalesce(p.reports_no_amount >= p.reports, false)) as registrations
           from core.lobby_jurisdiction_periods p where p.jurisdiction_id = s.jurisdiction_id) t on true`,
  );
  const places: Places = new Map(Object.values(LOBBY_PLACES).map((p) => [p.id, { abbr: placeOfId(p.id)!, name: p.name }]));
  for (const r of rows) if (!places.has(r.jid)) places.set(r.jid, { abbr: r.abbr, name: r.name });
  return { sources: rows.map((r) => ({ j: places.get(r.jid)!.abbr, adapter: r.adapter, readAt: r.readAt, registrations: r.registrations, namesBills: r.namesBills })), places };
}

/** Rows with the place they belong to, by abbreviation. A jurisdiction with no source is left out,
 * never shown as Washington's (K-957). */
function inPlace<R extends { jid: string }>(rows: R[], places: Places): (Omit<R, "jid"> & { place: LobbyPlace })[] {
  return rows.flatMap((r) => {
    const place = places.get(r.jid)?.abbr;
    return place ? [{ ...without(r, "jid"), place }] : [];
  });
}

/** `bills` is the SQL of the count: a list of a place whose reports name none reads none. */
const spenderCols = (bills = periodBillsSql()): string => `p.org_id as "orgId", p.name, p.spend::float8 as spend, p.spend_low::float8 as "spendLow",
  p.spend_high::float8 as "spendHigh", p.reports_no_amount as "noAmount", p.basis, p.income::float8 as income,
  p.expenses::float8 as expenses, p.employer_total::float8 as "employerTotal", p.reports, p.filers, ${bills} as bills`;

/**
 * The order of a period's organizations, ties broken the same way every time. A place of ranges goes
 * by the low end, then the high end ("or more" first); a place of registrations by how many
 * lobbyists or firms are registered for the organization. Each stops at the page's last row through
 * an index of its own: lobby_org_periods_rank (K-982), _range_rank and _filers_rank (K-978).
 */
const ORDER: Record<AmountKind, string> = {
  exact: "p.spend desc nulls last, p.name, p.org_id",
  range: "coalesce(p.spend, p.spend_low) desc nulls last, coalesce(p.spend, p.spend_high) desc nulls first, p.name, p.org_id",
  none: "p.filers desc, p.name, p.org_id",
};

/** The rows of one period the filters keep. */
function spenderWhere(jid: string, start: string, f: Pick<LobbyFilters, "q" | "issue">): { where: string; params: unknown[] } {
  const params: unknown[] = [jid, start];
  const where = ["p.jurisdiction_id = $1", "p.period_start = $2::date"];
  if (f.q) {
    params.push(likePattern(f.q));
    where.push(`p.name ilike $${params.length} escape '\\'`);
  }
  if (f.issue && jid === US_ID) {
    params.push([f.issue]);
    where.push(`p.issues @> $${params.length}::text[]`);
  } else if (f.issue) {
    // A state's issue is its own words, and the rollup folds spellings that differ in capitals
    // (decision 0861), so an old link's spelling is read as the one the period's own list has. The
    // list is one row by key, and the filter still goes through the index on the issues.
    params.push(f.issue);
    where.push(`p.issues @> array[coalesce(
          (select i->>'code' from core.lobby_jurisdiction_periods t cross join lateral jsonb_array_elements(t.issues) i
            where t.jurisdiction_id = $1 and t.period_start = $2::date and lower(i->>'code') = lower($${params.length}) limit 1),
          $${params.length})]::text[]`);
  }
  return { where: where.join(" and "), params };
}

/**
 * How many spenders the filters keep. With none it is the period's stored count: a federal quarter
 * has some 18,000 organizations, and counting them read every row and could pass the time limit (K-982).
 */
async function countSpenders(client: ClientBase, jid: string, start: string, f: Pick<LobbyFilters, "q" | "issue">): Promise<number> {
  const { where, params } = spenderWhere(jid, start, f);
  const { rows } = await client.query<{ total: number }>(
    f.q || f.issue
      ? `select count(*)::int as total from core.lobby_org_periods p where ${where}`
      : `select p.orgs as total from core.lobby_jurisdiction_periods p where ${where}`,
    params,
  );
  return rows[0]?.total ?? 0;
}

/**
 * How many organizations the list has: the period's own count, or, with only an issue, the count
 * stored beside that issue, so neither counts a row (K-978). An issue outside the stored list, a
 * name, or a period no rollup has refilled yet is counted as before.
 */
async function listTotal(client: ClientBase, jid: string, start: string, f: Pick<LobbyFilters, "q" | "issue">, issues: Issue[]): Promise<number> {
  if (f.issue && !f.q) {
    const asked = f.issue;
    const stored = issues.find((i) => (jid === US_ID ? i.code === asked : i.code.toLowerCase() === asked.toLowerCase()));
    if (stored?.orgs !== undefined) return stored.orgs;
  }
  return countSpenders(client, jid, start, f);
}

/**
 * The spenders of one period with the filters, largest first: a page of them, or up to `limit`. No
 * count here, so `lobby_org_periods_rank` stops at the page's last row (K-982).
 */
async function spenders(
  client: ClientBase,
  jid: string,
  start: string,
  f: Pick<LobbyFilters, "q" | "issue">,
  amounts: AmountKind,
  namesBills: boolean | null,
  limit: number,
  offset: number,
): Promise<Spender[]> {
  const { where, params } = spenderWhere(jid, start, f);
  params.push(limit, offset);
  const { rows } = await client.query<Spender>(
    `select ${spenderCols(namesBills === false ? "null::int" : periodBillsSql("$1"))}
       from core.lobby_org_periods p
      where ${where}
      order by ${ORDER[amounts]}
      limit $${params.length - 1} offset $${params.length}`,
    params,
  );
  return rows;
}

/**
 * Every place the overview offers, as one scalar column of the query that already runs: Washington
 * and Congress always (the two the site was built on), then every other jurisdiction named by a
 * row of core.lobby_sources or of the rollup, with its name and its source's adapter from the data.
 */
const PLACES_SQL = `(select coalesce(jsonb_agg(jsonb_build_object('id', x.id, 'abbr', x.abbr, 'name', x.name, 'adapter', x.adapter)
                                              order by x.rank, x.name), '[]'::jsonb)
    from (select distinct on (j.id) j.id, j.abbr, j.name, s.adapter, 1 as rank
            from core.jurisdictions j
            left join core.lobby_sources s on s.jurisdiction_id = j.id
           where s.jurisdiction_id is not null
              or j.id in (select jurisdiction_id from core.lobby_jurisdiction_periods)
           order by j.id) x
   ) as places`;

const BUILT_IN: PlaceInfo[] = (["wa", "us"] as const).map((abbr) => ({
  id: LOBBY_PLACES[abbr]!.id,
  abbr,
  name: LOBBY_PLACES[abbr]!.name,
  adapter: LOBBY_PLACES[abbr]!.adapter,
}));

/** Washington and Congress first (under their own names), then the data's places by name. */
export function mergePlaces(found: PlaceInfo[]): PlaceInfo[] {
  const byId = new Map(found.map((p) => [p.id, p]));
  const builtIn = BUILT_IN.map((p) => ({ ...p, adapter: byId.get(p.id)?.adapter ?? p.adapter }));
  const rest = found.filter((p) => !BUILT_IN.some((b) => b.id === p.id)).sort((a, b) => a.name.localeCompare(b.name));
  return [...builtIn, ...rest];
}

/**
 * A place's periods, newest first, each marked from the filing calendar as of `today` (its local
 * day), and the one a page shows: the asked-for one, else the newest in which at least one
 * reporting deadline has fully passed, else the newest. The overview and the CSV both choose here,
 * so the download is the list the page opens on.
 */
export function choosePeriod<P extends { start: string; end: string }>(
  place: string,
  periods: P[],
  asked: string | null,
  today: string,
): { periods: (P & { complete: boolean; started: boolean })[]; chosen: (P & { complete: boolean; started: boolean }) | undefined } {
  const marked = periods.map((p) => ({
    ...p,
    complete: periodComplete(place, p.end, today),
    started: periodStarted(place, p.start, p.end, today),
  }));
  return { periods: marked, chosen: marked.find((p) => p.start === asked) ?? marked.find((p) => p.started) ?? marked[0] };
}

/**
 * The place an address names and its periods in one statement: a built-in, or a state with a source or a rollup.
 *
 * Where no report names a bill every count is 0 and no page shows it, so the first session Kestrel has
 * bills of is not looked up; elsewhere it is looked up once, not for each period (K-1049): each look goes
 * through every session of the place.
 */
const PLACE_PERIODS_SQL = `with j as (
       select coalesce($2::text, (select x.id from core.jurisdictions x
                                   where x.abbr = $1
                                     and (exists (select 1 from core.lobby_sources s where s.jurisdiction_id = x.id)
                                          or exists (select 1 from core.lobby_jurisdiction_periods q where q.jurisdiction_id = x.id))
                                   limit 1)) as id),
     n as (select ${namesBillsSql("j.id")} as names from j)
     select j.id as jid, n.names as "namesBills", ${periodCols(`case when n.names is false then p.bills else ${periodBillsSql("(select j.id from j)")} end`)}
       from j cross join n left join core.lobby_jurisdiction_periods p on p.jurisdiction_id = j.id
      order by p.period_start desc nulls last`;

/**
 * The /lobbying page: the jurisdiction's periods, the chosen one, and a page of its largest
 * spenders with the filters. Null for a place with no lobbying data (a junk address), which the
 * cache never stores (decision 0471).
 */
export async function readOverview(client: ClientBase, f: LobbyFilters, today: string): Promise<Overview | null> {
  const builtIn = BUILT_IN.find((p) => p.abbr === f.place);
  const { rows: found } = await client.query<Omit<PeriodTotals, "complete" | "started"> & { jid: string | null; namesBills: boolean | null }>(PLACE_PERIODS_SQL, [f.place, builtIn?.id ?? null]);
  const jid = found[0]?.jid ?? null;
  if (!jid) return null;
  const { periods, chosen } = choosePeriod(
    f.place,
    found.filter((p) => p.start).map((p) => without(without(p, "jid"), "namesBills")),
    f.period,
    today,
  );
  const info = (list: PlaceInfo[]): { place: PlaceInfo; places: PlaceInfo[] } => {
    const places = mergePlaces(list);
    return { places, place: places.find((p) => p.id === jid) ?? { id: jid, abbr: f.place, name: f.place.toUpperCase(), adapter: null } };
  };
  if (!chosen) {
    // No totals. What the source table says is all that is known without reading the reports: a
    // place whose loader has not finished a first read has none to show yet; one that has been read
    // may have reports waiting to be added up, so it never says none are on file (K-972).
    const { rows } = await client.query<{ source: Overview["source"]; readAt: Date | null; places: PlaceInfo[] }>(
      `select case when s.jurisdiction_id is null then 'none' when s.read_at is null then 'unread' else 'read' end as source,
              s.read_at as "readAt", ${PLACES_SQL}
         from (select 1) x left join core.lobby_sources s on s.jurisdiction_id = $1`,
      [jid],
    );
    return { ...info(rows[0]?.places ?? []), periods, amounts: null, namesBills: null, period: null, spenders: [], total: 0, page: 1, source: rows[0]?.source ?? "none", readAt: rows[0]?.readAt ?? null };
  }
  const { rows } = await client.query<Omit<JurisdictionPeriod, keyof PeriodTotals> & { places: PlaceInfo[] }>(
    `select p.issues, nullif(p.changes, '{}'::jsonb) as changes,
            (select s.read_at from core.lobby_sources s where s.jurisdiction_id = p.jurisdiction_id) as "readAt",
            exists (select 1 from core.lobby_rollup_digests d
                     where d.jurisdiction_id = $1 and d.kind = 'period' and d.key = $2 and d.digest = '\\x00'::bytea) as updating,
            ${PLACES_SQL}
       from core.lobby_jurisdiction_periods p where p.jurisdiction_id = $1 and p.period_start = $2::text::date`,
    [jid, chosen.start],
  );
  const amounts = amountKind(periods) ?? "exact";
  const listed = listedByFilers(f.place, amounts, chosen.spend) ? "none" : amounts;
  const total = await listTotal(client, jid, chosen.start, f, rows[0]?.issues ?? []);
  // A page past the end shows the last page (K-413).
  const page = Math.min(Math.max(1, f.page), Math.max(1, Math.ceil(total / LOBBY_PAGE_SIZE)));
  const list = total ? await spenders(client, jid, chosen.start, f, listed, found[0]!.namesBills, LOBBY_PAGE_SIZE, (page - 1) * LOBBY_PAGE_SIZE) : [];
  const through = readsSpendingThrough(f.place) ? await spendingThrough(client, jid, chosen.start) : null;
  const one = listed === "exact" && notesOneReport(f.place) ? await readOneReports(client, list.filter(mayBeOneReport).map((s) => s.orgId), { jid, start: chosen.start }) : null;
  const row = rows[0];
  return {
    ...info(row?.places ?? []),
    periods,
    amounts,
    namesBills: found[0]!.namesBills,
    period: row ? { ...chosen, issues: row.issues, changes: row.changes, readAt: row.readAt, updating: row.updating, ...through } : null,
    spenders: one?.size ? list.map((s) => ({ ...s, one: one.get(oneKey(s.orgId, jid, chosen.start)) })) : list,
    total,
    page,
    source: "read",
    readAt: row?.readAt ?? null,
  };
}

/**
 * The last day the amounts of a year and of the year before cover, where a source publishes a year in
 * parts (Maryland): half a year is never set against a whole one. Every total of a year states the same
 * last day, that of the newest table read (states/maryland.py), so one organization's says it: the
 * largest spender's, by lobby_org_periods_rank, through its own reports. Reading the two years' reports
 * instead went through every registration beside them, some 8,000 rows, and took seconds from disk (K-1049).
 */
async function spendingThrough(client: ClientBase, jid: string, start: string): Promise<{ spendThrough: string | null; priorThrough: string | null }> {
  const { rows } = await client.query<{ spendThrough: string | null; priorThrough: string | null }>(
    `with recursive top as (
       select y.start, t.org_id
         from (values ($2::date), (($2::date - interval '1 year')::date)) y(start)
         cross join lateral (
           select p.org_id from core.lobby_org_periods p
            where p.jurisdiction_id = $1 and p.period_start = y.start and p.spend is not null
            order by p.spend desc nulls last, p.org_id limit 1) t
     ), down(start, id, depth) as (
       select start, org_id, 0 from top
       union all
       select d.start, o.id, d.depth + 1 from core.orgs o join down d on o.merged_into = d.id where d.depth < 20
     )
     select max(said.through) filter (where d.start = $2::date)::text as "spendThrough",
            max(said.through) filter (where d.start < $2::date)::text as "priorThrough"
       from down d
      cross join lateral (
        -- Without "filer_key is not null", which every row here meets: with it, a place too new for
        -- statistics was read whole through lobby_reports_state_period, once for each organization.
        select max(r.period_end) as through from core.lobby_reports r
         where r.org_id = d.id and r.period_start = d.start and r.jurisdiction_id = $1
           and r.removed_at is null and r.expenses is not null) said`,
    [jid, start],
  );
  return rows[0] ?? { spendThrough: null, priorThrough: null };
}

/** The CSV of the list the filters show, at most LOBBY_CSV_CAP rows, for the period the page opens on. */
export async function readSpendersCsv(
  client: ClientBase,
  f: LobbyFilters,
  today: string,
): Promise<{ period: string | null; amounts: AmountKind; namesBills: boolean; rows: Spender[]; total: number }> {
  const builtIn = BUILT_IN.find((p) => p.abbr === f.place);
  const { rows: found } = await client.query<Omit<PeriodTotals, "complete" | "started" | "start"> & { jid: string | null; namesBills: boolean | null; start: string | null }>(PLACE_PERIODS_SQL, [f.place, builtIn?.id ?? null]);
  const jid = found[0]?.jid;
  const stored = found.filter((p) => p.start);
  const amounts = amountKind(stored) ?? "exact";
  const { chosen } = choosePeriod(f.place, stored.map((p) => ({ start: p.start!, end: p.end, spend: p.spend })), f.period, today);
  // A named period that does not exist is a miss, as it was; with none named, the page's own choice.
  if (!jid || !chosen || (f.period && chosen.start !== f.period)) return { period: null, amounts, namesBills: false, rows: [], total: 0 };
  const issues = f.issue && !f.q
    ? (await client.query<{ issues: Issue[] }>("select issues from core.lobby_jurisdiction_periods where jurisdiction_id = $1 and period_start = $2::date", [jid, chosen.start])).rows[0]?.issues
    : undefined;
  const total = await listTotal(client, jid, chosen.start, f, issues ?? []);
  const listed = listedByFilers(f.place, amounts, chosen.spend) ? "none" : amounts;
  return { period: chosen.start, amounts: listed, namesBills: found[0]!.namesBills !== false, total, rows: await spenders(client, jid, chosen.start, f, listed, found[0]!.namesBills, LOBBY_CSV_CAP, 0) };
}

/** The amount columns of each kind of place. A range keeps its two ends apart; registrations have none. */
const CSV_AMOUNTS: Record<AmountKind, { head: string[]; cells: (r: Spender, place: string) => unknown[] }> = {
  exact: { head: ["Spending", "Counted from"], cells: (r, place) => [r.spend === null ? "" : r.spend.toFixed(2), basisWords(r.basis, place)] },
  range: {
    head: ["Spending, low end", "Spending, high end", "Reports with no amount", "Counted from"],
    cells: (r) => [
      (r.spend ?? r.spendLow)?.toFixed(2) ?? "",
      r.spend !== null ? r.spend.toFixed(2) : r.spendLow === null ? "" : (r.spendHigh?.toFixed(2) ?? "or more"),
      r.noAmount ?? "",
      basisWords(r.basis),
    ],
  },
  none: { head: [], cells: () => [] },
};

const csvCell = (v: unknown): string => {
  const s = v === null || v === undefined ? "" : String(v);
  // A leading = + - @ would run as a formula in a spreadsheet.
  const safe = /^[=+\-@\t\r]/.test(s) ? `'${s}` : s;
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
};


/** `namesBills` false leaves out the column of bills, as the page does: the place's reports name none. */
export function spendersCsv(place: string, period: string, rows: Spender[], origin: string, amounts: AmountKind = "exact", namesBills = true): string {
  const money = CSV_AMOUNTS[amounts];
  const lines = [["Organization", "Kestrel page", "Period", ...money.head, "Reports", place === "us" ? "Lobbyists or firms" : filerNouns(place).head, ...(namesBills ? ["Bills"] : [])].map(csvCell).join(",")];
  for (const r of rows) {
    lines.push(
      [r.name, `${origin}${orgHref(r.orgId)}`, periodLabel(place, period), ...money.cells(r, place), r.reports, r.filers, ...(namesBills ? [r.bills ?? billCountWords(r.bills)] : [])]
        .map(csvCell)
        .join(","),
    );
  }
  return `${lines.join("\r\n")}\r\n`;
}

// --- an organization ------------------------------------------------------------------------------

export type OrgPeriod = Spender & {
  place: LobbyPlace;
  start: string;
  end: string;
  issues: string[];
  filerList: { key: string; name: string; amount: number | null; low?: number; high?: number | null; sub: boolean; self: boolean }[];
};
export type LobbyBill = {
  billId: string;
  identifier: string;
  title: string;
  path: string;
  place: LobbyPlace;
  first: string;
  last: string;
  lastEnd: string;
  periods: number;
  filingCount: number;
  /** `key` is null where the organization filed for itself and named no lobbyist (New York). */
  filings: { start: string; end: string; filer: string; key: string | null; url: string | null }[];
  /** The positions its reports take on the bill, newest first, where the state's reports state one. */
  positions?: ReportedPosition[];
};
/** `registrations`: every report of every period gives no amount, so the source is registrations only.
 * `namesBills`: some bill its reports name is matched (namesBillsSql). Both null while the source's
 * first rollup has written no total: neither is known then, and no page may say either (K-978). */
export type SourceRead = { j: LobbyPlace; adapter: string; readAt: string | null; registrations: boolean | null; namesBills: boolean | null };
export type OrgFiling = {
  j: LobbyPlace;
  start: string;
  end: string;
  filer: string;
  /** Null for the organization's own expenses, which name no lobbyist (New York). */
  key: string | null;
  amount: number | null;
  low?: number;
  high?: number | null;
  url: string | null;
  form: string | null;
  read: string | null;
};
export type SignInPosition = "pro" | "con" | "other";
export type SignIns = { position: SignInPosition; signIns: number; people: number };
/** A bill the organization signed in on, by position: the bills behind each sign-in figure. */
export type SignInBill = {
  position: SignInPosition;
  billId: string;
  identifier: string;
  title: string;
  path: string;
  signIns: number;
  people: number;
  last: string;
};
export type LobbyOrg = {
  id: string;
  name: string;
  summary: {
    jurisdictions: string[];
    firstPeriod: string;
    lastPeriod: string;
    reports: number;
    billCount: number;
    /** Bills per jurisdiction: each chart's own count (AGENTS.md section 8). */
    billCounts: Partial<Record<LobbyPlace, number>>;
    issues: (Issue & { j: LobbyPlace })[];
    agencies: { j: LobbyPlace; name: string; reports: number }[];
    positions: { key: string; name: string; position: string; last: string }[];
    filings: OrgFiling[];
  } | null;
  sources: SourceRead[];
  /** Every place's name by abbreviation, from the data, for the places the page shows. */
  names: Record<string, string>;
  /**
   * The places whose source has no finished totals yet, for an organization with no lobbying found:
   * finding nothing is not an answer until they are done. One with lobbying on file is never held
   * back by another place's first load (K-978).
   */
  preparing: string[];
  periods: OrgPeriod[];
  bills: LobbyBill[];
  signIns: SignIns[];
  signInBills: SignInBill[];
  signInsRead: { adapter: string; asOf: Date; timeZone: string } | null;
};

export const SIGN_IN_BILLS_SHOWN = 300;

/**
 * This org and every org merged into it, down the whole chain: one indexed step a level
 * (orgs_merged_into), so testimony under any of them counts here, as the rollups count lobbying.
 */
const MERGED_DOWN = `with recursive down(id, depth) as (
    select $1::uuid, 0
    union all
    select o.id, d.depth + 1 from core.orgs o join down d on o.merged_into = d.id where d.depth < 20)`;

const BILL_COLS = `b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, ${BILL_PATH_SQL} as path`;
export const ORG_BILLS_SHOWN = 100;

/**
 * An organization's page, or { redirect } for an org a review merged into another, or null for an
 * id Kestrel does not hold. An org with no lobbying still has a page: its testimony sign-ins.
 */
export async function readOrg(client: ClientBase, id: string): Promise<LobbyOrg | { redirect: string } | null> {
  if (!isUuid(id)) return null;
  const { rows: found } = await client.query<{ id: string; name: string; canon: string | null }>(
    `with recursive up(id, merged_into, depth) as (
       select id, merged_into, 0 from core.orgs where id = $1
       union all
       select o.id, o.merged_into, up.depth + 1 from core.orgs o join up on o.id = up.merged_into where up.depth < 20)
     select o.id, o.name,
            (select u.id from up u where u.merged_into is null and u.id <> $1 order by u.depth desc limit 1) as canon
       from core.orgs o where o.id = $1`,
    [id],
  );
  const org = found[0];
  if (!org) return null;
  if (org.canon) return { redirect: org.canon };
  const [summary, periods, bills, signIns, signInBills, signInsRead, times, one] = await Promise.all([
    client.query<NonNullable<LobbyOrg["summary"]>>(
      `select jurisdictions, first_period::text as "firstPeriod", last_period::text as "lastPeriod", reports,
              bill_count as "billCount", bill_counts as "billCounts", issues, agencies, positions, filings
         from core.lobby_org_summaries where org_id = $1`,
      [id],
    ),
    client.query<OrgPeriod & { jid: string }>(
      `select ${spenderCols()}, p.jurisdiction_id as jid, p.period_start::text as start, p.period_end::text as "end",
              p.issues, p.filer_list as "filerList"
         from core.lobby_org_periods p where p.org_id = $1
        order by p.jurisdiction_id, p.period_start`,
      [id],
    ),
    client.query<LobbyBill & { jid: string }>(
      `select ${BILL_COLS}, ob.jurisdiction_id as jid, ob.first_period::text as first, ob.last_period::text as last,
              ob.last_period_end::text as "lastEnd", ob.periods, ob.filing_count as "filingCount", ob.filings, ob.positions
         from core.lobby_org_bills ob
         join core.bills b on b.id = ob.bill_id
         join core.jurisdictions j on j.id = b.jurisdiction_id
         join core.sessions s on s.id = b.session_id
        where ob.org_id = $1
        order by ob.last_period desc, b.identifier
        limit ${ORG_BILLS_SHOWN}`,
      [id],
    ),
    // Testimony as this organization or any org merged into it: counts by position only
    // (AGENTS.md rule 11), each read through testimony_org.
    client.query<SignIns>(
      `${MERGED_DOWN}
       select t.position, count(*)::int as "signIns", coalesce(sum(t.people_count), 0)::int as people
         from core.testimony t where t.org_id in (select id from down)
        group by t.position`,
      [id],
    ),
    client.query<SignInBill>(
      `${MERGED_DOWN}
       select position, "billId", identifier, title, path, "signIns", people, last
         from (select t.position, ${BILL_COLS}, count(*)::int as "signIns",
                      coalesce(sum(t.people_count), 0)::int as people,
                      max((h.starts_at at time zone j.timezone)::date)::text as last,
                      row_number() over (partition by t.position
                                         order by max(h.starts_at) desc, b.identifier) as rk
                 from core.testimony t
                 join core.bills b on b.id = t.bill_id
                 join core.jurisdictions j on j.id = b.jurisdiction_id
                 join core.sessions s on s.id = b.session_id
                 join core.hearing_items hi on hi.id = t.hearing_item_id
                 join core.hearings h on h.id = hi.hearing_id
                where t.org_id in (select id from down)
                group by t.position, b.id, j.abbr, s.identifier) x
        where rk <= ${SIGN_IN_BILLS_SHOWN}
        order by position, last desc, identifier`,
      [id],
    ),
    // The read time comes with the jurisdiction's zone, which is the testifying legislature's own.
    client.query<{ adapter: string; asOf: Date; timeZone: string }>(
      `${MERGED_DOWN}
       select r.adapter, max(r.finished_at) as "asOf", j.timezone as "timeZone"
         from core.testimony t
         join ingest.runs r on r.id = t.last_run_id
         join core.hearing_items hi on hi.id = t.hearing_item_id
         join core.hearings h on h.id = hi.hearing_id
         join core.jurisdictions j on j.id = h.jurisdiction_id
        where t.org_id in (select id from down)
        group by r.adapter, j.timezone order by 2 desc limit 1`,
      [id],
    ),
    readTimes(client),
    readOneReports(client, [id]),
  ]);
  const order = { pro: 0, con: 1, other: 2 } as const;
  return {
    id: org.id,
    name: org.name,
    summary: summary.rows[0] ?? null,
    periods: inPlace(periods.rows.map((p) => ({ ...p, one: one.get(oneKey(id, p.jid, p.start)) })), times.places),
    bills: inPlace(bills.rows, times.places),
    signIns: [...signIns.rows].sort((a, b) => order[a.position] - order[b.position]),
    signInBills: signInBills.rows,
    signInsRead: signInsRead.rows[0] ?? null,
    // Every source's read time, so a panel never says "not recorded" for a read that exists; the page
    // shows those of the places it holds, or all of them when it holds none (K-972).
    sources: times.sources,
    names: Object.fromEntries([...times.places.values()].map((p) => [p.abbr, p.name])),
    preparing: periods.rows.length || summary.rows[0] ? [] : times.sources.filter((x) => x.readAt === null).map((x) => x.j),
  };
}

// --- a lobbyist or firm ---------------------------------------------------------------------------

export type FilerClient = {
  orgId: string | null;
  name: string;
  amount: number | null;
  /** Both set when the amount is a range; a null `high` is "or more". */
  low?: number;
  high?: number | null;
  expenses: number | null;
  sub: boolean;
  own: boolean;
  via: string | null;
  viaKey: string | null;
};
export type FilerPeriod = {
  start: string;
  end: string;
  clients: number;
  compensation: number | null;
  compensationLow: number | null;
  compensationHigh: number | null;
  noAmount: number | null;
  expenses: number | null;
  reports: number;
  /** Null when Kestrel does not hold the bills of the period's session (periodBillsSql). */
  bills: number | null;
  clientList: FilerClient[];
};
export type LobbyFiler = {
  key: string;
  kind: FilerKind;
  sourceId: string;
  place: LobbyPlace;
  /** The place's name, from the data. */
  placeName: string;
  name: string;
  firstPeriod: string;
  lastPeriod: string;
  reports: number;
  billCount: number;
  issues: Issue[];
  positions: string[];
  sources: SourceRead[];
  periods: FilerPeriod[];
  /** The first day of the year whose amount covers only its first half so far (Maryland, K-1005). */
  halfYear?: string;
  bills: (Omit<LobbyBill, "first" | "lastEnd" | "periods" | "filingCount" | "filings"> & { reports: number })[];
};

export const FILER_BILLS_SHOWN = 200;

export async function readFiler(client: ClientBase, key: string): Promise<LobbyFiler | null> {
  const parsed = parseFilerKey(key);
  if (!parsed) return null;
  const [{ rows }, times] = await Promise.all([client.query<Omit<LobbyFiler, "kind" | "sourceId" | "place" | "placeName" | "periods" | "bills" | "sources"> & { jid: string }>(
    `select filer_key as key, jurisdiction_id as jid, name, first_period::text as "firstPeriod",
            last_period::text as "lastPeriod", reports, bill_count as "billCount", issues, positions
       from core.lobby_filer_summaries where filer_key = $1`,
    [key],
  ), readTimes(client)]);
  const head = rows[0];
  const found = head ? times.places.get(head.jid) : undefined;
  const place = found?.abbr ?? null;
  if (!head || !found || !place) return null;
  const [periods, bills] = await Promise.all([
    client.query<FilerPeriod>(
      `select p.period_start::text as start, p.period_end::text as "end", clients, compensation::float8 as compensation,
              compensation_low::float8 as "compensationLow", compensation_high::float8 as "compensationHigh",
              reports_no_amount as "noAmount", expenses::float8 as expenses, reports, ${periodBillsSql()} as bills, client_list as "clientList"
         from core.lobby_filer_periods p where p.filer_key = $1 order by p.period_start desc`,
      [key],
    ),
    client.query<LobbyFiler["bills"][number] & { jid: string }>(
      `select ${BILL_COLS}, b.jurisdiction_id as jid, x.last::text as last, x.reports,
              coalesce(x.positions, '[]'::jsonb) as positions
         from core.lobby_filer_summaries f
        cross join lateral jsonb_to_recordset(f.bills) as x("billId" uuid, last date, reports int, positions jsonb)
         join core.bills b on b.id = x."billId"
         join core.jurisdictions j on j.id = b.jurisdiction_id
         join core.sessions s on s.id = b.session_id
        where f.filer_key = $1
        order by x.last desc, b.identifier
        limit ${FILER_BILLS_SHOWN}`,
      [key],
    ),
  ]);
  const rest = without(head, "jid");
  // Only the newest year with an amount can be half: a later table follows a whole year's.
  const spent = readsSpendingThrough(place) ? periods.rows.find((p) => p.expenses !== null) : undefined;
  const half = spent && !wholeSpendingYear(place, (await spendingThrough(client, head.jid, spent.start)).spendThrough);
  return {
    ...rest,
    ...(half ? { halfYear: spent.start } : {}),
    kind: parsed.kind,
    sourceId: parsed.id,
    place,
    placeName: found.name,
    sources: times.sources.filter((x) => x.j === place),
    periods: periods.rows,
    bills: bills.rows.map((b) => ({ ...without(b, "jid"), place })),
  };
}

// --- a bill's lobbying ----------------------------------------------------------------------------

export type BillLobbyOrg = {
  orgId: string;
  name: string;
  first: string;
  last: string;
  lastEnd: string;
  periods: number;
  filingCount: number;
  filings: LobbyBill["filings"];
  positions?: ReportedPosition[];
};
/** An organization that named the bill when it registered to lobby (LDA.gov's LD-1), newest first. */
export type BillRegistration = {
  orgId: string;
  name: string;
  /** Whether it has a lobbying page: one is made from its first report. */
  page: boolean;
  posted: string;
  filings: { filer: string; url: string; posted: string }[];
};
export type BillLobbying = {
  /** Null where the state has no lobbying source that names bills: the section then says nothing. */
  place: LobbyPlace | null;
  /** The place's name and its source's adapter, from the data. */
  placeName?: string;
  adapter?: string | null;
  orgs: BillLobbyOrg[];
  /** The newest registrations that name the bill, apart from the reports, which alone state money
   * (K-1041, decision 0911), and how many organizations made one. The same on every page. */
  registrations?: BillRegistration[];
  registrationTotal?: number;
  /** Every organization, not only this page's. */
  total: number;
  /** The page these rows are, from 1, and the rows a page holds. */
  page: number;
  size: number;
  readAt: Date | null;
  /** Changes when the ordered list does, so pages of two different lists are never taken for one. */
  version: string;
};
export const BILL_ORGS_PAGE = 25;
export const BILL_REGISTRATIONS = 25;

/**
 * The registrations that name a bill, from the links the loader writes with each one's event, so an
 * alert's evidence is here before the next rollup. A few rows of a partial index; an organization
 * merged into another counts as that one, as in the rollups.
 */
const REGISTRATIONS_SQL = `
  with made as (
    select c.id, c.name, x.registrant, x.url, x.posted
      from core.lobby_bill_links l
      cross join lateral (
        with recursive up(id, name, merged_into, depth) as (
          select o.id, o.name, o.merged_into, 0 from core.orgs o where o.id = l.org_id
          union all
          select o.id, o.name, o.merged_into, up.depth + 1 from up join core.orgs o on o.id = up.merged_into where up.depth < 20)
        select up.id, up.name from up where up.merged_into is null limit 1) c
      cross join lateral jsonb_to_recordset(l.evidence->'filings') as x(registrant text, url text, posted date)
     where l.bill_id = $1 and l.via = 'registration'
  ), orgs as (
    select id, name, max(posted) as posted,
           jsonb_agg(jsonb_build_object('filer', registrant, 'url', url, 'posted', posted) order by posted desc, url) as filings
      from made group by id, name
  ), newest as (
    select * from orgs order by posted desc, name, id limit $2)
  select (select count(*)::int from orgs) as total,
         coalesce((select jsonb_agg(jsonb_build_object('orgId', n.id, 'name', n.name, 'posted', n.posted, 'filings', n.filings,
                            'page', exists (select 1 from core.lobby_org_summaries s where s.org_id = n.id))
                            order by n.posted desc, n.name, n.id) from newest n), '[]') as rows`;

/**
 * One page of the organizations whose reports name a bill, newest period first, then by id, the
 * order of the index the page is read through (K-976); null for a bill Kestrel does not hold. A
 * page past the end is the last page.
 */
export async function readBillLobbying(client: ClientBase, billId: string, asked = 1): Promise<BillLobbying | null> {
  if (!isUuid(billId)) return null;
  const size = BILL_ORGS_PAGE;
  // The count, the page and the version are one statement, so one snapshot: the rollup commits a
  // bill's organizations batch by batch, and a total from anywhere else could disagree with them.
  // The version is a hash of the set the order is made from, read with the count off the index.
  const [bill, list, made] = await Promise.all([
    client.query<{ abbr: string; name: string; adapter: string | null; readAt: Date | null; named: boolean }>(
      `select j.abbr, j.name, s.adapter, s.read_at as "readAt", coalesce(${namesBillsSql("b.jurisdiction_id")}, false) as named
         from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id
         left join core.lobby_sources s on s.jurisdiction_id = b.jurisdiction_id
        where b.id = $1`,
      [billId],
    ),
    client.query<{ total: number; page: number; version: string; orgs: BillLobbyOrg[] }>(
      `with every as materialized (
         select count(*)::int as total,
                coalesce(bit_xor(uuid_hash_extended(org_id, last_period - date '2000-01-01')), 0)::text as version
           from core.lobby_org_bills where bill_id = $1
       ), at as materialized (
         select total, version, least(greatest($3::int, 1), greatest(1, ceil(total / $2::int::numeric)::int)) as page from every
       ), ids as materialized (
         select org_id, last_period from core.lobby_org_bills
          where bill_id = $1
          order by last_period desc, org_id
          limit $2::int offset (select (page - 1) * $2::int from at)
       )
       select at.total, at.page, at.version,
              coalesce((select jsonb_agg(jsonb_build_object('orgId', ob.org_id, 'name', o.name, 'first', ob.first_period,
                                 'last', ob.last_period, 'lastEnd', ob.last_period_end, 'periods', ob.periods,
                                 'filingCount', ob.filing_count, 'filings', ob.filings, 'positions', ob.positions)
                                 order by ids.last_period desc, ids.org_id)
                          from ids
                          join core.lobby_org_bills ob on ob.org_id = ids.org_id and ob.bill_id = $1
                          join core.orgs o on o.id = ob.org_id), '[]') as orgs
         from at`,
      [billId, size, asked],
    ),
    client.query<{ total: number; rows: BillRegistration[] }>(REGISTRATIONS_SQL, [billId, BILL_REGISTRATIONS]),
  ]);
  const b = bill.rows[0];
  if (!b) return null;
  const builtIn = LOBBY_PLACES[b.abbr];
  if (!builtIn && !b.named) return { place: null, orgs: [], total: 0, page: 1, size, readAt: null, version: "0" };
  const found = list.rows[0]!;
  return {
    place: b.abbr,
    placeName: builtIn?.name ?? b.name,
    adapter: b.adapter,
    ...found,
    registrations: made.rows[0]!.rows,
    registrationTotal: made.rows[0]!.total,
    size,
    readAt: b.readAt,
  };
}

// --- search ---------------------------------------------------------------------------------------

export type LobbySearchRow = {
  kind: "org" | "filer" | "issue";
  id: string;
  name: string;
  context: string;
  href?: string;
  /** The lobbying list that shows this match again (K-1026 review): an issue in its own period, or
   * an organization whose name holds the text, in the place and period it last reported. */
  listHref?: string;
};

/** "\\m" and the text with regular-expression characters escaped: a word that starts with it. */
const wordStart = (q: string) => `\\m${q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`;

/**
 * Organizations and lobbyists with lobbying reports whose names match, for the site search, each with
 * where it reports. The places are named from core.jurisdictions, by key and only for the rows shown,
 * in the one statement (K-978). K-1026 (decision 0897): the same statement also offers an issue whose
 * label (the newest period's stored issue labels, one primary-key probe per place) has a word that
 * starts with the text, linked to that issue on the lobbying page; issues come first.
 */
/** The shortest text the lobbying search reads: its name indexes need a trigram. */
export const LOBBY_SEARCH_MIN = 3;

/** How many organizations and how many filers are read before the best few are kept. */
const NAME_CANDIDATES = 30;

/** A name without its company ending or a note in brackets, to compare two spellings of one name. */
function nameStem(name: string): string {
  return name
    .toLowerCase()
    .replace(/\([^)]*\)/g, " ")
    .replace(/&/g, " and ")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim()
    .replace(/^the /, "")
    .replace(/(?: (?:inc|incorporated|llc|llp|lp|pllc|ltd|corp|corporation|co|company|n a|na))+$/, "");
}

/**
 * The names a lobbying search shows, best first (K-1225, decision 0993). An organization that files
 * for itself has one filer record in each legislature, so its own records could fill the results and
 * push out the one page that covers them all. A filer that only files for one organization in the
 * results, under that organization's name, is that organization, and only the organization is listed;
 * a firm with other clients keeps its own row. On a tie the name that is just what was typed comes
 * first, then an organization before a filer, then the one with more places or more clients. A
 * filer's name seen once comes before the same name again: two filers of one name can be two people,
 * so neither is dropped.
 */
export function lobbyNames<
  T extends {
    kind: string;
    id: string;
    name: string;
    places: unknown[];
    exact: boolean | null;
    score: number | null;
    clients: number | null;
    solely: string | null;
  },
>(rows: T[], q: string): T[] {
  const typed = nameStem(q);
  const orgs = new Map(rows.filter((r) => r.kind === "org").map((r) => [r.id, nameStem(r.name)]));
  const itself = (r: T): boolean => {
    const org = r.solely === null ? undefined : orgs.get(r.solely);
    if (!org) return false;
    const own = nameStem(r.name);
    return own === org || own.startsWith(`${org} `) || org.startsWith(`${own} `);
  };
  const best = rows
    .filter((r) => r.kind !== "filer" || !itself(r))
    .sort(
      (a, b) =>
        Number(b.exact) - Number(a.exact) ||
        (b.score ?? 0) - (a.score ?? 0) ||
        Number(nameStem(b.name) === typed) - Number(nameStem(a.name) === typed) ||
        Number(b.kind === "org") - Number(a.kind === "org") ||
        b.places.length - a.places.length ||
        (b.clients ?? 0) - (a.clients ?? 0) ||
        a.name.localeCompare(b.name),
    );
  const seen = new Set<string>();
  const again: T[] = [];
  const first = best.filter((r) => {
    const stem = `${r.kind}:${nameStem(r.name)}`;
    if (!seen.has(stem)) return seen.add(stem);
    again.push(r);
    return false;
  });
  return [...first, ...again];
}

export async function searchLobbying(client: ClientBase, q: string, limit: number): Promise<LobbySearchRow[]> {
  // The name indexes are trigram indexes: under three letters a pattern has no trigram to look up
  // and both summary tables would be read whole (K-1026 review), and an issue needs three letters.
  if (q.length < LOBBY_SEARCH_MIN) return [];
  const like = likePattern(q);
  const cond = (col: string) => `(${col} ilike $2 escape '\\' or $1 <% ${col})`;
  type Row = Omit<LobbySearchRow, "context"> & {
    places: NamedPlace[];
    abbr: string | null;
    exact: boolean | null;
    score: number | null;
    list: { abbr: string; start: string } | null;
    /** For a filer: the most organizations it reported in one period, and the only one if just one. */
    clients: number | null;
    solely: string | null;
  };
  // Read more names than are shown: many of them can be one organization's own filings (below).
  const { rows } = await client.query<Row>(
    `select x.kind, x.id, x.name, x.abbr, x.exact, x.score,
            (select coalesce(jsonb_agg(jsonb_build_object('abbr', j.abbr, 'name', j.name)), '[]'::jsonb)
               from core.jurisdictions j where j.id = any(x.jurisdictions)) as places,
            -- An organization's newest reporting period, by its primary key, so the list link opens
            -- a place and period that hold it.
            case when x.kind = 'org' and x.exact then
              (select jsonb_build_object('abbr', j.abbr, 'start', op.period_start::text)
                 from core.lobby_org_periods op join core.jurisdictions j on j.id = op.jurisdiction_id
                where op.org_id = x.id::uuid order by op.period_start desc limit 1) end as list,
            filer.clients,
            case when filer.clients = 1 then
              (select fp.client_list->0->>'orgId' from core.lobby_filer_periods fp
                where fp.filer_key = x.id and fp.clients = 1 order by fp.period_start desc limit 1) end as solely
       from (
         (select 'org' as kind, s.org_id::text as id, s.name, s.jurisdictions, null::text as abbr,
                 s.name ilike $2 escape '\\' as exact, word_similarity($1, s.name) as score
            from core.lobby_org_summaries s where ${cond("s.name")}
           order by exact desc, score desc, cardinality(s.jurisdictions) desc, s.name limit $3)
         union all
         (select 'filer', f.filer_key, f.name, array[f.jurisdiction_id], null,
                 f.name ilike $2 escape '\\', word_similarity($1, f.name)
            from core.lobby_filer_summaries f where ${cond("f.name")}
           order by 6 desc, 7 desc, f.name limit $3)) x
       left join lateral (select max(fp.clients)::int as clients from core.lobby_filer_periods fp
                           where x.kind = 'filer' and fp.filer_key = x.id) filer on true
     union all
     (select 'issue', i.code, i.label, i.abbr, null::boolean, null::real, i.places,
             jsonb_build_object('abbr', i.abbr, 'start', i.start::text), null::int, null::text
        from (select p.code, p.label, j.abbr, p.start,
                     jsonb_build_array(jsonb_build_object('abbr', j.abbr, 'name', j.name)) as places, p.reports
                from core.lobby_sources src
                join core.jurisdictions j on j.id = src.jurisdiction_id
                cross join lateral (
                  select e->>'code' as code, e->>'label' as label, coalesce((e->>'reports')::int, 0) as reports,
                         newest.period_start as start
                    from (select t.issues, t.period_start from core.lobby_jurisdiction_periods t
                           where t.jurisdiction_id = src.jurisdiction_id
                           order by t.period_start desc limit 1) newest
                   cross join lateral jsonb_array_elements(newest.issues) e) p
               where p.label ~* $4) i
       order by lower(i.label) = lower($1) desc, i.reports desc, i.label
       limit 2)`,
    [q, like, Math.max(limit, NAME_CANDIDATES), wordStart(q)],
  );
  const issues = rows.filter((r) => r.kind === "issue");
  const names = lobbyNames(rows.filter((r) => r.kind !== "issue"), q).slice(0, limit);
  return [
    ...issues.map((r) => {
      const list = r.list;
      // The issue was read from its place's newest period, so the link names that period: the
      // page's own default can be an older, complete one that lacks it.
      const href = lobbyHref({ place: list?.abbr ?? r.abbr ?? "wa", period: list?.start ?? null, issue: r.id, q: null });
      return { kind: "issue" as const, id: `${r.abbr}-${r.id}`, name: r.name, href, listHref: href, context: `Lobbying issue, ${r.places[0]?.name ?? r.abbr}` };
    }),
    ...names.map((r) => {
      const list = r.list;
      return {
        kind: r.kind,
        id: r.id,
        name: nameCase(r.name),
        context: r.kind === "org" ? orgContext(r.places) : filerContext(r.id, r.places),
        ...(list ? { listHref: lobbyHref({ place: list.abbr, period: list.start, issue: null, q }) } : {}),
      };
    }),
  ];
}

const orgContext = (places: NamedPlace[]): string => (places.length ? `Lobbying in ${placeList(places)}` : "Lobbying");

function filerContext(key: string, places: NamedPlace[]): string {
  const kind = parseFilerKey(key)?.kind;
  if (kind === "lda-registrant") return "Federal lobbying registrant";
  return kind ? filerKindLabel(kind, places[0]?.name, places[0]?.abbr) : "Lobbyist or firm";
}
