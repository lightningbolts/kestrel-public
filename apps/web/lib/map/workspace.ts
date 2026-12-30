// The workspace map's own figures (decision 0145, K-594 decision 0622). The workspace dashboard
// draws the public dashboards map (components/map/KestrelMap) with one more mode, Tracked bills,
// whose measures come from the insights job's states panel (app.ws_panels, read through
// inWorkspace): tracked, moved, by position, on a hearing agenda in the next 14 days, and changing
// the code. Each number links to the bills behind it. The time slider counts the tracked bills by
// the day each was introduced.
import type { MapLegislature } from "./mapStates";
import type { MapWs, WsMeasure } from "./law";
import type { WeekSeries } from "./range";

export const SUPPORT_GRADES = ["strong_support", "support", "support_if_amended"] as const;
export const OPPOSE_GRADES = ["strong_oppose", "oppose", "oppose_unless_amended"] as const;

/** One legislature's tracked bills, as lib/data/insights.ts merges the states panel. */
export type WsStateRow = {
  abbr: string;
  billIds: string[];
  movedBillIds: string[];
  byPosition: Record<string, string[]>;
  hearingBillIds?: string[];
  codeBillIds?: string[];
};

/** What each workspace measure links to: the dashboard's bills page with the state and the cut. */
export type WsCut = { moved?: boolean; lean?: "support" | "oppose"; position?: "none"; law?: "hearings" | "code" };

function count(byPos: Record<string, string[]>, grades: readonly string[]): number {
  return new Set(grades.flatMap((g) => byPos[g] ?? [])).size;
}

/** A state's workspace figures, each with the address of its bills (`href(cut)`). */
export function wsFigures(r: WsStateRow, href: (cut: WsCut) => string, introduced: string[] = []): MapWs {
  const figures: Partial<Record<WsMeasure, { value: number; href: string }>> = {
    tracked: { value: r.billIds.length, href: href({}) },
    moved: { value: r.movedBillIds.length, href: href({ moved: true }) },
    supported: { value: count(r.byPosition, SUPPORT_GRADES), href: href({ lean: "support" }) },
    opposed: { value: count(r.byPosition, OPPOSE_GRADES), href: href({ lean: "oppose" }) },
    ungraded: { value: (r.byPosition.none ?? []).length, href: href({ position: "none" }) },
  };
  // A states panel written before K-594 has no overlays: no figure until the next job run.
  if (r.hearingBillIds) figures.hearings = { value: r.hearingBillIds.length, href: href({ law: "hearings" }) };
  if (r.codeBillIds) figures.code = { value: r.codeBillIds.length, href: href({ law: "code" }) };
  return { figures, introduced };
}

/** The public map's states with each one's workspace figures added; a state the workspace tracks
 * no bill in has none, so the Tracked bills mode leaves it unshaded. */
export function withWorkspace(states: MapLegislature[], ws: Map<string, MapWs>): MapLegislature[] {
  return states.map((l) => {
    const w = ws.get(l.abbr);
    return w ? { ...l, ws: w } : l;
  });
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

/** An address with the span's days added, for the bills page (figureHref's from and to). */
export function withSpan(href: string, days: { from: string; to: string }): string {
  return `${href}${href.includes("?") ? "&" : "?"}from=${days.from}&to=${days.to}`;
}

/** The states with the tracked bills counted over a span of introduction days, and linked so. */
export function wsInSpan(states: MapLegislature[], days: { from: string; to: string }): MapLegislature[] {
  return states.map((l) => {
    const t = l.ws?.figures.tracked;
    if (!l.ws || !t) return l;
    const n = l.ws.introduced.filter((d) => d >= days.from && d <= days.to).length;
    return { ...l, ws: { ...l.ws, figures: { ...l.ws.figures, tracked: { value: n, href: t.href ? withSpan(t.href, days) : null } } } };
  });
}
