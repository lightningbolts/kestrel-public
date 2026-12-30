// How the dashboards print a figure (K-726, decision 0704). Kept free of React so the server-side
// facts builders and the dashboard components share one format and one set of panel titles, and
// the two cannot drift apart.
import type { Figure, PanelName } from "@/lib/data/dashboards";
import { formatCount, formatPercent } from "@/lib/format";

/** The panel titles the dashboard page writes. */
export const PANEL_TITLES: Record<PanelName, string> = {
  makeup: "Chamber makeup",
  pace: "Session pace",
  topics: "Topics",
  bottlenecks: "Where bills stop",
  passage_time: "Time to passage",
  sponsor_success: "Sponsor success",
  bipartisan: "Bipartisan sponsorship",
  sponsors: "Most active sponsors",
  committees: "Most active committees",
  unity: "Party unity on roll call votes",
  district_map: "District map",
  summary: "This session",
};

/** Shares stored as percentages (0 to 100). */
export const PERCENT_MEASURES = new Set<string>([
  "unity",
  "enactment_rate",
  "bipartisan_share",
  "reported_share",
  "passed_share",
  "missed_rate",
  "cosponsor_bipartisan",
]);

/** Actions a week: whole numbers at 10 and above, one decimal below ("554", "10", "0.3"), so a
 * column never mixes 553.8 with 12 (K-322). A legend uses one precision for every step instead
 * (pacePlaces). */
export function formatPace(v: number, places?: number): string {
  if (places !== undefined) return v.toLocaleString("en-US", { minimumFractionDigits: places, maximumFractionDigits: places });
  return v.toLocaleString("en-US", { maximumFractionDigits: v >= 10 ? 0 : 1 });
}

/** One precision for every edge of a pace legend: one decimal when any step edge shows one. */
export function pacePlaces(edges: number[]): number {
  return edges.some((v) => v > 0 && v < 10 && !Number.isInteger(v)) ? 1 : 0;
}

/** A figure as the dashboard shows it. */
export function formatValue(f: Pick<Figure, "measure" | "value">): string {
  if (PERCENT_MEASURES.has(f.measure)) return formatPercent(f.value);
  if (f.measure === "share_change" || f.measure === "top_topic") {
    const v = f.value.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    return `${f.value > 0 ? "+" : ""}${v} pts`;
  }
  if (f.measure === "actions_per_week") return formatPace(f.value);
  if (f.measure === "polsby_popper") return f.value.toFixed(2);
  return formatCount(f.value);
}
