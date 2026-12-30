// The map's modes, layers and overlays (spec section 7 "Maps", design spec "Geographic map"), and
// how each state or district is shaded. Pure functions, shared by the server table and the client
// map, so the two always agree on what is shaded and what is not.
//
// Colors: the ordered --s1 to --s4 scale for every count, rate and score; party colors only in
// the Legislators mode and the Party overlay. A figure with fewer than 20 bills behind it stays
// unshaded (MIN_CHART_BILLS). docs/decisions/0082-maplibre-map.md
import type { SummaryMeasure, Figure, Source } from "@/lib/data/dashboards";
import type { MapChamber as LegislatureChamber, MapFigure, MapLegislature as Legislature } from "@/lib/map/mapStates";
import { partyKey } from "@/lib/party";
import { COPY, POPULATION_DATE } from "@/lib/map/copy";
import { plural } from "@/lib/format";
import { LAYER_MODES, MEASURES, isLayerMode, isWsMeasure, layerMeasure, shadeLayer } from "@/lib/map/law";

/** Mirrors components/Dashboard.tsx; kept here so this module has no React imports. */
export const MIN_BILLS = 20;

type ModeDef = {
  label: string;
  /** How a state is drawn: a shade, its party, its residents per seat, its senators' party, or a
   * law layer or workspace figure (K-594, lib/map/law.ts). */
  draw: "shade" | "party" | "representation" | "senate" | "law";
  /** The summary figure a state shades by, for shade modes. */
  measure: SummaryMeasure | null;
  /** The figure whose bills count for the 20-bill rule, when not the shaded figure itself. */
  behind?: SummaryMeasure;
  /** Shade by quartile, not by four equal steps, for a figure where a few large states would
   * otherwise leave every other state in the lightest step. */
  quartiles?: boolean;
  words: string;
  /** A "Count / Per seat" or "Count / Share" switch, for a count that a rate makes comparable
   * across legislatures of different sizes (K-163, decision 0180). */
  scales?: Scales;
};

/** A shade mode's two scales: the raw count, or a rate. */
export type Scale = "count" | "rate";

type Scales = {
  /** The scale the map opens with. */
  default: Scale;
  /** The count: the figure it reads, when not the mode's own, and what it means. */
  count: { measure: SummaryMeasure; words: string };
  /**
   * The rate. per_seat divides the count by the seats filled in every chamber; share divides it by
   * the session's bills; figure reads a stored rate (the dashboard job's enactment rate).
   */
  rate: { label: string; kind: "per_seat" | "share" | "figure"; measure: SummaryMeasure; words: string };
};

export const MODES = {
  bills: {
    label: "Bill activity",
    draw: "shade",
    measure: "introduced",
    quartiles: true,
    words: "Bills introduced this session.",
    scales: {
      default: "rate",
      count: { measure: "introduced", words: "Bills introduced this session." },
      rate: { label: "Per seat", kind: "per_seat", measure: "introduced", words: "Bills introduced this session, divided by filled seats across all chambers. This puts large and small legislatures on the same scale." },
    },
  },
  recent: {
    label: "Recent activity",
    draw: "shade",
    measure: "acted_7d",
    words: "Bills with an action in the last seven days.",
    scales: {
      default: "rate",
      count: { measure: "acted_7d", words: "Bills with an action in the last seven days." },
      // Per seat, not a share of the session's bills: the summary job counts bills acted on across
      // the whole legislature, and the session's bills are one session's (K-163 review).
      rate: { label: "Per seat", kind: "per_seat", measure: "acted_7d", words: "Bills with an action in the last seven days, divided by filled seats across all chambers." },
    },
  },
  pace: {
    label: "Legislative pace",
    draw: "shade",
    measure: "actions_per_week",
    words: "Actions a week over the last four weeks.",
    scales: {
      default: "rate",
      count: { measure: "actions_per_week", words: "Actions a week over the last four weeks." },
      rate: { label: "Per seat", kind: "per_seat", measure: "actions_per_week", words: "Actions a week over the last four weeks, divided by filled seats across all chambers." },
    },
  },
  enacted: {
    label: "Enactment rate",
    draw: "shade",
    measure: "enactment_rate",
    words: "Share of this session's bills that were enacted.",
    scales: {
      default: "rate",
      count: { measure: "enacted", words: "Bills from this session that were enacted." },
      rate: { label: "Share", kind: "figure", measure: "enactment_rate", words: "Share of this session's bills that were enacted." },
    },
  },
  velocity: {
    label: "Time to passage",
    draw: "shade",
    measure: "median_days",
    words: "Median days from introduction to passing the first chamber, for this session's bills that passed it.",
  },
  bipartisan: {
    label: "Bipartisan sponsorship",
    draw: "shade",
    measure: "bipartisan_share",
    behind: "multi_sponsor",
    words:
      "Share of this session's bills with two or more matched sponsors that have sponsors from both major parties. Only legislatures whose sponsors are matched to members are counted.",
  },
  topics: {
    label: "Rising topic",
    draw: "shade",
    measure: "top_topic",
    words:
      "The topic whose share of bills rose most against the same day of the session before, and the rise in percentage points.",
  },
  legislators: {
    label: "Legislators",
    draw: "party",
    measure: null,
    words: "The party that holds a majority of the seats filled in each chamber.",
  },
  senate: {
    label: "U.S. Senate",
    draw: "senate",
    measure: null,
    words: "Each state is colored by the party of its two U.S. senators, or hatched when they are from different parties.",
  },
  representation: {
    label: "Representation",
    draw: "representation",
    measure: null,
    words:
      `Estimated ${POPULATION_DATE} residents per seat in the selected chamber, as a multiple of the national median (1.0×).`,
  },
  // The law layers and the workspace's own figures (K-594, decision 0622): each offers a Measure
  // menu (LAYER_MODES), and its words are the measure's (MEASURES).
  orders: { label: LAYER_MODES.orders.label, draw: "law", measure: null, words: "" },
  hearings: { label: LAYER_MODES.hearings.label, draw: "law", measure: null, words: "" },
  statutes: { label: LAYER_MODES.statutes.label, draw: "law", measure: null, words: "" },
  workspace: { label: LAYER_MODES.workspace.label, draw: "law", measure: null, words: "" },
} as const satisfies Record<string, ModeDef>;

export type Mode = keyof typeof MODES;

export function isMode(s: string | undefined): s is Mode {
  return s !== undefined && Object.hasOwn(MODES, s);
}

/** The modes the menu offers: every mode, and the workspace's own only on a workspace map. */
export function modeOptions(workspace = false): { value: Mode; label: string }[] {
  return Object.entries(MODES)
    .filter(([value]) => workspace || value !== "workspace")
    .map(([value, m]) => ({ value: value as Mode, label: m.label }));
}

export const MODE_OPTIONS = modeOptions(false);

/** The chamber the Representation mode counts. A one-chamber legislature counts in both. */
export type RepChamber = "lower" | "upper";
export const REP_CHAMBERS: { value: RepChamber; label: string }[] = [
  { value: "lower", label: "State house" },
  { value: "upper", label: "State senate" },
];

/** The scales a mode offers, or null for a mode with no switch. */
export function modeScales(mode: Mode): Scales | null {
  const def: ModeDef = MODES[mode];
  return def.scales ?? null;
}

export function isScale(s: string | undefined): s is Scale {
  return s === "count" || s === "rate";
}

/** The scale a mode is drawn in: the one asked for when the mode has a switch, its default when
 * nothing was asked, and "count" for a mode with no switch. */
export function scaleFor(mode: Mode, asked: Scale | null | undefined): Scale {
  const sc = modeScales(mode);
  if (!sc) return "count";
  return asked ?? sc.default;
}

/** The words under the map for a mode in a scale, or for the measure a law layer draws (K-594). */
export function modeWords(mode: Mode, scale: Scale | null | undefined, measure?: string | null): string {
  if (isLayerMode(mode)) return MEASURES[layerMeasure(mode, measure)].words;
  const sc = modeScales(mode);
  if (!sc) return MODES[mode].words;
  return scaleFor(mode, scale) === "rate" ? sc.rate.words : sc.count.words;
}

/** The stored figure a mode reads in a scale. */
export function scaleMeasure(mode: Mode, scale?: Scale | null): SummaryMeasure | null {
  const def: ModeDef = MODES[mode];
  if (def.measure === null) return null;
  const sc = def.scales;
  if (!sc) return def.measure;
  return scaleFor(mode, scale) === "rate" ? sc.rate.measure : sc.count.measure;
}

/** The rate kind a mode is drawn in, or null when it shows a count (or a stored figure). */
export function rateKind(mode: Mode, scale?: Scale | null): "per_seat" | "share" | null {
  const sc = modeScales(mode);
  if (!sc || scaleFor(mode, scale) !== "rate" || sc.rate.kind === "figure") return null;
  return sc.rate.kind;
}

/** Seats filled in every chamber of a legislature, or null until every chamber's roster is loaded. */
export function seatsFilled(l: Legislature): number | null {
  if (l.chambers.length === 0 || l.chambers.some((c) => c.seats.length === 0)) return null;
  const n = l.chambers.reduce((sum, c) => sum + c.seats.reduce((m, f) => m + f.value, 0), 0);
  return n > 0 ? n : null;
}

/**
 * Bills behind a state's figure in a mode, for the 20-bill rule. A share is a share of the
 * session's bills, so it counts the bills of the session; a count, and a count per seat, count
 * their own bills.
 */
export function billsBehind(l: Legislature, mode: Mode, scale?: Scale | null): number {
  const def: ModeDef = MODES[mode];
  const m = scaleMeasure(mode, scale);
  if (m === null) return 0;
  const share = m === "enactment_rate" || rateKind(mode, scale) === "share";
  const behind = share ? "introduced" : (def.behind ?? m);
  return l.figures[behind]?.bills ?? 0;
}

/**
 * True when a shade mode leaves every state unshaded because each state with a figure has fewer
 * than MIN_BILLS bills behind it, so the map is blank and says why (UI test 2026-11-25, F-21). A
 * state with no figure in the mode (no summary yet, or no topic that gained share) is not a small
 * count, so the note needs at least one state with a figure.
 */
export function allUnderMinimum(states: Legislature[], mode: Mode, scale?: Scale | null): boolean {
  const def: ModeDef = MODES[mode];
  const measure = scaleMeasure(mode, scale);
  if (def.draw !== "shade" || measure === null) return false;
  // A state whose count is 0 in a recent-activity period is idle, not small (idleNote says so).
  const idle = measure === "acted_7d" || measure === "actions_per_week";
  const measured = states.filter((l) => l.figures[measure] !== undefined && !(idle && l.figures[measure]!.value === 0));
  // The map is the chart, so the rule reads the bills behind the whole map (K-449, decision 0505).
  return measured.length > 0 && measured.reduce((n, l) => n + billsBehind(l, mode, scale), 0) < MIN_BILLS;
}

/** `extra`: places past the legend's usual precision that this scale's cutoffs need to stay apart
 * (quantileBins); the legend prints its edges with that many more places. */
export type Bin = { lo: number; hi: number; cls: string; extra?: number };

/** Why the summary has no figure for a state's mode (K-182): the reasons the dashboard job writes
 * (metrics.summary_reasons), for the modes that can be blank while the session has bills. */
export type StateReason = keyof typeof COPY.stateBlank.reasons;

export function readStateReasons(raw: unknown): Partial<Record<SummaryMeasure, StateReason>> {
  if (!raw || typeof raw !== "object") return {};
  const out: Partial<Record<SummaryMeasure, StateReason>> = {};
  for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
    if ((k === "bipartisan_share" || k === "median_days") && typeof v === "string" && Object.hasOwn(COPY.stateBlank.reasons, v)) {
      out[k] = v as StateReason;
    }
  }
  return out;
}

/** The states a mode leaves blank for a stated reason, with the reason's words. */
export function stateBlanks<L extends Legislature>(states: L[], mode: Mode, scale?: Scale | null): { l: L; why: string }[] {
  const m = scaleMeasure(mode, scale);
  if (m === null) return [];
  return states.flatMap((l) => {
    const r = l.figures[m] === undefined ? l.reasons[m] : undefined;
    return r ? [{ l, why: COPY.stateBlank.reasons[r] }] : [];
  });
}

/** States a recent-activity mode leaves unshaded because their count is 0 in the period: the
 * stored data has no action then, which is a zero, not a small sample. */
export function idleStates(states: Legislature[], mode: Mode, scale?: Scale | null): number {
  const m = scaleMeasure(mode, scale);
  if (m !== "acted_7d" && m !== "actions_per_week") return 0;
  return states.filter((l) => l.figures[m]?.value === 0).length;
}

/** The note under the map for those states, or null when there are none. */
export function idleNote(states: Legislature[], mode: Mode, scale?: Scale | null): string | null {
  const n = idleStates(states, mode, scale);
  const m = scaleMeasure(mode, scale);
  if (m !== "acted_7d" && m !== "actions_per_week") return null;
  return idleWords(n, m);
}

/** Four equal steps from 0 to the largest shaded value, lightest first. Counts step in whole
 * numbers; the first bin holds 0. */
export function modeBins(max: number, whole: boolean): Bin[] {
  if (!(max > 0)) return [];
  const step = whole ? Math.max(1, Math.ceil(max / 4)) : max / 4;
  const out: Bin[] = [];
  for (let i = 0; i < 4; i++) {
    const lo = i === 0 ? 0 : whole ? i * step + 1 : i * step;
    const hi = i === 3 ? max : Math.min(max, (i + 1) * step);
    if (lo > max) break;
    out.push({ lo, hi, cls: `s${i + 1}` });
  }
  return out;
}

/** Four steps that each hold about a quarter of the values, lightest first, in whole numbers.
 * Steps that would repeat a boundary are merged, so no step is empty. */
export function quartileBins(values: number[]): Bin[] {
  const v = values.filter((x) => Number.isFinite(x) && x >= 0).sort((a, b) => a - b);
  if (v.length === 0 || !(v.at(-1)! > 0)) return [];
  return wholeSteps(v, 0, 4);
}

/** Up to `n` whole-number steps of sorted values, each holding about 1/n of them, the first
 * starting at `lo`. Each upper edge is a value, and edges that meet merge, so no step is empty and
 * there are never more steps than distinct values. Fewer steps spread over the dark end, so the
 * largest step is always s4. */
function wholeSteps(v: number[], first: number, n: number): Bin[] {
  const cuts = Array.from({ length: n - 1 }, (_, i) => v[Math.ceil(((i + 1) * v.length) / n) - 1]!);
  const his = [...new Set([...cuts, v.at(-1)!])].sort((a, b) => a - b);
  const offset = 4 - his.length;
  let lo = first;
  return his.map((hi, i) => {
    const bin = { lo, hi, cls: `s${i + 1 + offset}` };
    lo = hi + 1;
    return bin;
  });
}

/**
 * Steps for a recent-activity count (bills acted on in the last seven days, actions a week), K-431:
 * quartiles of the active values only (value > 0), starting at the smallest one. A 0 is an idle
 * legislature, left unshaded with the idle note (idleWords), so it neither takes a step nor pulls
 * the cutoffs down: with most legislatures adjourned, quartiles over the zeros collapsed to "0",
 * "1 to 5", "6 to 1,534" (decision 0489). No active value: no steps.
 */
export function activeBins(values: number[]): Bin[] {
  const v = values.filter((x) => Number.isFinite(x) && x > 0).sort((a, b) => a - b);
  if (v.length === 0) return [];
  return wholeSteps(v, v[0]!, 4);
}

/** The idle note for `n` legislatures with a recent-activity count of 0, or null for none. */
export function idleWords(n: number, measure: "acted_7d" | "actions_per_week"): string | null {
  if (n === 0) return null;
  return COPY.idle.replace("{states}", plural(n, "unshaded state")).replace("{period}", COPY.idlePeriod[measure]);
}

/**
 * Four equal steps between the smallest and largest value, for a score with no natural zero.
 * `digits` is the legend's precision: an inner cutoff snaps to it, so the shading compares with the
 * number the legend prints and "Over 0.23" holds for every value in that step (D-05). A range too
 * narrow to snap without two cutoffs meeting keeps its exact cutoffs.
 */
export function rangeBins(min: number, max: number, digits?: number): Bin[] {
  if (!(max > min)) return Number.isFinite(max) ? [{ lo: min, hi: max, cls: "s2" }] : [];
  const step = (max - min) / 4;
  const exact = [1, 2, 3].map((i) => min + i * step);
  const snapped = digits === undefined ? exact : exact.map((c) => Number(c.toFixed(digits)));
  const ok = [min, ...snapped, max].every((c, i, all) => i === 0 || c > all[i - 1]!);
  const cuts = [min, ...(ok ? snapped : exact), max];
  return [0, 1, 2, 3].map((i) => ({ lo: cuts[i]!, hi: cuts[i + 1]!, cls: `s${i + 1}` }));
}

/**
 * Up to four steps that each hold about a quarter of the values, on a continuous scale, lightest
 * first: the first starts at the smallest value and each later one at the last one's upper edge.
 * `snap` rounds an inner cutoff to the precision the legend prints, so the shading agrees with
 * the legend (D-05), with `extra` more places when that precision would leave values that the
 * unrounded quartiles split in one step: scores of 97.1% to 97.4% need one place, not whole
 * percents (K-163 review). Each precision is judged by the steps the values fill, and the
 * coarsest that fills the most is kept; a step no value falls in is dropped. Fewer steps spread
 * over the scale's dark end, as in quartileBins.
 */
export function quantileBins(values: number[], snap: (v: number, extra: number) => number = (v) => v, n = 4): Bin[] {
  const v = values.filter((x) => Number.isFinite(x)).sort((a, b) => a - b);
  if (v.length === 0) return [];
  const min = v[0]!;
  const max = v.at(-1)!;
  if (!(max > min)) return [{ lo: min, hi: max, cls: "s2" }];
  const raw = Array.from({ length: n - 1 }, (_, i) => v[Math.ceil(((i + 1) * v.length) / n) - 1]!);
  // The upper edges of the steps that hold a value, by binOf's rule (a value on an edge is in it).
  const filled = (cuts: number[]) => {
    const his = [...new Set([...cuts.filter((c) => c >= min && c < max), max])].sort((a, b) => a - b);
    return his.filter((hi, i) => v.some((x) => x <= hi && (i === 0 || x > his[i - 1]!)));
  };
  const want = filled(raw).length;
  let best = { his: filled(raw.map((c) => snap(c, 0))), extra: 0 };
  for (let extra = 1; best.his.length < want && extra <= MAX_EXTRA; extra++) {
    const his = filled(raw.map((c) => snap(c, extra)));
    if (his.length > best.his.length) best = { his, extra };
  }
  const offset = 4 - best.his.length;
  let lo = min;
  return best.his.map((hi, i) => {
    const bin: Bin = { lo, hi, cls: `s${i + 1 + offset}` };
    if (best.extra > 0) bin.extra = best.extra;
    lo = hi;
    return bin;
  });
}

/** The most places quantileBins adds to keep cutoffs apart. */
const MAX_EXTRA = 3;

/**
 * Continuous steps that each hold about a quarter of the values shown (K-449, decision 0505):
 * equal steps from 0 put 99% of districts in one step for pace and most in one for the enactment
 * rate. When a quarter or more are 0, 0 keeps the lightest step and the rest split the values
 * above it, as zeroOrQuartileBins does for whole numbers. Every value 0 is one step holding 0.
 */
export function zeroOrQuantileBins(shown: number[], snap: (v: number, extra: number) => number): Bin[] {
  const v = shown.filter((x) => Number.isFinite(x));
  if (v.length === 0) return [];
  if (Math.max(...v) <= 0) return [{ lo: 0, hi: 0, cls: "s1" }];
  const zeros = v.filter((x) => x === 0).length;
  if (zeros > 0 && zeros >= v.length / 4) {
    const above = quantileBins(v.filter((x) => x > 0), snap, 3);
    return [{ lo: 0, hi: 0, cls: "s1" }, ...above];
  }
  return quantileBins(v, snap);
}

/** Rounds a pace cutoff as the legend prints it (formatPace: whole numbers at 10 and above, one
 * place below), with `extra` more places. */
export function paceSnap(v: number, extra = 0): number {
  return Number(v.toFixed((v >= 10 ? 0 : 1) + extra));
}

/** Rounds a per-seat cutoff as the legend prints it (formatRate), with `extra` more places. */
export function perSeatSnap(v: number, extra = 0): number {
  return Number(v.toFixed(perSeatPlaces(v) + extra));
}

/** formatRate's places: two under 10, one above. */
export function perSeatPlaces(v: number): number {
  return v < 10 ? 2 : 1;
}

/** Rounds a percent cutoff as formatPercent prints it (whole percents, one place near 0 and 100),
 * with `extra` more places. */
export function percentSnap(v: number, extra = 0): number {
  const p = percentPlaces(v) + extra;
  return Math.round(v * 10 ** p) / 10 ** p;
}

/** formatPercent's places: none, or one near 0 and 100. */
export function percentPlaces(v: number): number {
  const whole = Math.round(v);
  return (whole === 100 && v < 100) || (whole === 0 && v > 0) ? 1 : 0;
}

/** The share of values that fall in the fullest step: near 1 when one step holds almost all. */
export function fullestShare(values: number[], bins: Bin[]): number {
  if (values.length === 0 || bins.length === 0) return 0;
  const counts = new Map<string, number>();
  for (const x of values) {
    const cls = binOf(x, bins)?.cls ?? "";
    counts.set(cls, (counts.get(cls) ?? 0) + 1);
  }
  return Math.max(...counts.values()) / values.length;
}

export function binOf(value: number, bins: Bin[]): Bin | null {
  return bins.find((b) => value <= b.hi) ?? bins.at(-1) ?? null;
}

/** The value a state shades by in a shade mode and scale, or null when it has no figure. */
export function shadedValue(l: Legislature, mode: Mode, scale?: Scale | null): number | null {
  const m = scaleMeasure(mode, scale);
  if (m === null) return null;
  const f = l.figures[m];
  // Every state with a figure is shaded, however few bills are behind it: the 20-bill rule reads
  // the whole map (allUnderMinimum), not each state (K-449, decision 0505).
  if (!f) return null;
  // A falling topic has no rising one to show (the job writes only a positive change).
  if (m === "top_topic" && !(f.value > 0)) return null;
  const kind = rateKind(mode, scale);
  if (kind === "per_seat") {
    const seats = seatsFilled(l);
    return seats ? f.value / seats : null;
  }
  if (kind === "share") {
    const all = l.figures.introduced?.value;
    return all ? (100 * f.value) / all : null;
  }
  return f.value;
}

/** The party holding a majority of every chamber, "split" when the chambers differ, or null when
 * no party holds one (or no members are loaded). Party colors mean party only (design spec). */
export function control(chambers: LegislatureChamber[]): { key: string; words: string } | null {
  if (chambers.length === 0 || chambers.every((c) => c.seats.length === 0)) return null;
  // A chamber with no roster loaded leaves control unknown, not decided by the other chamber.
  if (chambers.some((c) => c.seats.length === 0)) return { key: "none", words: "members not loaded for every chamber" };
  const keys = chambers.map((c) => (c.majority ? partyKey(c.majority) : null));
  if (keys.some((k) => k === null)) return { key: "none", words: "no party holds every chamber" };
  if (new Set(keys).size > 1) return { key: "split", words: "chambers split between parties" };
  const party = chambers[0]!.majority!;
  const plural = keys[0] === "dem" ? "Democrats" : keys[0] === "rep" ? "Republicans" : `${party} members`;
  return { key: keys[0]!, words: `${plural} hold ${chambers.length === 1 ? "the chamber" : "both chambers"}` };
}

/** A state's look in the U.S. Senate mode: the party both senators share, "split" when they
 * differ, or nothing until both seats are loaded. */
export function senateKey(senators: { party: string }[]): string | null {
  if (senators.length < 2) return null;
  const keys = new Set(senators.map((x) => partyKey(x.party)));
  return keys.size === 1 ? [...keys][0]! : "split";
}

/** The residents-per-seat figure a state counts in the Representation mode. */
export function repFigure(l: Legislature, chamber: RepChamber): MapFigure | undefined {
  return l.representation[chamber] ?? l.representation.unicameral;
}

function median(values: number[]): number | null {
  if (values.length === 0) return null;
  const s = [...values].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid]! : (s[mid - 1]! + s[mid]!) / 2;
}

/** One state's look on the map in a mode: a scale step (s1 to s4), a party, or nothing. */
export type StateShade = { abbr: string; key: string | null; value: number | null };

export type StateMap = { shades: StateShade[]; bins: Bin[]; median: number | null };

/** Every state's shade in a mode. The bins span the states with a current source only (spec
 * section 7: "the national map counts only states with a live source in the mode totals"). */
export function shadeStates(
  states: Legislature[],
  mode: Mode,
  chamber: RepChamber = "lower",
  scale?: Scale | null,
  /** The measure a law layer or workspace mode draws (K-594); its first when absent. */
  asked?: string | null,
): StateMap {
  const def: ModeDef = MODES[mode];
  if (def.draw === "law" && isLayerMode(mode)) {
    const measure = layerMeasure(mode, asked);
    // Every state with a stored count is shaded, 0 in the lightest step (zeroOrQuartileBins);
    // one with none stays unshaded as no data.
    const map = shadeLayer(states, measure, zeroOrQuartileBins, binOf, MIN_BILLS);
    // A workspace count of 0 is a real zero with no bills behind it, and the workspace map has
    // always left it unshaded (decision 0145). A stored law count of 0 keeps the lightest step.
    if (!isWsMeasure(measure)) return { ...map, median: null };
    return { ...map, shades: map.shades.map((x) => (x.value === 0 ? { ...x, key: null } : x)), median: null };
  }
  if (def.draw === "party") {
    return { shades: states.map((s) => ({ abbr: s.abbr, key: control(s.chambers)?.key ?? null, value: null })), bins: [], median: null };
  }
  if (def.draw === "senate") {
    return { shades: states.map((s) => ({ abbr: s.abbr, key: senateKey(s.senators), value: null })), bins: [], median: null };
  }
  if (def.draw === "representation") {
    const live = states.filter((s) => s.notCurrent.length === 0);
    const mid = median(live.map((s) => repFigure(s, chamber)?.value).filter((v): v is number => v !== undefined && v > 0));
    const ratio = (s: Legislature) => {
      const v = repFigure(s, chamber)?.value;
      return mid && v ? v / mid : null;
    };
    const values = live.map(ratio).filter((v): v is number => v !== null);
    const bins = modeBins(Math.max(0, ...values), false);
    return {
      shades: states.map((s) => {
        const r = ratio(s);
        return { abbr: s.abbr, key: r === null ? null : (binOf(r, bins)?.cls ?? null), value: r };
      }),
      bins,
      median: mid,
    };
  }
  const measure = scaleMeasure(mode, scale);
  const kind = rateKind(mode, scale);
  // A per-seat figure divides by the roster's seats, so a roster past its target leaves the bins
  // too, as a bill source does (K-163 review).
  const live = states.filter((s) => s.notCurrent.length === 0 && (kind !== "per_seat" || (s.makeup?.notCurrent.length ?? 0) === 0));
  // A map with fewer than 20 bills behind it shows the table instead (design rule, decision 0505).
  if (allUnderMinimum(states, mode, scale)) {
    return { shades: states.map((s) => ({ abbr: s.abbr, key: null, value: null })), bins: [], median: null };
  }
  const values = live.map((s) => shadedValue(s, mode, scale)).filter((v): v is number => v !== null);
  // Every figure steps by quantiles (K-449, decision 0505): a few large legislatures no longer
  // leave the rest in the lightest step. A rising topic keeps equal steps of its change.
  const bins =
    kind === "per_seat"
      ? // A few legislatures introduce many more bills a member than the rest (UI test, K-163).
        quantileBins(values, perSeatSnap)
      : kind === "share" || measure === "enactment_rate" || measure === "bipartisan_share"
        ? zeroOrQuantileBins(values, percentSnap)
        : measure === "actions_per_week"
          ? zeroOrQuantileBins(values, paceSnap)
          : measure === "top_topic"
            ? modeBins(Math.max(0, ...values), false)
            : zeroOrQuartileBins(values);
  return {
    shades: states.map((s) => {
      const v = shadedValue(s, mode, scale);
      return { abbr: s.abbr, key: v === null ? null : (binOf(v, bins)?.cls ?? null), value: v };
    }),
    bins,
    median: null,
  };
}

// District layers and their overlays.

export const LAYERS = {
  congress: { label: "Congress", words: "U.S. House districts in each state." },
  upper: { label: "State senate", words: "Upper-chamber districts, or a one-chamber legislature." },
  lower: { label: "State house", words: "Lower-chamber districts, or a one-chamber legislature." },
} as const;

export type Layer = keyof typeof LAYERS;

export function isLayer(s: string | undefined): s is Layer {
  return s !== undefined && Object.hasOwn(LAYERS, s);
}

export const LAYER_OPTIONS = Object.entries(LAYERS).map(([value, l]) => ({ value: value as Layer, label: l.label }));

export const OVERLAYS = {
  party: { label: "Party", words: "Party of each district's legislators. Districts split between parties are hatched; vacant seats are gray." },
  bills: { label: "Bills sponsored", words: "Bills the district's legislators sponsored this session." },
  // The state modes, per district: over the bills the district's current legislators sponsor as
  // prime sponsor this session (K-182, decision 0270). Rising topic stays a state mode.
  // Words by Neon (Gemini), applied verbatim.
  recent: { label: MODES.recent.label, words: "Bills the district's legislators sponsored that had an action in the last seven days." },
  pace: { label: MODES.pace.label, words: "Actions per week over the last four weeks on bills the district's legislators sponsored." },
  enacted: { label: MODES.enacted.label, words: "Share of bills the district's legislators sponsored this session that were enacted." },
  velocity: {
    label: MODES.velocity.label,
    words: "Median days from introduction to first-chamber passage for bills district legislators sponsored that passed.",
  },
  score: { label: "Legislator score", words: "Selected score for the district's legislators, based on roll-call votes and sponsored bills." },
  shape: {
    label: "District shape",
    words: "District compactness on the Polsby–Popper scale, from 0 (stretched thin) to 1 (a circle).",
  },
} as const;

export type Overlay = keyof typeof OVERLAYS;

export function isOverlay(s: string | undefined): s is Overlay {
  return s !== undefined && Object.hasOwn(OVERLAYS, s);
}

export const OVERLAY_OPTIONS = Object.entries(OVERLAYS).map(([value, o]) => ({ value: value as Overlay, label: o.label }));

export const SCORES = {
  unity: {
    label: "Party unity",
    words: "Share of contested roll calls this session on which the legislators voted with their party's majority.",
  },
  missed_rate: { label: "Missed votes", words: "Share of this session's roll calls the legislators missed." },
  cosponsor_bipartisan: {
    label: "Bipartisan sponsorship",
    words: "Share of the legislators' bills with 2 or more sponsors that include both major parties.",
  },
} as const;

export type Score = keyof typeof SCORES;

export function isScore(s: string | undefined): s is Score {
  return s !== undefined && Object.hasOwn(SCORES, s);
}

export const SCORE_OPTIONS = Object.entries(SCORES).map(([value, s]) => ({ value: value as Score, label: s.label }));

export const DISTRICT_MEASURES = [
  "sponsored",
  "acted_7d",
  "actions_per_week",
  "enacted",
  "enactment_rate",
  "median_days",
  "unity",
  "missed_rate",
  "cosponsor_bipartisan",
  "polsby_popper",
] as const;

export type DistrictMeasure = (typeof DISTRICT_MEASURES)[number];

/** The overlay that shows the same figure as a state mode, for carrying a choice across views. */
export const MODE_OVERLAY: Partial<Record<Mode, Overlay>> = {
  bills: "bills",
  recent: "recent",
  pace: "pace",
  enacted: "enacted",
  velocity: "velocity",
  bipartisan: "score",
  legislators: "party",
};

export type DistrictFigure = { id: string; value: number; bills: number };

export type DistrictParty = "dem" | "rep" | "ind" | "split" | "vacant";

export type DistrictDatum = {
  id: string;
  map: string;
  code: string;
  name: string;
  party: DistrictParty;
  /** [person id, name, party] */
  members: [string, string, string | null][];
  figures: Partial<Record<DistrictMeasure, DistrictFigure>>;
};

export type MapDatum = {
  key: string;
  name: string;
  abbr: string;
  chamberId: string;
  /** Distinct bills the map's members sponsored this session, for the whole-map 20-bill rule. */
  sponsoredBills: number;
  /** Distinct bills behind each measure across the whole map (facts.billCounts). */
  bills: Partial<Record<DistrictMeasure, number>>;
  computedAt: string | null;
  sources: Source[];
  /** The sessions the map's figures describe (decision 0266): votes for party unity and missed
   * votes, bills for the sponsorship scores. Null when no started session has any. */
  sessions: { votes: string | null; bills: string | null };
  /** Why the map has no figure for a score, for each score it has none of (K-173). */
  reasons: Partial<Record<DistrictMeasure, ScoreReason>>;
};

/** Why a map has no figure for a score; the dashboard job writes these (maps.REASONS). */
export type ScoreReason =
  | "no_bills"
  | "no_roll_calls"
  | "no_casts"
  | "casts_unlinked"
  | "casts_not_current"
  | "nonpartisan"
  | "no_major_parties"
  | "no_party_majority"
  | "no_sponsors"
  | "committee_sponsors"
  | "sponsors_unlinked"
  | "no_cosponsored_bills"
  | "no_sponsored_bills"
  | "no_passed_bills"
  | "prime_only";

export const SCORE_REASONS = new Set<string>([
  "no_bills",
  "no_roll_calls",
  "no_casts",
  "casts_unlinked",
  "casts_not_current",
  "nonpartisan",
  "no_major_parties",
  "no_party_majority",
  "no_sponsors",
  "committee_sponsors",
  "sponsors_unlinked",
  "no_cosponsored_bills",
  "no_sponsored_bills",
  "no_passed_bills",
  "prime_only",
]);

/** The reasons stored in a map panel's facts, keeping only known measures and reasons. */
export function readReasons(raw: unknown): Partial<Record<DistrictMeasure, ScoreReason>> {
  if (!raw || typeof raw !== "object") return {};
  const out: Partial<Record<DistrictMeasure, ScoreReason>> = {};
  for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
    // The shape score needs no data beyond the district, so it never has a reason.
    if (k !== "polsby_popper" && (DISTRICT_MEASURES as readonly string[]).includes(k) && typeof v === "string" && SCORE_REASONS.has(v)) {
      out[k as DistrictMeasure] = v as ScoreReason;
    }
  }
  return out;
}

/** The reason's words for one score: the party reasons name the score that does not apply. */
export function reasonKey(reason: ScoreReason, measure: DistrictMeasure): keyof typeof COPY.blank.reasons {
  if (reason === "nonpartisan" || reason === "no_major_parties") {
    return `${reason}_${measure === "cosponsor_bipartisan" ? "cosponsor" : "unity"}`;
  }
  return reason;
}

/** The sentence a map shows for a score it has no figure for, or null when it has figures or
 * no stated reason. */
export function blankReason(map: MapDatum | undefined, measure: DistrictMeasure | null): string | null {
  if (!map || !measure) return null;
  const reason = map.reasons[measure];
  return reason ? COPY.blank.reasons[reasonKey(reason, measure)] : null;
}

export type LayerData = { maps: MapDatum[]; districts: DistrictDatum[] };

/** The party a district is drawn in: one party, split between parties, or vacant. */
export function districtParty(members: { party: string | null }[]): DistrictParty {
  if (members.length === 0) return "vacant";
  const keys = new Set(members.map((m) => partyKey(m.party)));
  return keys.size === 1 ? [...keys][0]! : "split";
}

/** The measure an overlay shades by, or null for the Party overlay. */
export function overlayMeasure(overlay: Overlay, score: Score): DistrictMeasure | null {
  if (overlay === "party") return null;
  if (overlay === "bills") return "sponsored";
  if (overlay === "recent") return "acted_7d";
  if (overlay === "pace") return "actions_per_week";
  if (overlay === "enacted") return "enactment_rate";
  if (overlay === "velocity") return "median_days";
  if (overlay === "shape") return "polsby_popper";
  return score;
}

/** The bills behind a measure across a whole map. */
export function mapBills(m: MapDatum | undefined, measure: DistrictMeasure): number {
  if (!m) return 0;
  return measure === "sponsored" ? m.sponsoredBills : (m.bills[measure] ?? 0);
}

/** The value a district shades by, or null when it has no figure. Every district with a figure is
 * shaded, however few bills are behind it (K-449, decision 0505): the 20-bill rule reads the bills
 * behind the whole layer (layerUnderMinimum), as a chart's does, so a member with 3 sponsored bills
 * shows 3 and a median of 2 passed bills shows that median. The panel links to the bills behind it. */
export function districtValue(d: DistrictDatum, measure: DistrictMeasure): number | null {
  return d.figures[measure]?.value ?? null;
}

/** True when the bills behind a measure across the whole layer are fewer than MIN_BILLS, so the
 * layer is left blank and the table below stands in for it. The shape score counts no bills. */
export function layerUnderMinimum(data: LayerData, measure: DistrictMeasure): boolean {
  if (measure === "polsby_popper") return false;
  const byMaps = data.maps.reduce((n, m) => n + mapBills(m, measure), 0);
  const byDistricts = data.districts.reduce((n, d) => n + (d.figures[measure]?.bills ?? 0), 0);
  return Math.max(byMaps, byDistricts) < MIN_BILLS;
}

/** How a legislator score is scaled: four fixed steps of 0 to 100%, or steps that each hold about
 * a quarter of the districts shown (K-163, decision 0180). */
export type ScoreRange = "absolute" | "relative";

export const SCORE_RANGES: { value: ScoreRange; label: string }[] = [
  { value: "absolute", label: "Absolute" },
  { value: "relative", label: "Relative" },
];

export function isScoreRange(s: string | undefined): s is ScoreRange {
  return s === "absolute" || s === "relative";
}

/** With nothing asked, a score opens Relative when this share or more of its districts would fall
 * in one Absolute step, so the map shows differences rather than one color. */
export const CROWDED_SHARE = 0.75;

/** A score's steps in a range: four equal steps of 0 to 100%, or quartiles of the values shown. */
export function scoreBins(values: number[], range: ScoreRange): Bin[] {
  if (values.length === 0) return [];
  return range === "absolute" ? rangeBins(0, 100, 0) : quantileBins(values, percentSnap);
}

/** The range a score is drawn in: the one asked for, or Relative when Absolute crowds one step. */
export function scoreRangeFor(values: number[], asked: ScoreRange | null | undefined): ScoreRange {
  if (asked) return asked;
  return fullestShare(values, scoreBins(values, "absolute")) >= CROWDED_SHARE ? "relative" : "absolute";
}

export type DistrictMap = {
  shades: { id: string; key: string | null; value: number | null }[];
  bins: Bin[];
  /** The range a legislator score is drawn in, or null for the other overlays. */
  range: ScoreRange | null;
  /** The smallest and largest value shaded, for the legend. */
  extent: { min: number; max: number } | null;
};

/** District measures that are whole numbers, so their steps are too. */
const WHOLE = new Set<DistrictMeasure>(["sponsored", "acted_7d", "enacted", "median_days"]);

export function shadeDistricts(data: LayerData, overlay: Overlay, score: Score, asked?: ScoreRange | null): DistrictMap {
  const measure = overlayMeasure(overlay, score);
  if (measure === null) {
    return { shades: data.districts.map((d) => ({ id: d.id, key: d.party, value: null })), bins: [], range: null, extent: null };
  }
  const blank = layerUnderMinimum(data, measure);
  const values = data.districts.map((d) => (blank ? null : districtValue(d, measure)));
  const shown = values.filter((v): v is number => v !== null);
  const range = overlay === "score" ? scoreRangeFor(shown, asked) : null;
  const bins =
    range !== null
      ? scoreBins(shown, range)
      : measure === "polsby_popper"
        ? // The legend prints shape scores to two places (formatValue).
          rangeBins(Math.min(...shown), Math.max(...shown), 2)
        : WHOLE.has(measure)
          ? zeroOrQuartileBins(shown)
          : measure === "actions_per_week"
            ? zeroOrQuantileBins(shown, paceSnap)
            : zeroOrQuantileBins(shown, percentSnap);
  return {
    shades: data.districts.map((d, i) => {
      const v = values[i]!;
      return { id: d.id, key: v === null ? null : (binOf(v, bins)?.cls ?? null), value: v };
    }),
    bins,
    range,
    extent: shown.length ? { min: Math.min(...shown), max: Math.max(...shown) } : null,
  };
}

/** Whole-number district counts (bills sponsored, acted on, enacted, median days) step by
 * quartiles, as scores do (decision 0180): a few districts with many bills no longer push the
 * rest into the lightest step (decision 0307). Every value 0 is one step holding 0. */
export function zeroOrQuartileBins(shown: number[]): Bin[] {
  if (shown.length > 0 && Math.max(0, ...shown) === 0) return [{ lo: 0, hi: 0, cls: "s1" }];
  // A quarter or more of the districts at 0 (a quiet week, few bills enacted): 0 keeps the
  // lightest step, and the other three split the districts above it, rather than the zeros pulling
  // two cutoffs to 0 and leaving one step for every active district (K-431, decision 0489).
  const zeros = shown.filter((x) => x === 0).length;
  if (zeros > 0 && zeros >= shown.length / 4) {
    const v = shown.filter((x) => Number.isFinite(x) && x > 0).sort((a, b) => a - b);
    return [{ lo: 0, hi: 0, cls: "s1" }, ...wholeSteps(v, v[0]!, 3)];
  }
  return quartileBins(shown);
}

/** Why one district has no figure for an activity measure the rest of its map has: the rate needs
 * a bill sponsored by its members, the median one that passed its first chamber. Null for any
 * other measure, or when the district has the figure. */
export function districtReason(d: DistrictDatum, measure: DistrictMeasure): ScoreReason | null {
  if (d.figures[measure]) return null;
  if (measure === "enactment_rate") return "no_sponsored_bills";
  if (measure === "median_days") return (d.figures.sponsored?.value ?? 0) > 0 ? "no_passed_bills" : "no_sponsored_bills";
  return null;
}

/** The sentence for districtReason, or null. */
export function districtBlank(d: DistrictDatum, measure: DistrictMeasure): string | null {
  const r = districtReason(d, measure);
  return r ? COPY.blank.reasons[reasonKey(r, measure)] : null;
}

/** The district figure as a dashboard Figure, so it renders and links like every other number. */
export function districtFigure(f: DistrictFigure, measure: DistrictMeasure): Figure {
  return {
    id: f.id,
    chamberId: null,
    grp: "",
    label: "",
    measure,
    value: f.value,
    kind: measure === "polsby_popper" ? "members" : "bills",
    ord: 0,
  };
}
