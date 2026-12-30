// The folder Gantt's view math (K-467, decision 0520): which days the chart shows and how wide a
// day is, zoom around a point, pan past both ends of the data, the Week / Month / Quarter / Year
// scales, Fit and Today, and the axis ticks for any zoom. Pure functions on day numbers (days since
// 1970-01-01, UTC), so the chart (components/GanttView.tsx) and the tests share one set of rules.

/** What the chart shows: the day at its left edge and the width of one day in pixels. */
export type View = { start: number; ppd: number };

/** The data's first and last day (cutoffs and scheduled hearings ahead included), and today. */
export type Bounds = { lo: number; hi: number; today: number };

export const SCALES = ["week", "month", "quarter", "year"] as const;
export type Scale = (typeof SCALES)[number];
export const SCALE_LABELS: Record<Scale, string> = { week: "Week", month: "Month", quarter: "Quarter", year: "Year" };
/** Days in view at each scale, whatever the chart's width. */
export const SCALE_DAYS: Record<Scale, number> = { week: 28, month: 122, quarter: 365, year: 1096 };

/** The closest zoom: one day this many pixels wide. */
export const MAX_PPD = 96;
/** The farthest zoom shows at least four years, or twice the data's span. */
export const MIN_SPAN_FOR_MAX_OUT = 1461;
/** Pan this far into the future past the last mark, so the months ahead can be read. */
export const FUTURE_DAYS = 183;
/** At either end of a pan, this share of the view still shows data. */
export const EDGE_KEEP = 0.1;

const DAY_MS = 86_400_000;

export function dayOf(iso: string): number {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return Date.UTC(y!, m! - 1, d!) / DAY_MS;
}

export function isoOf(day: number): string {
  return new Date(Math.round(day) * DAY_MS).toISOString().slice(0, 10);
}

/** The narrowest and widest a day may draw in a chart this wide. */
export function ppdLimits(b: Bounds, width: number): { min: number; max: number } {
  const maxSpan = Math.max(MIN_SPAN_FOR_MAX_OUT, 2 * (b.hi - b.lo));
  return { min: width / maxSpan, max: MAX_PPD };
}

/** The view kept in limits: a zoom between the limits, and a pan that never loses the data. */
export function clampView(v: View, b: Bounds, width: number): View {
  const { min, max } = ppdLimits(b, width);
  const ppd = Math.min(max, Math.max(min, v.ppd));
  const span = width / ppd;
  const panHi = Math.max(b.hi, b.today + FUTURE_DAYS);
  // The data's first day may sit as far right as 90% across, its last as far left as 10%. Zoomed
  // in, the right edge may also reach half a year past today, to read the cutoffs ahead.
  const lower = b.lo - (1 - EDGE_KEEP) * span;
  const upper = Math.max(b.hi - EDGE_KEEP * span, panHi - span);
  const start = Math.min(upper, Math.max(lower, v.start));
  return { start, ppd };
}

/** The whole range in view, with a little room at each end. */
export function fitView(b: Bounds, width: number): View {
  const data = Math.max(1, b.hi - b.lo);
  const pad = Math.max(3, data * 0.03);
  const span = Math.max(14, data + 2 * pad);
  return clampView({ start: (b.lo + b.hi) / 2 - span / 2, ppd: width / span }, b, width);
}

/** Zoom by `factor` (over 1 zooms in) keeping the day under `x` pixels from the left edge in place. */
export function zoomAt(v: View, factor: number, x: number, b: Bounds, width: number): View {
  const anchor = v.start + x / v.ppd;
  const { min, max } = ppdLimits(b, width);
  const ppd = Math.min(max, Math.max(min, v.ppd * factor));
  return clampView({ start: anchor - x / ppd, ppd }, b, width);
}

/** Move the content `dx` pixels to the right (a drag to the right shows earlier days). */
export function panBy(v: View, dx: number, b: Bounds, width: number): View {
  return clampView({ start: v.start - dx / v.ppd, ppd: v.ppd }, b, width);
}

/** One of the named scales, keeping the day at the middle of the chart in the middle. */
export function scaleView(v: View, scale: Scale, b: Bounds, width: number): View {
  const mid = v.start + width / v.ppd / 2;
  const span = SCALE_DAYS[scale];
  return clampView({ start: mid - span / 2, ppd: width / span }, b, width);
}

/** Today two thirds of the way across at the present zoom, so the recent past shows with what is next. */
export function todayView(v: View, b: Bounds, width: number): View {
  return clampView({ start: b.today - ((2 / 3) * width) / v.ppd, ppd: v.ppd }, b, width);
}

/** The named scale the view is at, within 10%, or null between scales. */
export function currentScale(v: View, width: number): Scale | null {
  const span = width / v.ppd;
  return SCALES.find((s) => Math.abs(span / SCALE_DAYS[s] - 1) <= 0.1) ?? null;
}

// ---- Axis ticks ----

import { pickTicks } from "@/lib/folderView";

export type TickUnit = "day" | "week" | "month" | "year";
/** A tick's label, and for a January tick the year on its own line under the month (W11). */
export type Tick = { day: number; label: string; year?: string };

/**
 * The finest first. Each tick is a boundary of its unit, every `step` units. `worst` lists each
 * kind of label the unit can print (its length in characters) with the fewest days that can
 * follow it before the next tick, so a unit is chosen by the zoom alone and its labels never meet.
 */
const CANDIDATES: { unit: TickUnit; step: number; worst: [chars: number, days: number][] }[] = [
  { unit: "day", step: 1, worst: [[5, 1]] }, // "Mar 1", then the 2nd
  { unit: "week", step: 1, worst: [[6, 7]] }, // "Sep 28"
  { unit: "week", step: 2, worst: [[6, 14]] },
  { unit: "month", step: 1, worst: [[8, 31], [3, 28]] }, // "Jan 2026", then "Feb" before March
  { unit: "month", step: 3, worst: [[8, 90], [3, 91]] },
  { unit: "month", step: 6, worst: [[8, 181], [3, 184]] },
  { unit: "year", step: 1, worst: [[4, 365]] },
  { unit: "year", step: 2, worst: [[4, 730]] },
  { unit: "year", step: 5, worst: [[4, 1826]] },
  { unit: "year", step: 10, worst: [[4, 3652]] },
];

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTHS_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

/** A label's width in pixels at the axis type size, with its 4 px of padding each side. */
export function labelWidth(label: string): number {
  return label.length * 7.4 + 8;
}
/** Room between one label's end and the next label's start. */
export const LABEL_GAP = 6;

/** The finest unit whose every label fits before the next tick at `ppd` pixels a day. */
export function unitFor(ppd: number): { unit: TickUnit; step: number } {
  const c =
    CANDIDATES.find((c) => c.worst.every(([chars, days]) => days * ppd >= chars * 7.4 + 8 + LABEL_GAP)) ?? CANDIDATES[CANDIDATES.length - 1]!;
  return { unit: c.unit, step: c.step };
}

function ymd(day: number): [number, number, number] {
  const d = new Date(day * DAY_MS);
  return [d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()];
}

function monthStart(y: number, m: number): number {
  return Date.UTC(y, m, 1) / DAY_MS;
}

/** Every boundary of the unit from `from` to `to`, `step` units apart, aligned to the calendar. */
function boundaries(unit: TickUnit, step: number, from: number, to: number): number[] {
  const out: number[] = [];
  const a = Math.ceil(from);
  if (unit === "day") {
    for (let d = a; d <= to; d += step) out.push(d);
  } else if (unit === "week") {
    // Weeks start on Monday; day 0 (1970-01-01) was a Thursday, so Monday is day 4 mod 7.
    let d = a - ((((a - 4) % 7) + 7) % 7);
    // Two-week steps keep to every other Monday counted from the epoch, so they never jump about.
    if (step === 2 && (((d - 4) / 7) % 2 + 2) % 2 !== 0) d += 7;
    for (; d <= to; d += 7 * step) if (d >= a) out.push(d);
  } else if (unit === "month") {
    const [y0, m0] = ymd(a);
    let i = y0 * 12 + m0;
    i -= ((i % step) + step) % step;
    for (; ; i += step) {
      const d = monthStart(Math.floor(i / 12), i % 12);
      if (d > to) break;
      if (d >= a) out.push(d);
    }
  } else {
    const [y0] = ymd(a);
    for (let y = y0 - (((y0 % step) + step) % step); ; y += step) {
      const d = monthStart(y, 0);
      if (d > to) break;
      if (d >= a) out.push(d);
    }
  }
  return out;
}

function tickLabel(unit: TickUnit, day: number): { label: string; year?: string } {
  const [y, m, d] = ymd(day);
  if (unit === "day") return { label: d === 1 ? `${MONTHS[m]} 1` : String(d) };
  if (unit === "week") return { label: `${MONTHS[m]} ${d}` };
  // January keeps its year, under the month, so "Jan 2025" never runs into the next month (W11).
  if (unit === "month") return m === 0 ? { label: MONTHS[m]!, year: String(y) } : { label: MONTHS[m]! };
  return { label: String(y) };
}

/** The axis for days `from` to `to` at `ppd` pixels a day, in the unit the zoom calls for. */
export function ticksFor(from: number, to: number, ppd: number): { unit: TickUnit; step: number; ticks: Tick[] } {
  const { unit, step } = unitFor(ppd);
  const ticks = boundaries(unit, step, from, to).map((day) => ({ day, ...tickLabel(unit, day) }));
  // The unit keeps most labels apart; measured spacing drops any that still would touch (W11).
  return { unit, step, ticks: pickTicks(ticks, ppd) };
}

/** The larger period the left edge sits in, shown at the start of the axis: "March 2026" or "2026". */
export function contextLabel(unit: TickUnit, day: number): string {
  const [y, m] = ymd(day);
  if (unit === "day" || unit === "week") return `${MONTHS_LONG[m]} ${y}`;
  if (unit === "month") return String(y);
  return "";
}

// ---- Inertia ----

/** A flick's speed after `dt` ms of friction, in pixels per ms; zero once it is too slow to see. */
export function decay(velocity: number, dt: number): number {
  const next = velocity * Math.pow(0.94, dt / 16.67);
  return Math.abs(next) < 0.02 ? 0 : next;
}

// ---- The saved view ----

/** What the chart keeps per list for the session: the view, whether it follows Fit, and the row scroll. */
export type SavedView = { start: number; ppd: number; fit: boolean; top: number };

/** A saved view read back from storage, or null when it is missing or not one of ours. */
export function parseSaved(raw: string | null): SavedView | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as Partial<SavedView>;
    const num = (n: unknown) => typeof n === "number" && Number.isFinite(n);
    if (!num(v.start) || !num(v.ppd) || !(v.ppd! > 0) || typeof v.fit !== "boolean") return null;
    return { start: v.start!, ppd: v.ppd!, fit: v.fit, top: num(v.top) && v.top! >= 0 ? v.top! : 0 };
  } catch {
    return null;
  }
}
