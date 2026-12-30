// The dashboards map's time slider (K-475, decision 0527). The dashboard job stores each
// legislature's bills and actions by week for the last two years (ml.dashboard_weeks); the map reads
// them once as counts (lib/data/dashboardWeeks.ts) and adds up the weeks between the slider's two
// handles in the browser, so moving a handle redraws the map, its legend, and the state panel at once
// with no request. Every range figure links to the bills behind it (rangeHref).
import type { BillTypeGroup } from "./billTypes";
import type { MapLegislature, MapSummary } from "./mapStates";
import type { Mode } from "./modes";

/** One legislature's weeks, oldest first: bills introduced, bills enacted, bills introduced that
 * were enacted by now, actions, and bills acted on (distinct within each week). `computedAt` is this
 * legislature's own count time, so a trend asks about the state's weeks with the state's as-of. */
export type StateWeeks = { i: number[]; e: number[]; ie: number[]; a: number[]; b: number[]; computedAt?: string | null };

/** The weeks the slider covers, as the map reads them. `first` is the first week's Monday;
 * `sessionStart` is the earliest start date among the latest sessions, used as the default From. */
export type WeekSeries = {
  first: string;
  weeks: number;
  computedAt: string | null;
  sessionStart?: string | null;
  states: Record<string, StateWeeks>;
};

/** The span between the two handles: week indices (both included) plus optional exact daily dates. */
export type Span = { from: number; to: number; fromDay?: string; toDay?: string };

/** The modes the slider applies to: the ones a count of bills or actions in a stretch of time
 * answers. The rest read the session as a whole. */
export const RANGE_MODES: ReadonlySet<Mode> = new Set<Mode>(["bills", "pace", "enacted"]);

/** The measure a range figure counts, in the list's address. */
export type RangeMeasure = "introduced" | "enacted" | "acted";
export const RANGE_MEASURES: readonly RangeMeasure[] = ["introduced", "enacted", "acted"];

const DAY = 86_400_000;

/** The Monday a week starts on, as YYYY-MM-DD. */
export function weekStart(series: Pick<WeekSeries, "first">, k: number): string {
  return new Date(Date.parse(`${series.first}T00:00:00Z`) + k * 7 * DAY).toISOString().slice(0, 10);
}

/** The Sunday a week ends on, as YYYY-MM-DD. */
export function weekEnd(series: Pick<WeekSeries, "first">, k: number): string {
  return new Date(Date.parse(`${series.first}T00:00:00Z`) + (k * 7 + 6) * DAY).toISOString().slice(0, 10);
}

/** The last day of a span ending with week `k`: the week's Sunday, or the day the weeks were
 * counted when that is earlier, so no date shown or linked is ahead of the count. */
export function spanEnd(series: Pick<WeekSeries, "first" | "computedAt">, k: number): string {
  const end = weekEnd(series, k);
  const counted = series.computedAt?.slice(0, 10) ?? "";
  return counted && end > counted ? counted : end;
}

/** Add `days` calendar days to a YYYY-MM-DD string. */
export function addCalendarDays(day: string, days: number): string {
  return new Date(Date.parse(`${day.slice(0, 10)}T00:00:00Z`) + days * DAY).toISOString().slice(0, 10);
}

/** Whole calendar days from `a` to `b` (0 when equal). */
export function diffCalendarDays(a: string, b: string): number {
  return Math.round((Date.parse(`${b.slice(0, 10)}T00:00:00Z`) - Date.parse(`${a.slice(0, 10)}T00:00:00Z`)) / DAY);
}

/** The exact start day of `span` (daily when set, else the start of week `span.from`). */
export function spanFromDay(series: Pick<WeekSeries, "first" | "weeks" | "computedAt">, span: Span): string {
  const min = series.first;
  const max = spanEnd(series, Math.max(0, series.weeks - 1));
  const raw = span.fromDay ?? weekStart(series, clampSpan(span, series.weeks).from);
  return raw < min ? min : raw > max ? max : raw;
}

/** The exact end day of `span` (daily when set, else the end of week `span.to`). */
export function spanToDay(series: Pick<WeekSeries, "first" | "weeks" | "computedAt">, span: Span): string {
  const min = series.first;
  const max = spanEnd(series, Math.max(0, series.weeks - 1));
  const raw = span.toDay ?? spanEnd(series, clampSpan(span, series.weeks).to);
  return raw < min ? min : raw > max ? max : raw;
}

/** Map a calendar day (YYYY-MM-DD) to its clamped week index inside `series`. */
export function dayToWeekIndex(series: Pick<WeekSeries, "first" | "weeks">, day: string): number {
  const w = Math.floor(diffCalendarDays(series.first, day) / 7);
  return Math.max(0, Math.min(Math.max(0, series.weeks - 1), w));
}

/** Build a daily-precision Span from two YYYY-MM-DD calendar days. */
export function spanFromDays(series: Pick<WeekSeries, "first" | "weeks" | "computedAt">, fromDay: string, toDay: string): Span {
  const min = series.first;
  const max = spanEnd(series, Math.max(0, series.weeks - 1));
  const a = fromDay < min ? min : fromDay > max ? max : fromDay;
  const b = toDay < min ? min : toDay > max ? max : toDay;
  const lo = a <= b ? a : b;
  const hi = a <= b ? b : a;
  return {
    from: dayToWeekIndex(series, lo),
    to: dayToWeekIndex(series, hi),
    fromDay: lo,
    toDay: hi,
  };
}

/** The default date-range span matching what RangeSlider displays on initial load (K-886):
 * earliest current-session start (when inside the 2-year window) through the latest counted day. */
export function defaultSpan(series: Pick<WeekSeries, "first" | "weeks" | "computedAt" | "sessionStart">): Span {
  const min = series.first;
  const max = spanEnd(series, Math.max(0, series.weeks - 1));
  const fromDay =
    series.sessionStart && series.sessionStart >= min && series.sessionStart <= max
      ? series.sessionStart
      : min;
  return spanFromDays(series, fromDay, max);
}

/** A span inside the series with its handles in order. */
export function clampSpan(span: Span, weeks: number): Span {
  const lo = Math.max(0, Math.min(weeks - 1, Math.round(span.from)));
  const hi = Math.max(0, Math.min(weeks - 1, Math.round(span.to)));
  return lo <= hi ? { from: lo, to: hi } : { from: hi, to: lo };
}

/** The address of the bills behind a range figure. */
export function rangeHref(abbr: string, measure: RangeMeasure, from: string, to: string, type: BillTypeGroup = "all"): string {
  const q = new URLSearchParams({ measure, from, to });
  if (type !== "all") q.set("type", type);
  return `/dashboards/range/${abbr}?${q.toString()}`;
}

function sum(xs: number[] | undefined, span: Span): number {
  let n = 0;
  if (!xs) return 0;
  for (let k = span.from; k <= span.to; k++) n += xs[k] ?? 0;
  return n;
}

function most(xs: number[] | undefined, span: Span): number {
  let n = 0;
  if (!xs) return 0;
  for (let k = span.from; k <= span.to; k++) n = Math.max(n, xs[k] ?? 0);
  return n;
}

/**
 * Each legislature with its bill counts for the span in place of the session's: bills introduced,
 * bills enacted, the share of bills introduced in the span that were enacted, and actions a week.
 * Every other figure stays the session's. A range figure's id is the address of its list, which
 * Fig links to as it is (lib/figureHref.ts). A legislature with no weeks stored counts 0.
 */
export function rangeStates<L extends MapLegislature>(states: L[], series: WeekSeries, asked: Span, type: BillTypeGroup = "all"): L[] {
  const span = clampSpan(asked, series.weeks);
  const from = spanFromDay(series, asked);
  const to = spanToDay(series, asked);
  const weeks = Math.max(1, (diffCalendarDays(from, to) + 1) / 7);
  return states.map((l) => {
    const w = series.states[l.abbr];
    const i = sum(w?.i, span);
    const e = sum(w?.e, span);
    const ie = sum(w?.ie, span);
    const a = sum(w?.a, span);
    const fig = (measure: MapSummary["measure"], value: number, bills: number, list: RangeMeasure): MapSummary => ({
      id: rangeHref(l.abbr, list, from, to, type),
      measure,
      value,
      bills,
    });
    const figures = { ...l.figures };
    figures.introduced = fig("introduced", i, i, "introduced");
    figures.enacted = fig("enacted", e, e, "enacted");
    // A share needs bills to divide by; with none introduced in the span there is no rate.
    if (i > 0) figures.enactment_rate = fig("enactment_rate", (100 * ie) / i, i, "introduced");
    else delete figures.enactment_rate;
    // The bills behind a week's actions are counted within each week, so the busiest week is the
    // fewest the span can hold: the 20-bill rule never shows a chart on too few bills.
    figures.actions_per_week = fig("actions_per_week", a / weeks, most(w?.b, span), "acted");
    return { ...l, figures };
  });
}
