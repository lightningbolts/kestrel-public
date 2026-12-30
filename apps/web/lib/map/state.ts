// What the dashboards map shows, read from the page's query (view, mode, layer, overlay, score,
// chamber, and the count or rate scale and the score range of K-163). The map keeps the query in step as the reader changes it, so a link opens the same view.
import {
  isLayer,
  isMode,
  isOverlay,
  isScale,
  isScore,
  isScoreRange,
  modeScales,
  MODE_OVERLAY,
  type Layer,
  type Mode,
  type Overlay,
  type RepChamber,
  type Scale,
  type Score,
  type ScoreRange,
} from "./modes";
import { readBillType, type BillTypeGroup } from "./billTypes";
import { isLayerMode, layerMeasure, type LayerMeasure } from "./law";

export type MapView = "states" | "districts";

export type MapState = {
  view: MapView;
  mode: Mode;
  layer: Layer;
  overlay: Overlay;
  score: Score;
  chamber: RepChamber;
  /** Count or rate, as the reader chose it; null leaves each mode at its default. */
  scale: Scale | null;
  /** Absolute or relative score steps, as the reader chose them; null lets the data decide. */
  range: ScoreRange | null;
  /** The bill-type group every bill figure counts (K-453); "all" by default. */
  type: BillTypeGroup;
  /** The measure a law layer or workspace mode draws (K-594); null in every other mode. */
  measure?: LayerMeasure | null;
};

type SP = Record<string, string | string[] | undefined>;

function one(v: string | string[] | undefined): string | undefined {
  return Array.isArray(v) ? v[0] : v;
}

/** The map state the address asks for. `workspace` says the map has the workspace's own figures
 * (K-594): only then is the Tracked bills mode valid, and it is the default. */
export function initialState(sp: SP, { workspace = false }: { workspace?: boolean } = {}): MapState {
  const v = (k: string) => one(sp[k]);
  const mode = v("mode");
  const layer = v("layer");
  const overlay = v("overlay");
  const score = v("score");
  const scale = v("scale");
  const range = v("range");
  const fallback: Mode = workspace ? "workspace" : "bills";
  const picked: Mode = isMode(mode) && (workspace || mode !== "workspace") ? mode : fallback;
  return {
    view: v("view") === "districts" ? "districts" : "states",
    mode: picked,
    layer: isLayer(layer) ? layer : "lower",
    overlay: isOverlay(overlay) ? overlay : "party",
    score: isScore(score) ? score : "unity",
    chamber: v("chamber") === "upper" ? "upper" : "lower",
    scale: isScale(scale) ? scale : null,
    range: isScoreRange(range) ? range : null,
    type: readBillType(sp.type),
    measure: isLayerMode(picked) ? layerMeasure(picked, v("measure")) : null,
  };
}

/** The query keys the map owns; a link elsewhere on the page keeps them from the live address. */
export const MAP_KEYS = ["view", "mode", "layer", "overlay", "score", "chamber", "scale", "range", "type", "measure"] as const;

/** The query for a map state, as changes to the address: each of MAP_KEYS set or dropped. The
 * mode (and the chamber in Representation) is always kept, so a switch back to States finds it;
 * the Districts view adds its layer, overlay, and score. A chosen scale or score range is kept
 * where it applies; one left to its default stays out of the address. The bill type is kept in
 * both views, and "All" stays out. */
export function mapQuery(s: MapState): Record<(typeof MAP_KEYS)[number], string | null> {
  const states = s.view === "states";
  return {
    view: s.view,
    mode: s.mode,
    chamber: s.mode === "representation" ? s.chamber : null,
    layer: states ? null : s.layer,
    overlay: states ? null : s.overlay,
    score: !states && s.overlay === "score" ? s.score : null,
    scale: states && modeScales(s.mode) ? s.scale : null,
    range: !states && s.overlay === "score" ? s.range : null,
    type: s.type === "all" ? null : s.type,
    // A law layer's measure (K-594), kept in both views so a switch back finds it; its first
    // measure stays out of the address.
    measure: isLayerMode(s.mode) && s.measure && s.measure !== layerMeasure(s.mode, null) ? s.measure : null,
  };
}

/** The address of the map in a state, for a link that works without scripts: the national map,
 * or `base` (a workspace dashboard, with its own query kept). */
export function mapHref(s: MapState, base = "/dashboards"): string {
  const [path, own] = base.split("?");
  const q = new URLSearchParams(own ?? "");
  for (const [k, v] of Object.entries(mapQuery(s))) if (v) q.set(k, v);
  return `${path}?${q.toString()}`;
}

/** The map state after a switch between States and Districts: the figure on show carries over
 * when the other view has it (K-182), so Recent activity by state opens Recent activity by
 * district, and back. A state mode with no district version (Rising topic) keeps the overlay. The
 * mode stays as it was in Districts unless the reader picks a district figure (withOverlay), so
 * Rising topic is still there on the way back. */
export function switchView(s: MapState, view: MapView): MapState {
  if (view === s.view) return s;
  if (view === "states") return { ...s, view };
  const overlay = MODE_OVERLAY[s.mode];
  if (!overlay) return { ...s, view };
  return { ...s, view, overlay, score: s.mode === "bipartisan" ? "cosponsor_bipartisan" : s.score };
}

/** The map state after the reader picks a district overlay or score: the state mode follows when
 * it has a state version, so States then shows the same figure (K-182). */
export function withOverlay(s: MapState, patch: Pick<Partial<MapState>, "overlay" | "score">): MapState {
  const next = { ...s, ...patch };
  const mode = (Object.entries(MODE_OVERLAY) as [Mode, Overlay][]).find(
    ([m, o]) => o === next.overlay && (o !== "score" || (m === "bipartisan" && next.score === "cosponsor_bipartisan")),
  );
  return mode ? { ...next, mode: mode[0] } : next;
}
