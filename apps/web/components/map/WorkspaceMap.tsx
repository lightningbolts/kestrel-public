"use client";
// The workspace map (decision 0145, K-594 decision 0622): the public dashboards map's own engine and
// controls, drawing the workspace's tracked bills and the law layers. Since K-594 it is a thin
// wrapper: the page builds the public map's states, adds the workspace's figures (`ws`) and law
// counts (`law`), and this component renders KestrelMap with the Tracked bills mode in its menu. The
// map therefore has the same mode switcher, measure menu, legend, hover note, details panel,
// district view, bill-type filter, time slider, boards switch, and full screen as the public map;
// nothing here is a second copy of them. It joins the counts the insights job precomputed
// (app.ws_panels, panel "states") as feature state, so it runs no query (AGENTS.md rule 25).
import type { BillTypeGroup } from "@/lib/map/billTypes";
import { binOf, modeBins } from "@/lib/map/modes";
import type { MapLegislature } from "@/lib/map/mapStates";
import { initialState, type MapState } from "@/lib/map/state";
import type { LayerFigure, MapLaw, MapWs, WsMeasure } from "@/lib/map/law";
import type { WeekSeries } from "@/lib/map/range";
import { KestrelMap } from "./KestrelMap";

/** One state as the page reads it from the insights job, before it becomes a map state. */
export type WsMapState = {
  abbr: string;
  name: string;
  tracked: number;
  moved: number;
  supported?: number;
  opposed?: number;
  ungraded?: number;
  /** The map's law overlays (K-594): tracked bills on a hearing agenda, and changing the code. */
  hearings?: number;
  code?: number;
  href: string;
  movedHref: string;
  supportHref?: string;
  opposeHref?: string;
  ungradedHref?: string;
  hearingsHref?: string;
  codeHref?: string;
  /** The day each tracked bill was introduced (YYYY-MM-DD), for the time slider. */
  introduced?: string[];
  /** The state's law counts for the public law layers (K-594). */
  law?: MapLaw;
};

type WsMode = "tracked" | "moved" | "supported" | "opposed" | "ungraded";

function modeCount(s: Pick<WsMapState, "tracked" | "moved" | "supported" | "opposed" | "ungraded">, mode: WsMode): number {
  return s[mode] ?? 0;
}

/** Each state's shade class for a mode: s1 to s4 for a count above zero, none for zero. */
export function wsShades(
  states: { abbr: string; tracked: number; moved: number; supported?: number; opposed?: number; ungraded?: number }[],
  mode: WsMode,
) {
  const values = states.map((s) => modeCount(s, mode));
  // A count of 0 stays unshaded, so the first step starts at 1, not 0. With small counts there are
  // fewer than four steps; they sit at the dark end, so the largest count is always s4.
  const raw = modeBins(Math.max(0, ...values), true);
  const bins = raw.map((b, i) => ({ ...b, lo: i === 0 ? Math.min(1, b.hi) : b.lo, cls: `s${i + 1 + (4 - raw.length)}` }));
  const keys = new Map(states.map((s) => [s.abbr, modeCount(s, mode) > 0 ? (binOf(modeCount(s, mode), bins)?.cls ?? "none") : "none"]));
  return { bins, keys };
}

const WEEKS = 104;
const DAY = 86_400_000;

/** The slider's weeks for the tracked bills: the last two years, ending with `today`'s week. */
export function wsSeries(states: { abbr: string; introduced?: string[] }[], today: string): WeekSeries {
  const t = Date.parse(`${today}T00:00:00Z`);
  const monday = t - ((new Date(t).getUTCDay() + 6) % 7) * DAY;
  const start = monday - (WEEKS - 1) * 7 * DAY;
  const out: WeekSeries = { first: new Date(start).toISOString().slice(0, 10), weeks: WEEKS, computedAt: today, states: {} };
  for (const s of states) {
    const i = new Array<number>(WEEKS).fill(0);
    for (const d of s.introduced ?? []) {
      const k = Math.floor((Date.parse(`${d}T00:00:00Z`) - start) / (7 * DAY));
      if (k >= 0 && k < WEEKS) i[k]! += 1;
    }
    out.states[s.abbr] = { i, e: [], ie: [], a: [], b: [] };
  }
  return out;
}

/** The tracked bills introduced in a span, by state, and the address of each state's list. */
export function wsInSpan(states: WsMapState[], days: { from: string; to: string }) {
  return states.map((s) => ({
    ...s,
    tracked: (s.introduced ?? []).filter((d) => d >= days.from && d <= days.to).length,
    href: `${s.href}${s.href.includes("?") ? "&" : "?"}from=${days.from}&to=${days.to}`,
  }));
}

function fig(value: number, href: string | null | undefined): LayerFigure {
  return { value, href: href ?? null };
}

/** The job's state row as the map's workspace figures, each linked to the bills behind it. */
export function wsFigures(s: WsMapState): MapWs {
  const figures: Partial<Record<WsMeasure, LayerFigure>> = {
    tracked: fig(s.tracked, s.href),
    moved: fig(s.moved, s.movedHref),
  };
  if (s.supported !== undefined) figures.supported = fig(s.supported, s.supportHref);
  if (s.opposed !== undefined) figures.opposed = fig(s.opposed, s.opposeHref);
  if (s.ungraded !== undefined) figures.ungraded = fig(s.ungraded, s.ungradedHref);
  // A panel written before K-594 has no overlays: no figure until the next job run.
  if (s.hearings !== undefined) figures.hearings = fig(s.hearings, s.hearingsHref);
  if (s.code !== undefined) figures.code = fig(s.code, s.codeHref);
  return { figures, introduced: s.introduced ?? [] };
}

/** The page's states as the public map's states, with the workspace figures and law counts. */
export function wsToLegislatures(states: WsMapState[]): MapLegislature[] {
  return states.map((s) => ({
    abbr: s.abbr,
    name: s.name,
    sources: [],
    timeZone: s.law?.timeZone ?? "America/New_York",
    notCurrent: [],
    reasons: {},
    makeup: null,
    senators: [],
    figures: {},
    chambers: [],
    representation: {},
    ...(s.law ? { law: s.law } : {}),
    ws: wsFigures(s),
  }));
}

type BaseProps = {
  tilesUrl: string | null;
  /** The day the tracked bills' introduction days and the map's weeks were counted. */
  today?: string;
  /** The map state the page asks for; the Tracked bills mode by default. */
  initial?: MapState;
  /** The Bill type menu's options (K-453); none leaves the menu out. */
  billTypes?: { value: BillTypeGroup; label: string }[];
  /** Where the map's links point: the workspace dashboard keeps its own query (K-594). */
  basePath?: string;
};
type Props =
  | (BaseProps & { states: WsMapState[]; legislatures?: undefined })
  | (BaseProps & { legislatures: MapLegislature[]; states?: undefined });

/**
 * The workspace states map: KestrelMap with the workspace's own figures. A page that already has
 * the public map's states passes `legislatures` (with `ws` and `law` filled in); an older caller
 * may pass the job's `states` rows and this component lifts them.
 */
export function WorkspaceMap(props: Props) {
  const legislatures = "legislatures" in props && props.legislatures ? props.legislatures : wsToLegislatures("states" in props ? props.states : []);
  return (
    <KestrelMap
      tilesUrl={props.tilesUrl}
      initial={props.initial ?? initialState({}, { workspace: true })}
      states={legislatures}
      workspace
      today={props.today}
      billTypes={props.billTypes}
      basePath={props.basePath ?? "/"}
    />
  );
}
