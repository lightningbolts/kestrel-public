// Facts about one trend window (K-726, decision 0702; plan 3.1): one legislature's weeks from
// ml.dashboard_weeks for one bill type, between two Mondays. Read on the primary key
// (scope, bill_type, week), never weekSeries (which reads every legislature). The map's own reads
// stay in lib/data/dashboardWeeks.ts; this one is private to the facts, as K-726 asks.
import { formatCount, formatDate } from "@/lib/format";
import { rangeHref, type RangeMeasure } from "@/lib/map/range";
import { isBillTypeGroup, type BillTypeGroup } from "@/lib/map/billTypes";
import type { FactsBuilder } from "../facts";
import { MAX_TREND_WEEKS, type SubjectRef, type SubjectFact } from "../presets";
import { assemble, fact, newestIso } from "./util";

/** How many week-over-week changes the block names. */
const MAX_MOVES = 5;

type WeekRow = {
  week: string;
  i: number;
  e: number;
  ie: number;
  a: number;
  b: number;
  computedAt: Date;
};

// One statement on the primary key: scope and bill type equality, then a week range. Measured
// cost: one index range on dashboard_weeks_pkey, one row a week (at most 104 for the cap).
export const WEEKS_SQL = `select to_char(d.week, 'YYYY-MM-DD') as week,
       d.introduced_count as i, d.enacted_count as e, d.introduced_enacted as ie,
       d.actions as a, d.acted_count as b, d.computed_at as "computedAt"
  from ml.dashboard_weeks d
 where d.scope = $1 and d.bill_type = $2 and d.week between $3::date and $4::date
 order by d.week`;

// One statement on jurisdictions_abbr: a trend's scope must be a legislature Kestrel covers, so a
// made-up abbreviation is null instead of an empty trend.
export const SCOPE_SQL = `select name from core.jurisdictions
 where abbr = $1 and kind in ('federal', 'state', 'territory', 'district')
 limit 1`;

/**
 * The scope, bill type, and range a trend id names ("wa.bills@2026-01-05..2026-02-23"). It reads
 * the parsed ref, so its 104-week cap already applies, and requires both ends to be Mondays: a
 * non-Monday would silently drop its first week while the label still showed the asked-for date.
 */
function parseTrend(ref: SubjectRef): { scope: string; type: BillTypeGroup; from: string; to: string } | null {
  if (ref.kind !== "trend") return null;
  const at = ref.id.lastIndexOf("@");
  if (at < 1) return null;
  const left = ref.id.slice(0, at);
  const [from, to] = ref.id.slice(at + 1).split("..");
  if (!from || !to) return null;
  const dot = left.indexOf(".");
  const scope = dot < 0 ? left : left.slice(0, dot);
  const type = dot < 0 ? "all" : left.slice(dot + 1);
  if (!/^[a-z][a-z0-9-]{0,39}$/.test(scope) || !isBillTypeGroup(type)) return null;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(from) || !/^\d{4}-\d{2}-\d{2}$/.test(to) || from > to) return null;
  const fromTime = Date.parse(`${from}T00:00:00Z`);
  const toTime = Date.parse(`${to}T00:00:00Z`);
  if (Number.isNaN(fromTime) || Number.isNaN(toTime)) return null;
  if (new Date(fromTime).getUTCDay() !== 1 || new Date(toTime).getUTCDay() !== 1) return null;
  if ((toTime - fromTime) / (7 * 86_400_000) >= MAX_TREND_WEEKS) return null;
  return { scope, type, from, to };
}

/** The measure word and list a week's change belongs to. */
const MOVE_MEASURES: { key: keyof Pick<WeekRow, "i" | "e" | "a" | "b">; words: string; measure: RangeMeasure | null }[] = [
  { key: "i", words: "bills introduced", measure: "introduced" },
  { key: "e", words: "bills enacted", measure: "enacted" },
  { key: "b", words: "bills acted on", measure: "acted" },
  { key: "a", words: "actions", measure: null },
];

const DAY = 86_400_000;

export const trendFacts: FactsBuilder = async (client, _subjectId, ctx) => {
  const parsed = parseTrend(ctx.ref);
  if (!parsed) return null;
  const { scope, type, from, to } = parsed;
  const known = await client.query<{ name: string }>(SCOPE_SQL, [scope]);
  if (!known.rows[0]) return null;
  const { rows } = await client.query<WeekRow>(WEEKS_SQL, [scope, type, from, to]);
  const label = `${known.rows[0].name}, ${type === "all" ? "all bills" : type.replace(/-/g, " ")}, ${formatDate(from)} to ${formatDate(to)}`;
  const typeQuery = type === "all" ? "" : `&type=${type}`;
  const dashboardHref = `/dashboards/${scope}${typeQuery ? `?${typeQuery.slice(1)}` : ""}`;
  const facts: SubjectFact[] = [];

  if (rows.length === 0) {
    facts.push(fact("weeks", "No weeks are recorded for this legislature in this range.", dashboardHref));
    return { label, asOf: null, ...assemble(label, facts) };
  }

  const total = (key: keyof Pick<WeekRow, "i" | "e" | "ie" | "a" | "b">) =>
    rows.reduce((n, r) => n + Number(r[key] ?? 0), 0);
  facts.push(
    fact(
      "weeks",
      `Weeks: ${formatDate(rows[0]!.week)} to ${formatDate(rows[rows.length - 1]!.week)}, ${rows.length} recorded`,
      rangeHref(scope, "introduced", from, to, type),
    ),
  );
  facts.push(
    fact(
      "totals",
      `Bills introduced: ${formatCount(total("i"))}`,
      rangeHref(scope, "introduced", from, to, type),
    ),
  );
  facts.push(fact("totals", `Bills enacted: ${formatCount(total("e"))}`, rangeHref(scope, "enacted", from, to, type)));
  facts.push(
    fact(
      "totals",
      `Bills introduced that were enacted by the count: ${formatCount(total("ie"))}`,
      rangeHref(scope, "introduced", from, to, type),
    ),
  );
  // acted_count is distinct within one week only, so summing it counts a bill once for each week
  // it moved. State the busiest week instead, and link that one week's list (K-726 review).
  const busiest = rows.reduce((best, row) => (Number(row.b) > Number(best.b) ? row : best), rows[0]!);
  facts.push(
    fact(
      "totals",
      `Most bills acted on in one week: ${formatCount(Number(busiest.b))}`,
      rangeHref(scope, "acted", busiest.week, busiest.week, type),
    ),
  );
  facts.push(fact("totals", `Actions recorded: ${formatCount(total("a"))}`, dashboardHref));

  // Week-over-week changes, only between weeks that are exactly seven days apart, so a gap in the
  // stored weeks never reads as a one-week move.
  const moves: { week: string; previous: string; words: string; delta: number; before: number; after: number; measure: RangeMeasure | null }[] = [];
  for (let k = 1; k < rows.length; k += 1) {
    const prev = rows[k - 1]!;
    const cur = rows[k]!;
    if (Date.parse(`${cur.week}T00:00:00Z`) - Date.parse(`${prev.week}T00:00:00Z`) !== 7 * DAY) continue;
    for (const m of MOVE_MEASURES) {
      const before = Number(prev[m.key]);
      const after = Number(cur[m.key]);
      if (after !== before) {
        moves.push({ week: cur.week, previous: prev.week, words: m.words, delta: after - before, before, after, measure: m.measure });
      }
    }
  }
  moves.sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta) || a.week.localeCompare(b.week));
  for (const m of moves.slice(0, MAX_MOVES)) {
    // A one-week change lists that one week, not the pair of weeks it moved between.
    const href = m.measure ? rangeHref(scope, m.measure, m.week, m.week, type) : dashboardHref;
    facts.push(
      fact(
        "move",
        `Week of ${formatDate(m.week)}: ${m.words} ${m.delta > 0 ? "+" : ""}${formatCount(m.delta)} from ${formatCount(
          m.before,
        )} to ${formatCount(m.after)}`,
        href,
      ),
    );
  }
  if (moves.length === 0) {
    facts.push(fact("move", "No week-over-week change is recorded in this range.", dashboardHref));
  }

  const asOf = newestIso(...rows.map((r) => r.computedAt));
  return { label, asOf, ...assemble(label, facts) };
};
