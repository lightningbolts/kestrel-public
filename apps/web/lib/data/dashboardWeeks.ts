// The dashboards map's time slider (K-475, decision 0527): each legislature's bills and actions by
// week, as the dashboard job stored them in ml.dashboard_weeks (rule 25: no page counts bills when
// it opens). The map gets the counts (weekSeries); a range figure's list reads the bill ids behind
// them (rangeBills).
import type { ClientBase } from "pg";
import { BILL_PATH_SQL } from "@/lib/data/public";
import type { BillTypeGroup } from "@/lib/map/billTypes";
import type { RangeMeasure, StateWeeks, WeekSeries } from "@/lib/map/range";
import type { Stage } from "@/lib/stages";
import { PAGE_SIZE } from "@/lib/paging";

/** The weeks the job keeps (services/ml/src/kestrel_ml/dashboards/weeks.py WEEKS). */
export const SERIES_WEEKS = 104;

const DAY = 86_400_000;

/** The Monday of a date's week, as YYYY-MM-DD. */
export function mondayOf(day: string): string {
  const t = Date.parse(`${day.slice(0, 10)}T00:00:00Z`);
  const dow = (new Date(t).getUTCDay() + 6) % 7;
  return new Date(t - dow * DAY).toISOString().slice(0, 10);
}

type WeekRow = { scope: string; week: string; i: number; e: number; ie: number; a: number; b: number; computed: string };

/**
 * Every legislature's weeks for one bill-type group, as counts. The window ends with the week the
 * job last ran in, as the job's own window does. Every value is a stored integer (rule 25): `ie`
 * is the bills introduced in a week that were enacted by the time the job ran, and `b` the bills
 * acted on within that one week. The map never sums `b` into a distinct count across weeks; it uses
 * the busiest week's as the fewest bills a span can hold (lib/map/range.ts).
 */
export async function weekSeries(client: ClientBase, type: BillTypeGroup): Promise<WeekSeries> {
  const { rows } = await client.query<WeekRow>(
    `select d.scope, to_char(d.week, 'YYYY-MM-DD') as week,
            d.introduced_count as i, d.enacted_count as e, d.introduced_enacted as ie,
            d.actions as a, d.acted_count as b,
            to_char(d.computed_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') as computed
       from ml.dashboard_weeks d
      where d.bill_type = $1`,
    [type],
  );
  const computedAt = rows.reduce<string | null>((m, r) => (m === null || r.computed > m ? r.computed : m), null);
  const last = mondayOf(computedAt ?? new Date().toISOString());
  const first = new Date(Date.parse(`${last}T00:00:00Z`) - (SERIES_WEEKS - 1) * 7 * DAY).toISOString().slice(0, 10);
  // Default start date for the slider: earliest start_date of the latest session across legislatures
  // (clamped to the series window), rather than always starting two years back.
  let sessionStart: string | null = null;
  try {
    const ses = await client.query<{ earliest: string | null }>(
      `select to_char(min(start_date), 'YYYY-MM-DD') as earliest
         from (
           select distinct on (s.jurisdiction_id) s.start_date
             from core.sessions s
             join core.jurisdictions j on j.id = s.jurisdiction_id
            where j.kind in ('federal', 'state', 'territory', 'district')
              and s.start_date is not null
            order by s.jurisdiction_id, s.start_date desc
         ) latest`,
    );
    const earliest = ses.rows[0]?.earliest ?? null;
    if (earliest && earliest >= first && earliest <= (computedAt?.slice(0, 10) ?? last)) {
      sessionStart = earliest;
    }
  } catch {
    sessionStart = null;
  }
  const start = Date.parse(`${first}T00:00:00Z`);
  const states: Record<string, StateWeeks> = {};
  for (const r of rows) {
    const k = Math.round((Date.parse(`${r.week}T00:00:00Z`) - start) / (7 * DAY));
    if (k < 0 || k >= SERIES_WEEKS) continue;
    const w = (states[r.scope] ??= {
      i: new Array<number>(SERIES_WEEKS).fill(0),
      e: new Array<number>(SERIES_WEEKS).fill(0),
      ie: new Array<number>(SERIES_WEEKS).fill(0),
      a: new Array<number>(SERIES_WEEKS).fill(0),
      b: new Array<number>(SERIES_WEEKS).fill(0),
      computedAt: null,
    });
    // Each legislature's own count time: one scope at a time is refreshed (decision 0689), so the
    // newest time across every scope is not the time this scope's facts were counted.
    if (r.computed && (w.computedAt === null || w.computedAt === undefined || r.computed > w.computedAt)) w.computedAt = r.computed;
    w.i[k] = r.i;
    w.e[k] = r.e;
    w.ie[k] = r.ie;
    w.a[k] = r.a;
    w.b[k] = r.b;
  }
  return { first, weeks: SERIES_WEEKS, computedAt, sessionStart, states };
}

export type ScopeWeek = {
  week: string;
  introduced: number;
  enacted: number;
  introduced_enacted: number;
  actions: number;
  acted: number;
};

export type ScopeSeries = {
  first: string;
  last: string;
  computedAt: Date | null;
  sessionStart: string | null;
  rows: ScopeWeek[];
};

/**
 * One legislature's weeks for one bill type, from the primary key (scope, bill_type, week): the last
 * `weeks` weeks of that scope's stored series, newest last. The dashboard job runs hourly (rule 25),
 * so a call reads at most `weeks` rows for one scope, never every legislature's series (K-730).
 */
export async function scopeWeeks(
  client: ClientBase,
  scope: string,
  type: BillTypeGroup,
  weeks: number,
): Promise<ScopeSeries | null> {
  const head = (
    await client.query<{ last: string | null; computedAt: Date | null }>(
      `select to_char(max(week), 'YYYY-MM-DD') as last, max(computed_at) as "computedAt"
         from ml.dashboard_weeks where scope = $1 and bill_type = $2`,
      [scope, type],
    )
  ).rows[0];
  if (!head?.last) return null;
  const last = mondayOf(head.last);
  const first = new Date(Date.parse(`${last}T00:00:00Z`) - (weeks - 1) * 7 * DAY).toISOString().slice(0, 10);
  const { rows } = await client.query<ScopeWeek>(
    `select to_char(week, 'YYYY-MM-DD') as week, introduced_count as introduced,
            enacted_count as enacted, introduced_enacted, actions, acted_count as acted
       from ml.dashboard_weeks
      where scope = $1 and bill_type = $2 and week >= $3::date
      order by week`,
    [scope, type, first],
  );
  const ses = await client.query<{ earliest: string | null }>(
    `select to_char(max(start_date), 'YYYY-MM-DD') as earliest
       from core.sessions s join core.jurisdictions j on j.id = s.jurisdiction_id
      where j.abbr = $1 and s.start_date is not null`,
    [scope],
  );
  const earliest = ses.rows[0]?.earliest ?? null;
  const sessionStart = earliest && earliest >= first && earliest <= last ? earliest : null;
  return { first, last, computedAt: head.computedAt, sessionStart, rows };
}

export type RangeBill = {
  id: string;
  identifier: string;
  title: string;
  stage: Stage | string;
  abbr: string;
  lastLive: Stage | null;
  lastActionOn: string | null;
  path: string;
};

export type RangeList = {
  name: string;
  abbr: string;
  timeZone: string;
  total: number;
  bills: RangeBill[];
  computedAt: string | null;
  pageSize: number;
};

const COLUMN: Record<RangeMeasure, string> = { introduced: "introduced", enacted: "enacted", acted: "acted" };

/** The bills behind one range figure: the stored ids of the weeks from `from` to `to`, newest
 * action first. Null when the legislature is unknown. */
export async function rangeBills(
  client: ClientBase,
  abbr: string,
  measure: RangeMeasure,
  from: string,
  to: string,
  type: BillTypeGroup,
  page: number,
): Promise<RangeList | null> {
  const jur = (
    await client.query<{ name: string; abbr: string; timeZone: string }>(
      `select legislature_name as name, abbr, timezone as "timeZone" from core.jurisdictions
        where abbr = $1 and kind in ('federal', 'state', 'territory', 'district')`,
      [abbr],
    )
  ).rows[0];
  if (!jur) return null;
  const col = COLUMN[measure];
  const ids = `select distinct x as id from ml.dashboard_weeks d, unnest(d.${col}) as x
                where d.scope = $1 and d.bill_type = $2 and d.week between $3::date and $4::date`;
  const head = (
    await client.query<{ total: number; computed: string | null }>(
      `select (select count(*) from (${ids}) i)::int as total,
              (select to_char(max(computed_at) at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
                 from ml.dashboard_weeks where scope = $1 and bill_type = $2) as computed`,
      [abbr, type, mondayOf(from), to],
    )
  ).rows[0]!;
  const bills = (
    await client.query<RangeBill>(
      `select b.id, b.identifier, coalesce(b.short_title, b.title) as title, b.stage, j.abbr,
              (select split_part(k.dedupe_key, '>', 1) from core.event_keys k
                where k.bill_id = b.id and k.type = 'stage.changed' and k.dedupe_key like '%>dead'
                order by k.id desc limit 1) as "lastLive",
              b.last_action_on as "lastActionOn", ${BILL_PATH_SQL} as path
         from (${ids}) i
         join core.bills b on b.id = i.id
         join core.jurisdictions j on j.id = b.jurisdiction_id
         join core.sessions s on s.id = b.session_id
        order by b.last_action_on desc nulls last, b.identifier
        limit $5 offset $6`,
      [abbr, type, mondayOf(from), to, PAGE_SIZE, (page - 1) * PAGE_SIZE],
    )
  ).rows;
  return { name: jur.name, abbr: jur.abbr, timeZone: jur.timeZone, total: head.total, bills, computedAt: head.computed, pageSize: PAGE_SIZE };
}
