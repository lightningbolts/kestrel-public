// The map's law layers and workspace overlays (K-594, decision 0622): executive orders, committee
// hearings, and statutes for every legislature, read from ml.law_counts, and a workspace's own
// tracked bills, read from its states panel. Each is a mode on the States view with a Measure menu,
// so the public map and the workspace map draw them with one engine (components/map/KestrelMap).
//
// A state with no stored record of a kind has no figure: it is unshaded and says "No data". A
// stored count of 0 is shaded in the lightest step, so the map never draws a gap as a zero. Pure
// functions only, shared by the server tables and the client map.
import type { Bin } from "./modes";

/** The law layers every legislature may have. */
export const LAW_LAYERS = ["orders", "hearings", "statutes"] as const;
export type LawLayer = (typeof LAW_LAYERS)[number];

export const LAW_MEASURES = [
  "orders_30d",
  "orders_year",
  "hearings_upcoming",
  "hearings_held",
  "signins",
  "code_sections",
  "code_changed",
  "code_bills",
] as const;
export type LawMeasure = (typeof LAW_MEASURES)[number];

/** A workspace's own figures for each state, from the insights job's states panel. */
export const WS_MEASURES = ["tracked", "moved", "supported", "opposed", "ungraded", "hearings", "code"] as const;
export type WsMeasure = (typeof WS_MEASURES)[number];

export type LayerMeasure = LawMeasure | WsMeasure;

/** A law or workspace figure as the map shows it: a count and the list of records behind it. */
export type LayerFigure = { value: number; href: string | null };

/** Where a layer's counts come from: the source's adapter and its newest good read. */
export type LayerSource = { adapter: string | null; asOf: string | null };

/** One legislature's law counts (ml.law_counts). No figure for a measure: no record stored. */
export type MapLaw = {
  figures: Partial<Record<LawMeasure, LayerFigure>>;
  /** The newest signed date of the stored orders (YYYY-MM-DD), or null with none. */
  newestOrder: string | null;
  sources: Partial<Record<LawLayer, LayerSource>>;
  /** When the dashboards job counted the row. */
  countedAt: string | null;
  /** The legislature's zone, for the source line's time (K-594). */
  timeZone?: string;
};

/** One state's workspace figures, and the day each tracked bill was introduced (the slider). */
export type MapWs = { figures: Partial<Record<WsMeasure, LayerFigure>>; introduced: string[] };

type MeasureDef = {
  label: string;
  /** The words under the map, and the hover note's label. */
  words: string;
  /** The figure counts bills, so the 20-bill rule applies to the whole map (AGENTS.md section 8). */
  bills: boolean;
};

// Plain words, listed for the copywriter in the pull request (decision 0622).
export const MEASURES: Record<LayerMeasure, MeasureDef> = {
  orders_30d: { label: "Signed, last 30 days", words: "Executive orders the governor (or the President) signed in the last 30 days.", bills: false },
  orders_year: { label: "Signed this year", words: "Executive orders signed since January 1 of this year.", bills: false },
  hearings_upcoming: {
    label: "Next 14 days",
    words: "Committee hearings scheduled from today through the next 13 days, not counting cancelled ones.",
    bills: false,
  },
  hearings_held: { label: "Held this session", words: "Committee hearings held since the current session began, not counting cancelled ones.", bills: false },
  signins: {
    label: "Sign-ins this session",
    words: "People who signed in to testify or state a position at hearings held this session. Only legislatures that publish sign-ins have this count.",
    bills: false,
  },
  code_sections: { label: "Sections stored", words: "Sections of the state code Kestrel stores, under every current title.", bills: false },
  code_changed: { label: "Sections changed this session", words: "Code sections that this session's bills amend, repeal, add to, or recodify.", bills: false },
  code_bills: { label: "Bills changing the code", words: "This session's bills with a section that changes the state code.", bills: true },
  tracked: { label: "Tracked bills", words: "Bills your workspace tracks in each legislature.", bills: true },
  moved: { label: "Moved this week", words: "Tracked bills that advanced a stage in the last 7 days.", bills: true },
  supported: { label: "Support", words: "Tracked bills with a support position in each legislature.", bills: true },
  opposed: { label: "Oppose", words: "Tracked bills with an oppose position in each legislature.", bills: true },
  ungraded: { label: "No position", words: "Tracked bills without a position yet in each legislature.", bills: true },
  hearings: { label: "Hearings in the next 14 days", words: "Tracked bills on a committee hearing agenda in the next 14 days.", bills: true },
  code: { label: "Changing the code", words: "Tracked bills with a section that changes the state code.", bills: true },
};

/** The modes these layers add to the States view, with the measures each offers, first the default. */
export const LAYER_MODES = {
  orders: { label: "Executive orders", measures: ["orders_30d", "orders_year"] },
  hearings: { label: "Hearings", measures: ["hearings_upcoming", "hearings_held", "signins"] },
  statutes: { label: "Statutes", measures: ["code_sections", "code_changed", "code_bills"] },
  workspace: { label: "Your workspace", measures: ["tracked", "moved", "supported", "opposed", "ungraded", "hearings", "code"] },
} as const satisfies Record<string, { label: string; measures: readonly LayerMeasure[] }>;

export type LayerMode = keyof typeof LAYER_MODES;

export function isLayerMode(m: string | undefined | null): m is LayerMode {
  return m !== undefined && m !== null && Object.hasOwn(LAYER_MODES, m);
}

export function isLayerMeasure(s: string | undefined | null): s is LayerMeasure {
  return s !== undefined && s !== null && Object.hasOwn(MEASURES, s);
}

/** The measure a layer mode draws: the one asked for when the mode offers it, else its first. */
export function layerMeasure(mode: LayerMode, asked: string | null | undefined): LayerMeasure {
  const list: readonly LayerMeasure[] = LAYER_MODES[mode].measures;
  return isLayerMeasure(asked) && list.includes(asked) ? asked : list[0]!;
}

export function measureOptions(mode: LayerMode): { value: LayerMeasure; label: string }[] {
  return LAYER_MODES[mode].measures.map((m: LayerMeasure) => ({ value: m, label: MEASURES[m].label }));
}

/** The law layer a measure belongs to, or null for a workspace measure. */
export function lawLayerOf(m: LayerMeasure): LawLayer | null {
  if (m === "orders_30d" || m === "orders_year") return "orders";
  if (m === "hearings_upcoming" || m === "hearings_held" || m === "signins") return "hearings";
  if (m === "code_sections" || m === "code_changed" || m === "code_bills") return "statutes";
  return null;
}

export function isWsMeasure(m: string | null | undefined): m is WsMeasure {
  return m !== null && m !== undefined && (WS_MEASURES as readonly string[]).includes(m);
}

const isWs = isWsMeasure;

/** What a state carries for the layers: its law counts and, on a workspace map, its own figures. */
export type LayerHolder = { abbr: string; law?: MapLaw; ws?: MapWs };

/** A state's figure for a measure, or undefined when it has none (no data). */
export function layerFigure(l: LayerHolder, m: LayerMeasure): LayerFigure | undefined {
  return isWs(m) ? l.ws?.figures[m] : l.law?.figures[m];
}

/** The bills behind a bill measure across the whole map, for the 20-bill rule. A state's tracked
 * bills are its own, so the sum counts each bill once. */
export function layerBills(states: LayerHolder[], m: LayerMeasure): number {
  return states.reduce((n, l) => n + (layerFigure(l, m)?.value ?? 0), 0);
}

/** True when a bill measure has fewer than `min` bills behind the whole map, so the map is left
 * blank and the table stands in for it (AGENTS.md section 8). A workspace figure follows the
 * workspace's tracked bills, as the workspace map always has (decision 0145): its modes split them
 * by position or status, and a split with few bills is still worth shading once the workspace
 * tracks 20. */
export function layerUnderMinimum(states: LayerHolder[], m: LayerMeasure, min: number): boolean {
  if (!MEASURES[m].bills) return false;
  return layerBills(states, isWs(m) ? "tracked" : m) < min;
}

/** Whole-number steps of the stored counts (modes.zeroOrQuartileBins), passed in so this module
 * needs no import cycle with modes.ts. */
export type WholeBins = (values: number[]) => Bin[];

export type LayerShade = { abbr: string; key: string | null; value: number | null };

/** Every state's shade for a layer measure. A state with no figure stays unshaded. */
export function shadeLayer(
  states: LayerHolder[],
  m: LayerMeasure,
  bins: WholeBins,
  binOf: (v: number, b: Bin[]) => Bin | null,
  min: number,
): { shades: LayerShade[]; bins: Bin[] } {
  if (layerUnderMinimum(states, m, min)) return { shades: states.map((s) => ({ abbr: s.abbr, key: null, value: null })), bins: [] };
  const values = states.map((s) => layerFigure(s, m)?.value ?? null);
  const steps = bins(values.filter((v): v is number => v !== null));
  return {
    shades: states.map((s, i) => {
      const v = values[i]!;
      return { abbr: s.abbr, key: v === null ? null : (binOf(v, steps)?.cls ?? null), value: v };
    }),
    bins: steps,
  };
}

/** Why a state has no figure for a law layer (plain words; listed for the copywriter). */
export const LAYER_BLANK: Record<LawLayer | "workspace" | "signins", string> = {
  orders: "Kestrel does not read this governor's executive orders yet.",
  hearings: "Kestrel does not read this legislature's hearing schedule yet.",
  signins: "This legislature's hearing sign-ins are not published in a form Kestrel reads.",
  statutes: "Kestrel does not store this state's code yet.",
  workspace: "Your workspace tracks no bills here.",
};

/** The reason a measure leaves a state blank. */
export function blankWords(m: LayerMeasure): string {
  if (m === "signins") return LAYER_BLANK.signins;
  return LAYER_BLANK[lawLayerOf(m) ?? "workspace"];
}

/** The source and newest good read behind a measure's figure: its layer's on the public map, the
 * workspace job's for a workspace figure (null: the page cites the panel's source). */
export function layerSource(l: LayerHolder, m: LayerMeasure): LayerSource | null {
  const layer = lawLayerOf(m);
  return layer ? (l.law?.sources[layer] ?? null) : null;
}

/** The states a layer measure leaves blank because they have no figure, by name. */
export function layerBlanks<L extends LayerHolder & { name: string }>(states: L[], m: LayerMeasure): L[] {
  return states.filter((l) => layerFigure(l, m) === undefined);
}

/** The heading over the law figures in a state's panel and the table. */
export const LAW_COPY = {
  heading: "Beyond legislation",
  wsHeading: "Your tracked bills",
  layers: { orders: "Executive orders", hearings: "Hearings", statutes: "Statutes" } satisfies Record<LawLayer, string>,
  newestOrder: "Newest order",
  measureLabel: "Measure",
  noData: "No data",
  noTracked: "No tracked bills",
  blankHeading: "Why some states are unshaded",
  notCounted: "Not counted yet.",
  openOrders: "Open executive orders",
  openHearings: "Open hearings",
  openCode: "Open the code",
  tableCaption: "Every legislature's executive orders, hearings, and stored code; select a heading to sort.",
} as const;

const DAY = 86_400_000;

/** A YYYY-MM-DD day `n` days from `day`. */
export function addDays(day: string, n: number): string {
  return new Date(Date.parse(`${day}T00:00:00Z`) + n * DAY).toISOString().slice(0, 10);
}

/** One ml.law_counts row, as the database returns it. */
export type LawCountRow = {
  abbr: string;
  local_today: string;
  session_start: string | null;
  orders_total: number | null;
  orders_30d: number | null;
  orders_year: number | null;
  newest_order_on: string | null;
  orders_source: LayerSource | null;
  hearings_upcoming: number | null;
  hearings_held: number | null;
  signins: number | null;
  hearings_source: LayerSource | null;
  code_sections: number | null;
  code_changed: number | null;
  code_bills: number | null;
  code_source: LayerSource | null;
  counted_at: string | null;
  time_zone?: string | null;
  /** core.statute_codes has a row for this abbreviation (K-652). */
  has_code?: boolean;
};

/**
 * One legislature's law figures, each linked to the list of the records behind it: the orders
 * list filtered to the state and the window, the hearings list for the same days, and the state's
 * code when Kestrel has a page for it (`hasCode`). Each window is the job's (kestrel_ml.dashboards.law).
 */
export function lawFigures(r: LawCountRow, hasCode: boolean): MapLaw {
  const f: MapLaw["figures"] = {};
  const today = r.local_today;
  const put = (m: LawMeasure, v: number | null, href: string | null) => {
    if (v !== null && v !== undefined) f[m] = { value: Number(v), href };
  };
  // `state` is the same filter as the orders list's `j`, as /hearings and /bills name it (K-594).
  const orders = `/executive-orders?state=${r.abbr}`;
  put("orders_30d", r.orders_30d, `${orders}&from=${addDays(today, -29)}&to=${today}`);
  put("orders_year", r.orders_year, `${orders}&from=${today.slice(0, 4)}-01-01&to=${today}`);
  const hearings = `/hearings?state=${r.abbr}`;
  put("hearings_upcoming", r.hearings_upcoming, `${hearings}&to=${addDays(today, 13)}`);
  const past = r.session_start ? `${hearings}&view=past&from=${r.session_start}` : `${hearings}&view=past`;
  put("hearings_held", r.session_start ? r.hearings_held : null, past);
  put("signins", r.session_start ? r.signins : null, past);
  const code = hasCode ? `/law/${r.abbr}` : null;
  put("code_sections", r.code_sections, code);
  put("code_changed", r.code_sections === null ? null : r.code_changed, code);
  put("code_bills", r.code_sections === null ? null : r.code_bills, code);
  const sources: MapLaw["sources"] = {};
  if (r.orders_source) sources.orders = r.orders_source;
  if (r.hearings_source) sources.hearings = r.hearings_source;
  if (r.code_source) sources.statutes = r.code_source;
  return {
    figures: f,
    newestOrder: r.newest_order_on,
    sources,
    countedAt: r.counted_at,
    ...(r.time_zone ? { timeZone: r.time_zone } : {}),
  };
}
