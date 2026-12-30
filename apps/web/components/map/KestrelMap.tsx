"use client";
// The dashboards map (K-27, spec section 7 "Maps", design spec "Geographic map"): one MapLibre GL
// map for the national States and Districts views and for each district map page. The tiles are
// PMTiles files on our own R2 domain (lib/map/style.ts); features carry only an id, and this
// component joins the precomputed figures to them as feature state, so a mode or overlay change
// redraws only the map and its legend and the view stays where the reader left it.
//
// The map's frame has a fixed height, and every control keeps its place when the mode, layer or
// overlay changes, so nothing below it moves. The side panel and the legend sit inside the
// frame. The table under the map (rendered by the page) carries every figure, and it is the whole
// view when WebGL or the tiles are not available. docs/decisions/0082-maplibre-map.md
import "maplibre-gl/dist/maplibre-gl.css";
import "./map.css";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, useTransition, type FormEvent } from "react";
import type { Map as MapLibreMap, MapMouseEvent } from "maplibre-gl";
import { Fig, formatPace, formatValue, pacePlaces } from "@/components/Dashboard";
import { MenuSelect } from "@/components/MenuSelect";
import { PersonName } from "@/components/PersonName";
import { Segmented } from "@/components/Segmented";
import { SeatBar } from "@/components/SeatBar";
import type { Figure, Senator, SummaryMeasure } from "@/lib/data/dashboards";
import type { MapLegislature as Legislature } from "@/lib/map/mapStates";
import type { BehindSource } from "@/lib/sources";
import { locateAction, type LocateResult } from "@/lib/actions/mapLocate";
import { AddressCombobox } from "@/components/AddressCombobox";
import type { AddressSuggestion } from "@/lib/address-suggest";
import { SUGGEST_COPY } from "@/lib/finder-copy";
import { formatAsOf, formatCount, formatPercent } from "@/lib/format";
import { STATE_NAMES, isStateCode } from "@/lib/fips";
import { sourceName } from "@/lib/sources";
import { NotCurrent } from "../NotCurrent";
import { partyLetter } from "@/lib/party";
import {
  LAYER_OPTIONS,
  LAYERS,
  MODE_OPTIONS,
  MODES,
  modeOptions,
  OVERLAY_OPTIONS,
  OVERLAYS,
  REP_CHAMBERS,
  SCORE_OPTIONS,
  SCORE_RANGES,
  SCORES,
  allUnderMinimum,
  idleNote,
  stateBlanks,
  control,
  modeScales,
  modeWords,
  percentPlaces,
  perSeatPlaces,
  rateKind,
  scaleFor,
  scaleMeasure,
  shadedValue,
  districtFigure,
  overlayMeasure,
  repFigure,
  blankReason,
  districtBlank,
  districtReason,
  shadeDistricts,
  shadeStates,
  type Bin,
  type DistrictDatum,
  type DistrictMeasure,
  type Layer,
  type LayerData,
  type MapDatum,
  type Mode,
  type Overlay,
  type RepChamber,
  type Scale,
  type Score,
  type ScoreRange,
} from "@/lib/map/modes";
import { binLabels } from "@/lib/map/legend";
import { buildStyle, type StyleView, type TileManifest } from "@/lib/map/style";
import { COPY } from "@/lib/map/copy";
import { MapFrame, MapLegend, MapPanel, NO_DATA, clearOffset, keepClear, type LegendKey } from "./MapParts";
import {
  LAW_COPY,
  LAYER_MODES,
  MEASURES,
  blankWords,
  isLayerMode,
  layerBlanks,
  layerFigure,
  layerMeasure,
  layerSource,
  measureOptions,
  type LayerMeasure,
  type LayerMode,
} from "@/lib/map/law";
import { wsInSpan, wsSeries } from "@/lib/map/workspace";

import type { BillTypeGroup } from "@/lib/map/billTypes";
import { BillTypeMenu } from "./BillTypeMenu";
import { RANGE_COPY, RangeSlider } from "./RangeSlider";
import { US_BOUNDS, addHatch, createMap, placeTip, readColors, useFullScreen, useThemeTick } from "./engine";
import { askAiAbout } from "@/lib/ai/subjects/live";
import { districtMapMount, trendMount } from "@/lib/ai/subjects/mounts";
import { RANGE_MODES, clampSpan, defaultSpan, rangeStates, spanFromDay, spanToDay, weekStart, type Span, type WeekSeries } from "@/lib/map/range";
import { formatDate } from "@/lib/format";
import type { MapState, MapView } from "@/lib/map/state";
import { mapHref, mapQuery, switchView, withOverlay } from "@/lib/map/state";
import { replaceQuery } from "@/lib/liveQuery";
import { EMPTY_LOAD, fetchParts, joinLoaded, partsDone, partsStatus, withFailure, withPart, type LayerPart, type PartsLoad } from "@/lib/map/layerParts";

export type { MapState, MapView };

export type KestrelMapProps = {
  /** The tiles' base URL (TILES_URL), or null when none is set up. */
  tilesUrl: string | null;
  initial: MapState;
  /** The national map: every legislature, as mapStates trims it (K-325). */
  states?: Legislature[];
  /** A district map page: its one map and its districts. */
  district?: { key: string; name: string; chamberId: string; layer: Layer; bbox: number[]; data: LayerData };
  /** The Bill type menu's options (K-453); none leaves the menu out. */
  billTypes?: { value: BillTypeGroup; label: string }[];
  /** A workspace map (K-594): its Tracked bills mode, and the slider over its own bills' days. */
  workspace?: boolean;
  /** The day the workspace's introduced days and the map's weeks were counted, for its slider. */
  today?: string;
  /** Where the map's links point: the workspace dashboard keeps its own query (K-594). */
  basePath?: string;
  /** The modes the menu offers; all but the workspace's own on the public map (K-594). */
  modeChoices?: { value: Mode; label: string }[];
  /** Whether the page below mounts an Ask AI panel the map's side panel can switch (K-728). */
  askAi?: boolean;
};

/** The national Districts view's cache key for one layer counted for one bill type. */
export function layerKey(layer: Layer, type: BillTypeGroup): string {
  return `${layer}|${type}`;
}

/** The address of one layer's districts, for one bill type; "All" keeps the address it had. With
 * `part`, the address of that part alone (K-643). */
export function layerUrl(layer: Layer, type: BillTypeGroup, part?: number): string {
  const q = [type === "all" ? null : `type=${type}`, part === undefined ? null : `part=${part}`].filter(Boolean);
  return `/dashboards/layers/${layer}${q.length > 0 ? `?${q.join("&")}` : ""}`;
}

type Selection = { kind: "state"; abbr: string } | { kind: "district"; id: string } | null;
type Choices = { list: Extract<LocateResult, { status: "choices" }>["choices"]; more: boolean; asked: string | null };
type Status = "loading" | "ready" | "nowebgl" | "notiles" | "failed";

const SUMMARY_ROWS: { measure: SummaryMeasure; label: string }[] = [
  { measure: "introduced", label: "Bills this session" },
  { measure: "enacted", label: "Enacted" },
  { measure: "enactment_rate", label: "Enactment rate" },
  { measure: "acted_7d", label: "Acted on, last 7 days" },
  { measure: "actions_per_week", label: "Actions a week" },
  { measure: "median_days", label: "Median days to pass a chamber" },
  { measure: "bipartisan_share", label: "Bipartisan share" },
  { measure: "top_topic", label: "Rising topic" },
];
const DISTRICT_ROWS: { measure: DistrictMeasure; label: string }[] = [
  { measure: "sponsored", label: OVERLAYS.bills.label },
  { measure: "acted_7d", label: "Acted on, last 7 days" },
  { measure: "actions_per_week", label: "Actions a week" },
  { measure: "enacted", label: "Enacted" },
  { measure: "enactment_rate", label: "Enactment rate" },
  { measure: "median_days", label: "Median days to pass a chamber" },
  { measure: "unity", label: SCORES.unity.label },
  { measure: "missed_rate", label: SCORES.missed_rate.label },
  { measure: "cosponsor_bipartisan", label: SCORES.cosponsor_bipartisan.label },
  { measure: "polsby_popper", label: OVERLAYS.shape.label },
];

function measureFormat(measure: string): (v: number) => string {
  return (v: number) => formatValue({ measure: measure as Figure["measure"], value: v });
}

/** Whether the map shows party: the Legislators mode, or the Party overlay. */
function showsParty(view: MapView, mode: Mode, measure: DistrictMeasure | null): boolean {
  return view === "states" ? MODES[mode].draw === "party" || MODES[mode].draw === "senate" : measure === null;
}

/** A count per seat: two places under 10, one above (perSeatSnap rounds a legend step the same way). */
export function formatRate(v: number): string {
  return v.toLocaleString("en-US", { minimumFractionDigits: v < 10 ? 2 : 1, maximumFractionDigits: v < 10 ? 2 : 1 });
}

/** How the legend and the hover note write a shaded value. */
function valueFormat(view: MapView, mode: Mode, measure: DistrictMeasure | null, scale: Scale | null = null): (v: number) => string {
  if (view === "districts") return measureFormat(measure ?? "sponsored");
  // A law layer or workspace figure is a whole count (K-594).
  if (MODES[mode].draw === "law") return measureFormat("introduced");
  if (MODES[mode].draw === "representation") return (v: number) => `${v.toFixed(2)}×`;
  const kind = rateKind(mode, scale);
  if (kind === "per_seat") return formatRate;
  if (kind === "share") return formatPercent;
  return measureFormat(scaleMeasure(mode, scale) ?? "introduced");
}

/**
 * How the legend writes a step's edges: as valueFormat does, or with the `extra` places that
 * quantileBins added to keep close cutoffs apart (a per-seat figure, or a percent score).
 */
export function legendFormat(
  view: MapView,
  mode: Mode,
  measure: DistrictMeasure | null,
  scale: Scale | null,
  extra = 0,
  bins?: Bin[],
): (v: number) => string {
  // With the legend's steps known, every edge is written to one precision (K-322): "Over 9.60 to
  // 20.80", not "Over 9.60 to 20.8".
  if (bins && bins.length > 0) {
    const edges = bins.flatMap((b) => [b.lo, b.hi]);
    if (view === "states" && rateKind(mode, scale) === "per_seat") {
      const p = Math.max(...edges.map(perSeatPlaces)) + extra;
      return (v: number) => v.toLocaleString("en-US", { minimumFractionDigits: p, maximumFractionDigits: p });
    }
    const pace = view === "states" ? rateKind(mode, scale) === null && scaleMeasure(mode, scale) === "actions_per_week" : measure === "actions_per_week";
    if (pace) {
      // quantileBins may add places to keep close pace cutoffs apart (K-449).
      const p = pacePlaces(edges) + extra;
      return (v: number) => formatPace(v, p);
    }
  }
  if (extra > 0 && view === "states" && rateKind(mode, scale) === "per_seat") {
    return (v: number) => {
      const p = perSeatPlaces(v) + extra;
      return v.toLocaleString("en-US", { minimumFractionDigits: p, maximumFractionDigits: p });
    };
  }
  const percent =
    view === "districts"
      ? measure !== null && (measure in SCORES || measure === "enactment_rate")
      : rateKind(mode, scale) === "share" || ["enactment_rate", "bipartisan_share"].includes(scaleMeasure(mode, scale) ?? "");
  if (extra > 0 && percent) {
    return (v: number) => `${v.toFixed(percentPlaces(v) + extra)}%`;
  }
  return valueFormat(view, mode, measure, scale);
}

/** The legend's words for a state or district left unshaded. Every state or district with a
 * figure is shaded (K-449, decision 0505), so a blank one has no figure: no data. A map left
 * blank by the 20-bill rule says so in its note (allUnderMinimum). */
function unshadedLabel(view: MapView, mode: Mode, measure: DistrictMeasure | null, scale: Scale | null = null): string {
  if (view === "states" && mode === "representation") return COPY.legend.noPopulation;
  if (view === "states" && mode === "topics") return COPY.legend.noTopic;
  if (measure === "polsby_popper") return COPY.legend.noShape;
  void scale;
  return NO_DATA;
}

/** The legend's words for a party key. */
function partyLabel(key: string | null, view: MapView): string {
  switch (key) {
    case "dem":
      return COPY.legend.dem;
    case "rep":
      return COPY.legend.rep;
    case "ind":
      return COPY.legend.ind;
    case "split":
      return view === "states" ? COPY.legend.splitStates : COPY.legend.splitDistricts;
    case "vacant":
      return COPY.legend.vacant;
    case "none":
      return COPY.legend.noMajority;
    default:
      return COPY.noMembers;
  }
}

export function KestrelMap({
  tilesUrl,
  initial,
  states = [],
  district,
  billTypes = [],
  workspace = false,
  today,
  basePath = "/dashboards",
  modeChoices,
  askAi = false,
}: KestrelMapProps) {
  const fixed = district !== undefined;
  const modes = modeChoices ?? (workspace ? modeOptions(true) : MODE_OPTIONS);
  const [s, setS] = useState<MapState>(fixed ? { ...initial, view: "districts", layer: district.layer } : initial);
  // Each national layer's load, by layerKey: the parts in so far (K-643, decision 0655).
  const [loads, setLoads] = useState<Partial<Record<string, PartsLoad>>>({});
  const [selected, setSelected] = useState<Selection>(null);
  const [status, setStatus] = useState<Status>(tilesUrl ? "loading" : "notiles");
  const [manifest, setManifest] = useState<TileManifest | null>(null);
  const [pinMode, setPinMode] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [choices, setChoices] = useState<Choices | null>(null);
  const [borders, setBorders] = useState(true);
  // The time slider (K-475): each bill type's weeks, loaded once, and the span the handles mark,
  // null until the reader moves one (the map then shows the session, as it always has).
  const [weeks, setWeeks] = useState<Partial<Record<string, WeekSeries>>>({});
  const [pickedSpan, setSpan] = useState<Span | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const { full, setFull, toggleFull } = useFullScreen(rootRef);
  const [finding, startFinding] = useTransition();
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const shadedIds = useRef<{ source: string; ids: string[] }>({ source: "", ids: [] });
  const selectedRef = useRef<{ source: string; id: string } | null>(null);
  const pinModeRef = useRef(false);
  const hoverRef = useRef<{ source: string; id: string } | null>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const themeTick = useThemeTick();

  const update = useCallback(
    (patch: Partial<MapState>) => {
      setS((prev) => ({ ...prev, ...patch }));
      setSelected(null);
    },
    [],
  );
  // A district figure picked by the reader carries the state mode with it (K-182).
  const pickOverlay = useCallback((patch: Pick<Partial<MapState>, "overlay" | "score">) => {
    setS((prev) => withOverlay(prev, patch));
    setSelected(null);
  }, []);

  // The address follows the map in place (history.replaceState, no request), so it stays a working
  // link and the links under the map keep the mode (decision 0126). The first render keeps the
  // address the page was opened with.
  const opened = useRef(true);
  useEffect(() => {
    if (opened.current) {
      opened.current = false;
      return;
    }
    if (!fixed) replaceQuery(mapQuery(s));
    // A district map page keeps its overlay, score, and score range in the address (K-163).
    else {
      const q = mapQuery(s);
      replaceQuery({ overlay: s.overlay === "party" ? null : s.overlay, score: q.score, range: q.range });
    }
  }, [fixed, s]);

  // A district map page's districts come from the page, read again for each bill type; the national
  // Districts view loads each layer for each bill type once (K-453).
  // The national layer comes in parts; the map draws the parts in so far.
  const load = fixed ? null : (loads[layerKey(s.layer, s.type)] ?? EMPTY_LOAD);
  const loaded = useMemo(() => (load ? joinLoaded(load) : null), [load]);
  const data = s.view !== "districts" ? undefined : fixed ? district.data : (loaded ?? undefined);
  const layerDone = fixed || (load !== null && partsDone(load));
  const typeQuery = s.type === "all" ? "" : `?type=${s.type}`;
  // The weeks for the bill type shown, read once per type after the map opens (a light, cached
  // read of stored counts); the slider adds them up in the browser.
  // Weeks the job has not counted yet (no rows) leave the slider dimmed and the map on the session.
  const series = weeks[s.type]?.computedAt ? weeks[s.type]! : null;
  // The workspace's own weeks: its tracked bills by the day each was introduced (K-594, decision
  // 0527 point 8). The slider applies to the Tracked bills measure only.
  const wsDays = today ?? new Date().toISOString().slice(0, 10);
  const wsWeeks = useMemo(() => (workspace ? wsSeries(states, wsDays) : null), [workspace, states, wsDays]);
  const measure = s.view === "districts" ? overlayMeasure(s.overlay, s.score) : null;
  const layerMode = s.view === "states" && isLayerMode(s.mode) ? s.mode : null;
  const lawMeasure = layerMode ? layerMeasure(layerMode, s.measure) : null;
  const wsRanged = workspace && s.view === "states" && pickedSpan !== null && wsWeeks !== null && lawMeasure === "tracked";
  useEffect(() => {
    if (fixed || s.view !== "states" || weeks[s.type] || (workspace && isLayerMode(s.mode))) return;
    let gone = false;
    fetch(`/dashboards/weeks${typeQuery}`)
      .then((r) => (r.ok ? (r.json() as Promise<WeekSeries>) : null))
      .then((w) => {
        if (!gone && w) setWeeks((prev) => ({ ...prev, [s.type]: w }));
      })
      .catch(() => {});
    return () => {
      gone = true;
    };
  }, [fixed, s.view, s.type, typeQuery, weeks, workspace, s.mode]);
  // Default time-range modes (Bill activity, Pace, Enacted) to the exact date window shown on
  // the slider once weeks load, so legislatures whose new session just started (e.g. CA 2027-2028)
  // are compared apples-to-apples over the same calendar window rather than mismatched session lengths (K-886).
  const span = useMemo(
    () => pickedSpan ?? (s.view === "states" && series !== null && RANGE_MODES.has(s.mode) ? defaultSpan(series) : null),
    [pickedSpan, s.view, series, s.mode],
  );
  const ranged = s.view === "states" && span !== null && series !== null && RANGE_MODES.has(s.mode);
  // The slider's chosen weeks as a trend subject (K-728): whole weeks, Monday to Monday, so the
  // facts builder's stored week keys match what the slider counted. Only a chosen state can be
  // asked about, because a trend is one legislature's weeks. The trend's as-of is that state's own
  // count time, not the newest across every legislature (finding 2): the builder dates its facts
  // by this scope's rows, and one legislature at a time is refreshed (decision 0689).
  const askTrend = useCallback(
    (abbr: string) => {
      if (!series || !span) return;
      const c = clampSpan(span, series.weeks);
      askAiAbout(trendMount(abbr, s.type, weekStart(series, c.from), weekStart(series, c.to), series.states[abbr]?.computedAt ?? null));
    },
    [series, span, s.type],
  );
  // The legislatures as the map draws them: with the active span's counts in time-range modes.
  const shown = useMemo(() => {
    if (wsRanged && wsWeeks && pickedSpan) {
      return wsInSpan(states, { from: spanFromDay(wsWeeks, pickedSpan), to: spanToDay(wsWeeks, pickedSpan) });
    }
    return ranged && series && span ? rangeStates(states, series, span, s.type) : states;
  }, [wsRanged, wsWeeks, ranged, series, pickedSpan, span, states, s.type]);
  const statesByAbbr = useMemo(() => new Map(shown.map((l) => [l.abbr, l])), [shown]);
  const districtsById = useMemo(() => new Map((data?.districts ?? []).map((d) => [d.id, d])), [data]);
  const mapsByKey = useMemo(() => new Map((data?.maps ?? []).map((m) => [m.key, m])), [data]);

  // What each state or district is drawn as, in the current mode or overlay.
  const shading = useMemo(() => {
    if (s.view === "states") {
      const sm = shadeStates(shown, s.mode, s.chamber, s.scale, s.measure);
      return { kind: "states" as const, ...sm, range: null, extent: null };
    }
    if (!data) return { kind: "districts" as const, shades: [], bins: [] as Bin[], range: null, extent: null };
    return { kind: "districts" as const, ...shadeDistricts(data, s.overlay, s.score, s.range) };
  }, [s.view, s.mode, s.chamber, s.scale, s.measure, s.overlay, s.score, s.range, shown, data]);

  const source = s.view === "states" ? "states" : s.layer;

  // The hover note: the shape's name and what it is drawn as, in the legend's words.
  const describe = useMemo(() => {
    const byId = new Map<string, { key: string | null; value: number | null }>(
      shading.kind === "states" ? shading.shades.map((x) => [x.abbr, x]) : shading.shades.map((x) => [x.id, x]),
    );
    const party = showsParty(s.view, s.mode, measure);
    const fmt = valueFormat(s.view, s.mode, measure, s.scale);
    return (id: string): { name: string; detail: string } | null => {
      let name: string;
      let topic = "";
      if (s.view === "states") {
        const l = statesByAbbr.get(id);
        if (!l) return null;
        name = l.name;
        if (s.mode === "topics") topic = l.figures.top_topic?.label ?? "";
      } else {
        const d = districtsById.get(id);
        if (!d) return null;
        const m = mapsByKey.get(d.map);
        name = m ? `${m.name}: ${d.name}` : d.name;
      }
      const x = byId.get(id);
      if (s.view === "states" && MODES[s.mode].draw === "senate") {
        const sen = statesByAbbr.get(id)?.senators ?? [];
        return { name, detail: sen.length ? sen.map((p) => `${p.name} (${partyLetter(p.party)})`).join(", ") : COPY.legend.senateNone };
      }
      if (s.view === "states" && lawMeasure) {
        const l = statesByAbbr.get(id);
        const f = l ? layerFigure(l, lawMeasure) : undefined;
        if (!f) return { name, detail: `${NO_DATA}. ${blankWords(lawMeasure)}` };
        return { name, detail: `${MEASURES[lawMeasure].label}: ${fmt(f.value)}` };
      }
      if (party) return { name, detail: partyLabel(x?.key ?? null, s.view) };
      if (x?.value === null || x?.value === undefined || !x.key) {
        return { name, detail: unshadedLabel(s.view, s.mode, measure, s.scale) };
      }
      return { name, detail: topic ? `${topic} ${fmt(x.value)}` : fmt(x.value) };
    };
  }, [shading, s.view, s.mode, s.scale, measure, lawMeasure, statesByAbbr, districtsById, mapsByKey]);

  // Load the manifest, MapLibre and PMTiles, then make the map. Runs once.
  useEffect(() => {
    if (!tilesUrl) {
      setStatus("notiles");
      return;
    }
    let cancelled = false;
    let map: MapLibreMap | null = null;
    (async () => {
      try {
        if (!container.current) return;
        const view: StyleView = { shapes: fixed ? district.layer : initial.view === "states" ? "states" : initial.layer, split: [], stale: [] };
        const bbox = district?.bbox;
        const made = await createMap({
          tilesUrl,
          container: container.current,
          view,
          bounds: bbox && bbox.length === 4 ? [[bbox[0]!, bbox[1]!], [bbox[2]!, bbox[3]!]] : US_BOUNDS,
          cancelled: () => cancelled,
        });
        if (!made) return;
        map = made.map;
        if (cancelled) return;
        mapRef.current = map;
        setManifest(made.manifest);
        setStatus("ready");
      } catch (error) {
        // MapLibre's constructor throws this when the browser cannot make a WebGL2 context. The map
        // finds out here rather than from a test canvas first: a throwaway WebGL context cost up to
        // 3 s in a browser without a GPU (UI test 2026-11-25, F-22).
        if ((error as Error | null)?.name === "GPUInitializationError") {
          if (!cancelled) setStatus("nowebgl");
          return;
        }
        console.warn("map failed to load", error);
        if (!cancelled) setStatus("failed");
      }
    })();
    return () => {
      cancelled = true;
      mapRef.current = null;
      map?.remove();
    };
    // The map is made once; later changes go through the effects below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The national Districts view loads one layer's districts when it is first shown, in parts
  // (K-643, decision 0655): part 0, which gives the part count, then the rest a few at a time.
  // Each part is drawn as it arrives. A load keeps going when the reader switches layer or bill
  // type, so coming back finds it further on; it stops only when the map goes away.
  const started = useRef(new Set<string>());
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  /** Fetch a layer's parts: all of them (`only` null, or a failed part 0), or the failed ones named. */
  const runParts = useCallback(async (layer: Layer, type: BillTypeGroup, only: readonly number[] | null) => {
    const key = layerKey(layer, type);
    const stopped = () => !alive.current;
    const put = (fn: (l: PartsLoad) => PartsLoad) => setLoads((prev) => ({ ...prev, [key]: fn(prev[key] ?? EMPTY_LOAD) }));
    const get = async (n: number): Promise<LayerPart> => {
      const r = await fetch(layerUrl(layer, type, n));
      if (!r.ok) throw new Error(`part ${n}: ${r.status}`);
      return (await r.json()) as LayerPart;
    };
    const onPart = (p: LayerPart) => put((l) => withPart(l, p));
    const onFail = (n: number, error: unknown) => {
      console.warn("layer part failed to load", error);
      put((l) => withFailure(l, n));
    };
    let todo: number[];
    if (only === null || only.includes(0)) {
      put((l) => ({ ...l, failed: [] }));
      let first: LayerPart;
      try {
        first = await get(0);
      } catch (error) {
        if (!stopped()) onFail(0, error);
        return;
      }
      if (stopped()) return;
      onPart(first);
      todo = Array.from({ length: Math.max(0, first.parts - 1) }, (_, i) => i + 1);
    } else {
      todo = [...only];
      put((l) => ({ ...l, failed: l.failed.filter((n) => !todo.includes(n)) }));
    }
    await fetchParts(todo, get, onPart, onFail, { stopped });
  }, []);
  useEffect(() => {
    const key = layerKey(s.layer, s.type);
    if (fixed || s.view !== "districts" || started.current.has(key)) return;
    started.current.add(key);
    void runParts(s.layer, s.type, null);
  }, [fixed, s.view, s.layer, s.type, runParts]);
  const partsWords =
    load && s.view === "districts" && status === "ready" ? partsStatus(load, COPY.layerParts.nouns[s.layer], COPY.layerParts) : null;

  // Redraw: the style for the view and theme, then each feature's shade as feature state.
  useEffect(() => {
    const map = mapRef.current;
    if (status !== "ready" || !map || !manifest || !tilesUrl) return;
    const colors = readColors();
    const split =
      shading.kind === "states"
        ? shading.shades.filter((x) => x.key === "split").map((x) => x.abbr)
        : shading.shades.filter((x) => x.key === "split").map((x) => x.id);
    const stale = s.view === "states" ? states.filter((l) => behindFor(l, s.mode, s.scale).length > 0).map((l) => l.abbr) : [];
    const view: StyleView = {
      shapes: source as StyleView["shapes"],
      split,
      stale,
      borders,
    };
    addHatch(map, colors);
    map.setStyle(buildStyle(tilesUrl, manifest, colors, view) as never, { diff: true });
    const apply = () => {
      const prev = shadedIds.current;
      // The style keeps only the shown shapes' source, so a layer left behind has none to clear.
      if (prev.source && map.getSource(prev.source)) map.removeFeatureState({ source: prev.source, sourceLayer: prev.source });
      const ids: string[] = [];
      if (shading.kind === "states") {
        for (const x of shading.shades) {
          ids.push(x.abbr);
          map.setFeatureState({ source: "states", sourceLayer: "states", id: x.abbr }, { k: x.key ?? "none" });
        }
      } else {
        for (const x of shading.shades) {
          ids.push(x.id);
          map.setFeatureState({ source, sourceLayer: source, id: x.id }, { k: x.key ?? "none" });
        }
      }
      shadedIds.current = { source, ids };
      const sel = selectedRef.current;
      if (sel && map.getSource(sel.source)) map.setFeatureState({ source: sel.source, sourceLayer: sel.source, id: sel.id }, { sel: true });
    };
    if (map.isStyleLoaded()) apply();
    else map.once("idle", apply);
  }, [status, manifest, tilesUrl, shading, source, s.view, s.mode, s.scale, states, themeTick, borders]);

  // The selected state or district: a heavy outline.
  useEffect(() => {
    const map = mapRef.current;
    if (status !== "ready" || !map) return;
    const prev = selectedRef.current;
    if (prev && map.getSource(prev.source)) map.setFeatureState({ source: prev.source, sourceLayer: prev.source, id: prev.id }, { sel: false });
    const id = selected?.kind === "state" ? selected.abbr : selected?.kind === "district" ? selected.id : null;
    selectedRef.current = id ? { source, id } : null;
    if (id) map.setFeatureState({ source, sourceLayer: source, id }, { sel: true });
  }, [selected, source, status]);

  // The state the reader is looking at: the selected state or district, the district map's own
  // state, or the state under the middle of the map once zoomed in. An address search adds it to
  // a line with no state or ZIP code, lists its matches first, and flags a match elsewhere.
  const contextState = useCallback((): string | null => {
    const known = (abbr: string | null | undefined) => {
      const a = abbr?.toLowerCase();
      return isStateCode(a) ? a : null;
    };
    const ofDistrict = (id: string) => {
      const d = districtsById.get(id);
      if (!d) return null;
      // A U.S. House map is "us"; its codes carry the state ("WA-7").
      return known(mapsByKey.get(d.map)?.abbr) ?? known(d.code.split("-")[0]);
    };
    if (selected?.kind === "state") return known(selected.abbr);
    if (selected?.kind === "district") return ofDistrict(selected.id);
    if (district) return known(mapsByKey.get(district.key)?.abbr);
    const map = mapRef.current;
    if (!map || status !== "ready" || map.getZoom() < 5) return null;
    const hit = map.queryRenderedFeatures(map.project(map.getCenter()), { layers: ["shade"] })[0];
    const id = hit?.id === undefined ? null : String(hit.id);
    if (!id) return null;
    return s.view === "states" ? known(id) : ofDistrict(id);
  }, [selected, district, mapsByKey, districtsById, status, s.view]);

  const showPoint = useCallback(
    (res: LocateResult, asked: string | null = null) => {
      const map = mapRef.current;
      if (res.status === "choices") {
        setChoices({ list: res.choices, more: res.more, asked });
        setMessage(null);
        return;
      }
      setChoices(null);
      if (res.status !== "found") {
        setMessage(COPY.locate[res.status]);
        return;
      }
      // A match in another state than the one the reader was looking at.
      const elsewhere =
        asked && isStateCode(res.stateAbbr) && res.stateAbbr !== asked && isStateCode(asked)
          ? COPY.locate.otherStateMap.replace("{found}", STATE_NAMES[res.stateAbbr]!).replace("{state}", STATE_NAMES[asked]!)
          : null;
      setMessage(elsewhere);
      if (map) {
        const pin = map.getSource("pin") as { setData?: (d: unknown) => void } | undefined;
        pin?.setData?.({
          type: "FeatureCollection",
          features: [{ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: [res.lon, res.lat] } }],
        });
        // The point lands in the middle of the part of the frame the panel leaves clear.
        const frame = container.current?.parentElement;
        map.flyTo({
          center: [res.lon, res.lat],
          zoom: Math.max(map.getZoom(), s.view === "states" ? 5 : 8),
          offset: frame ? clearOffset(frame) : [0, 0],
        });
      }
      if (s.view === "states") {
        if (res.stateAbbr && statesByAbbr.has(res.stateAbbr)) setSelected({ kind: "state", abbr: res.stateAbbr });
        else setSelected(null);
        return;
      }
      const hit = res.districts.find((d) => districtsById.has(d.id));
      if (hit) setSelected({ kind: "district", id: hit.id });
      else {
        setSelected(null);
        setMessage(elsewhere ?? COPY.locate.noDistrict);
      }
    },
    [s.view, statesByAbbr, districtsById],
  );

  // Clicks: select what is under the pointer, or drop the pin there.
  useEffect(() => {
    const map = mapRef.current;
    if (status !== "ready" || !map) return;
    // The shape under the pointer, unless the sea or a lake is drawn over it there.
    const shapeAt = (point: MapMouseEvent["point"]) => {
      const layers = map.getLayer("water-top") ? ["shade", "water-top"] : ["shade"];
      const top = map.queryRenderedFeatures(point, { layers })[0];
      return top?.layer.id === "shade" ? top : undefined;
    };
    const onClick = (e: MapMouseEvent) => {
      if (pinModeRef.current) {
        pinModeRef.current = false;
        setPinMode(false);
        startFinding(async () => showPoint(await locateAction({ lat: e.lngLat.lat, lon: e.lngLat.lng })));
        return;
      }
      const hit = shapeAt(e.point);
      const id = hit?.id === undefined ? null : String(hit.id);
      const next: Selection = !id
        ? null
        : s.view === "states"
          ? statesByAbbr.has(id)
            ? { kind: "state", abbr: id }
            : null
          : districtsById.has(id)
            ? { kind: "district", id }
            : null;
      setSelected(next);
      // The panel opens over the map; a shape clicked where it or the legend sits moves into the clear part.
      const frame = container.current?.parentElement;
      const shift = next && frame ? keepClear(frame, e.point) : null;
      if (shift) map.panBy(shift, { duration: 300 });
    };
    const setHover = (id: string | null) => {
      const prev = hoverRef.current;
      if (prev && prev.source === source && prev.id === id) return;
      if (prev && map.getSource(prev.source)) map.setFeatureState({ source: prev.source, sourceLayer: prev.source, id: prev.id }, { hov: false });
      hoverRef.current = id ? { source, id } : null;
      if (id) map.setFeatureState({ source, sourceLayer: source, id }, { hov: true });
    };
    const hideTip = () => {
      setHover(null);
      if (tipRef.current) tipRef.current.hidden = true;
    };
    const onMove = (e: MapMouseEvent) => {
      if (pinModeRef.current) {
        map.getCanvas().style.cursor = "crosshair";
        hideTip();
        return;
      }
      const hit = shapeAt(e.point);
      const id = hit?.id === undefined ? null : String(hit.id);
      const about = id ? describe(id) : null;
      map.getCanvas().style.cursor = about ? "pointer" : "";
      if (!about) return hideTip();
      setHover(id);
      const tip = tipRef.current;
      if (!tip) return;
      tip.children[0]!.textContent = about.name;
      tip.children[1]!.textContent = about.detail;
      tip.hidden = false;
      placeTip(tip, e.point, map.getContainer());
    };
    const canvas = map.getCanvasContainer();
    map.on("click", onClick);
    map.on("mousemove", onMove);
    canvas.addEventListener("mouseleave", hideTip);
    return () => {
      map.off("click", onClick);
      map.off("mousemove", onMove);
      canvas.removeEventListener("mouseleave", hideTip);
      hideTip();
    };
  }, [status, s.view, source, statesByAbbr, districtsById, showPoint, describe]);

  const onFind = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const address = String(new FormData(e.currentTarget).get("address") ?? "");
    const asked = contextState();
    setChoices(null);
    startFinding(async () => showPoint(await locateAction({ address, stateAbbr: asked }), asked));
  };

  // A suggestion (decision 0133): its full line goes to the geocoder, its point stands in if needed.
  const pickSuggestion = (c: Pick<AddressSuggestion, "line" | "lat" | "lon" | "exact">, asked = contextState()) => {
    setChoices(null);
    const hint = c.exact ? { lat: c.lat, lon: c.lon } : null;
    startFinding(async () => showPoint(await locateAction({ address: c.line, stateAbbr: asked, hint, picked: true }), asked));
  };

  const pick = (c: Choices["list"][number]) => {
    const asked = choices?.asked ?? null;
    if (c.line) return pickSuggestion({ line: c.line, lat: c.lat, lon: c.lon, exact: c.exact ?? false }, asked);
    setChoices(null);
    startFinding(async () => showPoint(await locateAction({ lat: c.lat, lon: c.lon }), asked));
  };

  const togglePin = () => {
    pinModeRef.current = !pinMode;
    setPinMode(!pinMode);
    setChoices(null);
    setMessage(pinModeRef.current ? COPY.pinPrompt : null);
  };

  const panelTitle = (sel: NonNullable<Selection>): string => {
    if (sel.kind === "state") return statesByAbbr.get(sel.abbr)?.name ?? sel.abbr;
    const d = districtsById.get(sel.id);
    if (!d) return sel.id;
    const m = mapsByKey.get(d.map);
    return m ? `${m.name}: ${d.name}` : d.name;
  };

  // The span's first and last day, as the slider shows them, when it is in use.
  const spanDays =
    wsRanged && wsWeeks && pickedSpan
      ? { from: spanFromDay(wsWeeks, pickedSpan), to: spanToDay(wsWeeks, pickedSpan) }
      : ranged && series && span
        ? { from: spanFromDay(series, span), to: spanToDay(series, span) }
        : null;
  const spanWords =
    spanDays && wsRanged
      ? `${MEASURES.tracked.words} ${COPY.span.labels.introduced} from {from} to {to}.`.replace("{from}", formatDate(spanDays.from)).replace("{to}", formatDate(spanDays.to))
      : spanDays && (s.mode === "bills" || s.mode === "pace" || s.mode === "enacted")
        ? COPY.span[s.mode][scaleFor(s.mode, s.scale) === "rate" ? "rate" : "count"]
            .replace("{from}", formatDate(spanDays.from))
            .replace("{to}", formatDate(spanDays.to))
        : null;
  const words =
    s.view === "states"
      ? (spanWords ?? modeWords(s.mode, s.scale, s.measure))
      : `${LAYERS[s.layer].words} ${s.overlay === "score" ? `${SCORES[s.score].words} ${COPY.range[shading.range ?? "absolute"]}` : OVERLAYS[s.overlay].words}`;
  const scales = modeScales(s.mode);
  const scale = scaleFor(s.mode, s.scale);

  if (status === "nowebgl" || status === "notiles" || status === "failed") {
    // The frame keeps its height with no map in it, so the page under it does not move.
    return (
      <div className="kmap" data-map="">
        <MapFrame fallback={{ status, words: COPY.fallback[status] }} />
      </div>
    );
  }

  return (
    <div
      ref={rootRef}
      className="kmap"
      data-map=""
      data-full={full ? "" : undefined}
      // Escape closes the details panel wherever focus is in the map block: the map, the panel, or the
      // search, and then leaves the pinned full-screen view (the browser handles its own full screen).
      onKeyDown={(e) => {
        if (e.key !== "Escape") return;
        if (selected) setSelected(null);
        else if (full && !document.fullscreenElement) setFull(false);
      }}
    >
      {/* One toolbar in three groups (K-475, decision 0527): what to map, how to measure, and the view
          actions at the row's right end. Every control is one height and the row centers them on one
          line. Each view's controls share a stacked cell with the other view's, so switching views
          never re-wraps the row and the frame under it stays put. */}
      <div className="kmap-controls" role="toolbar" aria-label={COPY.toolbarLabel}>
        <div className="kmap-tb" data-tb="what">
          {fixed ? null : (
            <Segmented
              label={COPY.viewLabel}
              current={s.view}
              onNavigate={(href) => update(switchView(s, href.includes("view=districts") ? "districts" : "states"))}
              options={[
                { value: "states", label: COPY.views.states, href: mapHref(switchView(s, "states"), basePath) },
                { value: "districts", label: COPY.views.districts, href: mapHref(switchView(s, "districts"), basePath) },
              ]}
            />
          )}
          {fixed ? null : (
            <span className="kmap-stack">
              <span className="kmap-group" hidden={s.view !== "states"} inert={s.view !== "states"} data-group="states">
                <MenuSelect
                  name="mode"
                  label={COPY.modeLabel}
                  options={modes}
                  defaultValue={s.mode}
                  onChange={(v) => {
                    const mode = v as Mode;
                    update({ mode, measure: isLayerMode(mode) ? layerMeasure(mode, null) : null });
                  }}
                />
              </span>
              <span className="kmap-group" hidden={s.view !== "districts"} inert={s.view !== "districts"} data-group="districts">
                <MenuSelect
                  name="layer"
                  label={COPY.layerLabel}
                  options={LAYER_OPTIONS}
                  defaultValue={s.layer}
                  onChange={(v) => update({ layer: v as Layer })}
                />
              </span>
            </span>
          )}
          {/* Both views count the same bill types (K-453), so the menu sits outside the stacks. */}
          {billTypes.length > 0 ? <BillTypeMenu current={s.type} options={billTypes} onPick={(type) => update({ type })} /> : null}
        </div>
        <div className="kmap-tb" data-tb="measure">
          <span className="kmap-stack">
            {fixed ? null : (
              <span className="kmap-group" hidden={s.view !== "states"} inert={s.view !== "states"} data-group="states">
                {/* Count or Per seat, or the chamber in the one mode that has no scale: one slot. */}
                <span className="kmap-stack">
                  <span className="kmap-slot" data-shown={scales ? "" : undefined} inert={!scales}>
                    <Segmented
                      label={COPY.scaleLabel}
                      current={scale}
                      scroll={false}
                      onNavigate={(href) => update({ scale: href.includes("scale=count") ? "count" : "rate" })}
                      options={[
                        { value: "count", label: COPY.count, href: mapHref({ ...s, scale: "count" }, basePath) },
                        { value: "rate", label: scales?.rate.label ?? "Per seat", href: mapHref({ ...s, scale: "rate" }, basePath) },
                      ]}
                    />
                  </span>
                  <span className="kmap-slot" data-shown={s.mode === "representation" ? "" : undefined} inert={s.mode !== "representation"}>
                    <MenuSelect
                      name="chamber"
                      label={COPY.chamberLabel}
                      options={REP_CHAMBERS}
                      defaultValue={s.chamber}
                      onChange={(v) => update({ chamber: v as RepChamber })}
                    />
                  </span>
                </span>
                {/* A law layer or the workspace's figures offer their measures here (K-594). */}
                {layerMode ? (
                  <MenuSelect
                    name="measure"
                    label={LAW_COPY.measureLabel}
                    options={measureOptions(layerMode)}
                    defaultValue={lawMeasure ?? layerMeasure(layerMode, null)}
                    onChange={(v) => update({ measure: v as LayerMeasure })}
                  />
                ) : null}
              </span>
            )}
            <span className="kmap-group" hidden={s.view !== "districts"} inert={s.view !== "districts"} data-group="districts">
              <MenuSelect
                name="overlay"
                label={COPY.overlayLabel}
                options={OVERLAY_OPTIONS}
                defaultValue={s.overlay}
                onChange={(v) => pickOverlay({ overlay: v as Overlay })}
              />
              {/* The score and its range follow the overlay, at the group's end, so the space they keep
                  when hidden sits before the view actions, never between two shown controls. */}
              <span className="kmap-slot" data-shown={s.overlay === "score" ? "" : undefined} inert={s.overlay !== "score"}>
                <MenuSelect
                  name="score"
                  label={COPY.scoreLabel}
                  options={SCORE_OPTIONS}
                  defaultValue={s.score}
                  onChange={(v) => pickOverlay({ score: v as Score })}
                />
              </span>
              <span className="kmap-slot" data-shown={s.overlay === "score" ? "" : undefined} inert={s.overlay !== "score"}>
                <Segmented
                  label={COPY.rangeLabel}
                  current={shading.range ?? "absolute"}
                  scroll={false}
                  onNavigate={(href) => update({ range: href.includes("range=relative") ? "relative" : "absolute" })}
                  options={SCORE_RANGES.map((r) => ({
                    value: r.value,
                    label: r.label,
                    href: fixed
                      ? `/dashboards/districts/${district.key}?overlay=score&score=${s.score}&range=${r.value}${s.type === "all" ? "" : `&type=${s.type}`}`
                      : mapHref({ ...s, range: r.value }, basePath),
                  }))}
                />
              </span>
            </span>
          </span>
        </div>
        <div className="kmap-tb" data-tb="view">
          <button type="button" className="btn ghost" onClick={() => setBorders((b) => !b)}>
            {borders ? COPY.bordersOn : COPY.bordersOff}
          </button>
          <button type="button" className="btn ghost" onClick={toggleFull}>
            {full ? COPY.exitFullScreen : COPY.fullScreen}
          </button>
        </div>
      </div>
      <p className="note kmap-words" data-words="" data-label="">
        {words}
        {s.view === "states" && allUnderMinimum(shown, s.mode, s.scale) ? <> {COPY.allUnderMinimum}</> : null}
        {/* The idle note counts the last four weeks, so it is the session's words only. */}
        {s.view === "states" && !ranged && idleNote(states, s.mode, s.scale) ? <span data-idle=""> {idleNote(states, s.mode, s.scale)}</span> : null}
        {s.view === "districts" && s.mode === "topics" && !fixed ? <span data-no-topic=""> {COPY.noTopicDistricts}</span> : null}
      </p>
      {/* The time slider (K-475, decision 0527): the States view's bill counts, actions, and
          enactments between two weeks. Its row keeps its place in the Districts view and in the
          modes it does not apply to, so the frame under it never moves. */}
      {fixed ? null : (
        <div className="kmap-range" hidden={s.view !== "states"} inert={s.view !== "states"}>
          <RangeSlider
            series={wsRanged || (workspace && lawMeasure === "tracked") ? wsWeeks : series}
            span={span}
            disabled={workspace && lawMeasure === "tracked" ? wsWeeks === null : !RANGE_MODES.has(s.mode)}
            onChange={setSpan}
          />
        </div>
      )}
      <MapFrame busy={status === "loading"} panelOpen={selected !== null}>
        <div ref={container} className="kmap-canvas" role="region" aria-label={COPY.mapLabel} />
        {status === "loading" ? <p className="kmap-loading">{COPY.loading}</p> : null}
        {/* A layer's load (K-643): in the middle of the empty frame until the first part is in, then
            at the frame's top, over the map, so nothing on the page moves as the parts arrive. */}
        {partsWords && load ? (
          <div className={data ? "kmap-parts" : "kmap-loading kmap-parts-first"} role="status" aria-live="polite" data-layer-parts="">
            <span>{partsWords}</span>
            {load.failed.length > 0 ? (
              <button type="button" className="btn ghost" onClick={() => void runParts(s.layer, s.type, load.failed)}>
                {COPY.layerParts.retry}
              </button>
            ) : null}
          </div>
        ) : null}
        <Legend
          shading={shading}
          view={s.view}
          mode={s.mode}
          measure={measure}
          scale={s.scale}
          overlay={s.overlay}
          score={s.score}
          law={lawMeasure}
          workspace={workspace}
        />
        <div ref={tipRef} className="kmap-tip" hidden aria-hidden="true">
          <strong />
          <span />
        </div>
        {selected ? (
          <MapPanel title={panelTitle(selected)} label={COPY.panelLabel} closeLabel={COPY.close} onClose={() => setSelected(null)}>
            {selected.kind === "state" && statesByAbbr.get(selected.abbr) ? (
              <StatePanel
                l={statesByAbbr.get(selected.abbr)!}
                span={spanDays}
                mode={s.mode}
                chamber={s.chamber}
                scale={s.scale}
                measure={s.measure}
                titled={false}
                typeQuery={typeQuery}
                // In full screen the panel section is behind the pinned map, so no link is drawn:
                // the reader would see nothing happen (finding 4).
                onAskAi={askAi && ranged && !full ? () => askTrend(selected.abbr) : undefined}
              />
            ) : selected.kind === "district" && districtsById.get(selected.id) ? (
              <DistrictPanel
                d={districtsById.get(selected.id)!}
                map={mapsByKey.get(districtsById.get(selected.id)!.map)}
                linkMap={!fixed}
                typeQuery={typeQuery}
                askAi={askAi && !full}
              />
            ) : null}
          </MapPanel>
        ) : null}
      </MapFrame>
      {/* The list of blank maps waits for the whole layer, so it does not grow under the map, pushing
          the page down, as the parts arrive (K-643). */}
      {s.view === "districts" ? (
        <BlankReasons maps={layerDone ? (data?.maps ?? []) : []} measure={measure} />
      ) : (
        <StateBlankReasons states={shown} mode={s.mode} scale={s.scale} measure={s.measure} />
      )}
      <form className="kmap-find" onSubmit={onFind}>
        <label className="sr-only" htmlFor="kmap-address">
          {COPY.findLabel}
        </label>
        <AddressCombobox id="kmap-address" className="input" placeholder={COPY.findPlaceholder} state={contextState} onPick={(c) => pickSuggestion(c)} />
        <button type="submit" className="btn" disabled={finding}>
          {COPY.find}
        </button>
        <button type="button" className="btn ghost" aria-pressed={pinMode} onClick={togglePin}>
          {COPY.dropPin}
        </button>
        <p className="kmap-message" role="status" aria-live="polite">
          {finding ? COPY.finding : message}
        </p>
        {choices && !finding ? (
          <fieldset className="geo-choices">
            <legend>{choices.list[0]?.line ? COPY.locate.didYouMean : COPY.locate.choicesHeading}</legend>
            <ul>
              {choices.list.map((c) => (
                <li key={`${c.label}|${c.lat}|${c.lon}`}>
                  <button type="button" className="btn" onClick={() => pick(c)}>
                    {c.label}
                    {isStateCode(choices.asked) && c.stateAbbr && c.stateAbbr !== choices.asked ? (
                      <span className="geo-tag">{COPY.locate.otherStateTag.replace("{state}", STATE_NAMES[choices.asked]!)}</span>
                    ) : null}
                  </button>
                </li>
              ))}
            </ul>
            {choices.more ? <p className="note">{COPY.locate.choicesMore}</p> : null}
            {choices.list[0]?.line ? <p className="note">{SUGGEST_COPY.attribution}</p> : null}
            <button type="button" className="btn link" onClick={() => setChoices(null)}>
              {COPY.locate.choicesCancel}
            </button>
          </fieldset>
        ) : null}
      </form>
    </div>
  );
}

function Legend({
  shading,
  view,
  mode,
  measure,
  scale,
  overlay,
  score,
  law,
  workspace,
}: {
  shading: { kind: "states" | "districts"; bins: Bin[]; range: ScoreRange | null; extent: { min: number; max: number } | null };
  view: MapView;
  mode: Mode;
  measure: DistrictMeasure | null;
  scale: Scale | null;
  overlay: Overlay;
  score: Score;
  /** The law layer or workspace measure the map shades (K-594). */
  law?: LayerMeasure | null;
  workspace?: boolean;
}) {
  const party = showsParty(view, mode, measure);
  const fmt = legendFormat(view, mode, measure, scale, shading.bins.find((b) => b.extra)?.extra ?? 0, shading.bins);
  const senate = view === "states" && MODES[mode].draw === "senate";
  // The title names what the map shades: the measure and its layer, or the mode or district figure.
  const title = law
    ? MEASURES[law].label
    : view === "states"
      ? MODES[mode].label
      : overlay === "score"
        ? SCORES[score].label
        : OVERLAYS[overlay].label;
  const rate = law
    ? MODES[mode].label
    : view === "states" && rateKind(mode, scale)
      ? modeScales(mode)?.rate.label
      : undefined;
  // A workspace count of 0 has no bills behind it (decision 0145); a law layer's blank state has
  // no record stored. Plain words, listed for the copy writer (decision 0622).
  const blank = law ? (workspace ? "0 bills" : NO_DATA) : unshadedLabel(view, mode, measure, scale);
  const keys: LegendKey[] = senate
    ? [
        { key: "dem", swatch: "party-dem", label: COPY.legend.dem },
        { key: "rep", swatch: "party-rep", label: COPY.legend.rep },
        { key: "ind", swatch: "party-ind", label: COPY.legend.ind },
        { key: "split", swatch: "kmap-split", label: COPY.legend.senateSplit },
        { key: "none", swatch: "tile-empty", label: COPY.legend.senateNone, noData: true },
      ]
    : party
      ? [
          { key: "dem", swatch: "party-dem", label: COPY.legend.dem },
          { key: "rep", swatch: "party-rep", label: COPY.legend.rep },
          ...(view === "districts" ? [{ key: "ind", swatch: "party-ind", label: COPY.legend.ind }] : []),
          { key: "split", swatch: "kmap-split", label: view === "states" ? COPY.legend.splitStates : COPY.legend.splitDistricts },
          { key: "vacant", swatch: "map-vacant", label: view === "states" ? COPY.legend.noMajority : COPY.legend.vacant },
          { key: "none", swatch: "tile-empty", label: NO_DATA, noData: true },
        ]
      : law
        ? workspace
          ? [
              { key: "zero", swatch: "tile-empty", label: blank },
              { key: "none", swatch: "tile-empty", label: NO_DATA, noData: true },
            ]
          : [{ key: "none", swatch: "tile-empty", label: blank, noData: true }]
        : [{ key: "none", swatch: "tile-empty", label: blank, noData: true }];
  if (view === "states" && !law) keys.push({ key: "stale", swatch: "tile-stale", label: COPY.legend.stale });
  return (
    <MapLegend
      title={title}
      sub={rate}
      scale={party || senate ? undefined : { steps: binLabels(shading.bins, fmt), format: fmt }}
      keys={keys}
      note={
        // The real spread of the scores shaded, whichever range draws them (K-163).
        !party && shading.range && shading.extent ? (
          <span data-extent="">{COPY.legend.extent.replace("{min}", fmt(shading.extent.min)).replace("{max}", fmt(shading.extent.max))}</span>
        ) : null
      }
    />
  );
}

function AsOf({ adapter, asOf, timeZone }: { adapter: string | null; asOf: string | Date | null; timeZone?: string }) {
  return asOf ? (
    <>
      {sourceName(adapter)}, {COPY.asOf} <time dateTime={String(asOf)}>{formatAsOf(asOf, timeZone)}</time>
    </>
  ) : (
    <span className="muted">{COPY.noSource}</span>
  );
}

/** The modes that draw seats from the chamber makeup (the roster), not from the bill counts. */
function rosterMode(mode: Mode): boolean {
  return MODES[mode].draw === "party" || MODES[mode].draw === "representation";
}

/**
 * The behind sources that a mode's shading reads: the roster's in the seat modes, as in the
 * dashboards Legislators table, and the bill counts' otherwise (decision 0114). A per-seat figure
 * reads both, since it divides a bill count by the roster's seats (K-163 review).
 */
export function behindFor(l: Legislature, mode: Mode, scale: Scale | null = null): BehindSource[] {
  // A law or workspace layer draws its own sources, not the bill feed's (K-594).
  if (MODES[mode].draw === "law") return [];
  if (rosterMode(mode)) return l.makeup?.notCurrent ?? [];
  if (rateKind(mode, scale) === "per_seat") return [...l.notCurrent, ...(l.makeup?.notCurrent ?? [])];
  return l.notCurrent;
}

/** Whether a mode reads the chamber roster: the seat modes, and a figure per seat. */
function readsRoster(mode: Mode, scale: Scale | null): boolean {
  return rosterMode(mode) || rateKind(mode, scale) === "per_seat";
}

function newest(sources: readonly { adapter: string | null; asOf: string | Date | null }[]) {
  return [...sources].filter((x) => x.asOf).sort((a, b) => String(b.asOf).localeCompare(String(a.asOf)))[0];
}

export function StatePanel({
  l,
  mode,
  chamber,
  scale = null,
  measure = null,
  titled = true,
  typeQuery = "",
  span = null,
  onAskAi,
}: {
  l: Legislature;
  /** The time slider's first and last day when it is in use: the bill counts are the span's. */
  span?: { from: string; to: string } | null;
  mode: Mode;
  chamber: RepChamber;
  scale?: Scale | null;
  /** The law or workspace measure on show (K-594). */
  measure?: string | null;
  /** "?type=..." for a bill-type group other than "All" (K-453), carried to the dashboard. */
  typeQuery?: string;
  /** Whether it writes the state's name; the map's panel head writes it beside Close instead. */
  titled?: boolean;
  /** The page's Ask AI panel, switched to this state's slider weeks (K-728). */
  onAskAi?: () => void;
}) {
  const law = isLayerMode(mode) ? mode : null;
  const src = newest(l.sources);
  const roster = readsRoster(mode, scale) && l.makeup ? newest(l.makeup.sources) : undefined;
  const rosterBehind = readsRoster(mode, scale) ? (l.makeup?.notCurrent ?? []) : [];
  const c = control(l.chambers);
  const rep = repFigure(l, chamber);
  return (
    <div data-panel-state={l.abbr}>
      {titled ? <h3>{l.name}</h3> : null}
      {l.sessionName ? (
        <p className="muted kmap-session">
          {span ? `Current session: ${l.sessionName}` : l.sessionName}
        </p>
      ) : null}
      {rosterBehind.length > 0 ? (
        <p className="not-current" data-not-current="roster">
          <NotCurrent behind={rosterBehind} timeZone={l.timeZone} />
        </p>
      ) : null}
      {MODES[mode].draw === "senate" ? <SenatePanel senators={l.senators} /> : null}
      {MODES[mode].draw === "party" || MODES[mode].draw === "representation" ? (
        <>
          <p>{c ? c.words.charAt(0).toUpperCase() + c.words.slice(1) : COPY.noMembers}</p>
          {l.chambers.map((ch) => (
            <div key={ch.id} className="kmap-seats">
              {ch.name}
              {ch.seats.length === 0 ? (
                <>
                  : <span className="muted">{COPY.noMembers}</span>
                </>
              ) : (
                <SeatBar seats={ch.seats} label={`${ch.name}: ${COPY.seatsByParty}`} />
              )}
            </div>
          ))}
          {MODES[mode].draw === "representation" ? (
            <p>
              {COPY.residentsPerSeat}: {rep ? <Fig f={rep} /> : <span className="muted">{COPY.noPopulationShort}</span>}
            </p>
          ) : null}
        </>
      ) : null}
      {!law && l.notCurrent.length > 0 ? (
        <p className="not-current" data-not-current="bills">
          <NotCurrent behind={l.notCurrent} timeZone={l.timeZone} />
        </p>
      ) : null}
      {span ? (
        <p className="muted" data-span="">
          {RANGE_COPY.from} {formatDate(span.from)} {RANGE_COPY.to.toLowerCase()} {formatDate(span.to)}
        </p>
      ) : null}
      {onAskAi ? (
        <p data-ask-ai-weeks="">
          <button type="button" className="btn link kmap-ask-ai" onClick={onAskAi}>
            {COPY.askAiWeeks}
          </button>
        </p>
      ) : null}
      {law ? (
        <LawFigures l={l} mode={law} asked={measure} />
      ) : (
        <>
          <dl className="kmap-figures">
            {SUMMARY_ROWS.map(({ measure, label: session }) => {
              const f = l.figures[measure];
              const label = (span && COPY.span.labels[measure as keyof typeof COPY.span.labels]) || session;
              return (
                <div key={measure} data-current={scaleMeasure(mode, scale) === measure ? "" : undefined}>
                  <dt>{label}</dt>
                  <dd>
                    {!f ? (
                      <span className="muted">{COPY.none}</span>
                    ) : measure === "top_topic" ? (
                      <>
                        {f.label} <Fig f={f} />
                      </>
                    ) : (
                      <Fig f={f} />
                    )}
                  </dd>
                </div>
              );
            })}
          </dl>
          <RateLine l={l} mode={mode} scale={scale} />
          <p>
            <Link href={`/dashboards/${l.abbr}${typeQuery}`}>{COPY.openDashboard}</Link>
          </p>
        </>
      )}
      {law ? (
        <LawSourceLine l={l} mode={law} asked={measure} />
      ) : (
        <>
          {roster ? (
            <p className="source" data-source="roster">
              <AsOf adapter={roster.adapter ?? null} asOf={roster.asOf ?? null} timeZone={l.timeZone} />
            </p>
          ) : null}
          <p className="source">
            <AsOf adapter={src?.adapter ?? null} asOf={src?.asOf ?? null} timeZone={l.timeZone} />
          </p>
        </>
      )}
    </div>
  );
}

/** The law layer's or workspace's own figures for a state, each linked to its records (K-594). */
function LawFigures({ l, mode, asked }: { l: Legislature; mode: LayerMode; asked: string | null }) {
  const current = layerMeasure(mode, asked);
  const measures = LAYER_MODES[mode].measures;
  const heading = mode === "workspace" ? LAW_COPY.wsHeading : LAW_COPY.layers[mode as keyof typeof LAW_COPY.layers];
  return (
    <div data-law-panel={mode}>
      <h4>{heading}</h4>
      <dl className="kmap-figures">
        {measures.map((m) => {
          const f = layerFigure(l, m);
          const href = f?.href ?? null;
          return (
            <div key={m} data-current={m === current ? "" : undefined}>
              <dt>{MEASURES[m].label}</dt>
              <dd>
                {!f ? (
                  <span className="muted">{LAW_COPY.noData}</span>
                ) : href ? (
                  <Link className="fig" href={href} prefetch={false}>
                    {formatCount(f.value)}
                  </Link>
                ) : (
                  formatCount(f.value)
                )}
              </dd>
            </div>
          );
        })}
      </dl>
    </div>
  );
}

/** The source and as-of behind a law layer's figures (K-594); a workspace has its panel's source. */
function LawSourceLine({ l, mode, asked }: { l: Legislature; mode: LayerMode; asked: string | null }) {
  const measure = layerMeasure(mode, asked);
  const src = layerSource(l, measure);
  if (!src) {
    return l.law?.countedAt ? (
      <p className="source">
        {COPY.counted} <time dateTime={l.law.countedAt}>{formatAsOf(l.law.countedAt, l.timeZone)}</time>.
      </p>
    ) : null;
  }
  return (
    <p className="source" data-source="law">
      <AsOf adapter={src.adapter} asOf={src.asOf} timeZone={l.timeZone} />
      {l.law?.countedAt ? (
        <>
          {" "}
          {COPY.counted} <time dateTime={l.law.countedAt}>{formatAsOf(l.law.countedAt, l.timeZone)}</time>.
        </>
      ) : null}
    </p>
  );
}

/** The state's figure in the mode's rate, linked to the bills behind the count it divides. */
function RateLine({ l, mode, scale }: { l: Legislature; mode: Mode; scale: Scale | null }) {
  const kind = rateKind(mode, scale);
  const sc = modeScales(mode);
  const m = scaleMeasure(mode, scale);
  const f = m ? l.figures[m] : undefined;
  if (!kind || !sc || !f) return null;
  const v = shadedValue(l, mode, scale);
  return (
    <p data-rate="">
      {sc.rate.label}:{" "}
      {v === null ? <span className="muted">{NO_DATA}</span> : <Fig f={f}>{valueFormat("states", mode, null, scale)(v)}</Fig>}
    </p>
  );
}

function SenatePanel({ senators }: { senators: Senator[] }) {
  const src = senators
    .map((x) => x.source)
    .filter((x) => x.asOf)
    .sort((a, b) => String(b.asOf).localeCompare(String(a.asOf)))[0];
  return (
    <div data-panel-senate="">
      <h4>{COPY.senatePanelHeading}</h4>
      {senators.length === 0 ? (
        <p className="muted">{COPY.legend.senateNone}</p>
      ) : (
        <ul className="kmap-senators">
          {senators.map((x) => (
            <li key={x.id}>
              <PersonName id={x.id} name={x.name} party={x.party} />{" "}
              <span className="muted">{x.seat.split(",").slice(1).join(",").trim()}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="source">
        <AsOf adapter={src?.adapter ?? null} asOf={src?.asOf ?? null} />
      </p>
    </div>
  );
}

/** The sessions a map's figures describe, for its source line (decision 0266). */
function SessionWords({ map }: { map: MapDatum | undefined }) {
  if (!map) return null;
  const { votes, bills } = map.sessions;
  if (!votes && !bills) return null;
  return (
    <span data-sessions="">
      {votes ? `${COPY.blank.votesSession} ${votes}. ` : null}
      {bills ? `${COPY.blank.billsSession} ${bills}. ` : null}
    </span>
  );
}

/** For each state the mode leaves blank for a stated reason, the state and why (K-182, K-594). */
function StateBlankReasons({
  states,
  mode,
  scale,
  measure,
}: {
  states: Legislature[];
  mode: Mode;
  scale: Scale | null;
  measure?: string | null;
}) {
  // The workspace's table below already lists the states it tracks; a list of every state it does
  // not would be noise (K-594). The hover note still says "No data" for one of those.
  if (mode === "workspace") return null;
  const law = isLayerMode(mode) ? layerMeasure(mode, measure) : null;
  const blank = law
    ? layerBlanks(states, law).map((l) => ({ l, why: blankWords(law) }))
    : stateBlanks(states, mode, scale);
  if (blank.length === 0) return null;
  const m = scaleMeasure(mode, scale);
  return (
    <div className="kmap-blank note" data-state-reasons="">
      <strong>{COPY.stateBlank.heading}</strong>
      <ul>
        {blank.map(({ l, why }) => (
          <li key={l.abbr} data-state={l.abbr} data-reason={m ? l.reasons[m] : undefined}>
            {l.name}: {why}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** For each map with no figure for the shaded score, the chamber and why (K-173). */
function BlankReasons({ maps, measure }: { maps: MapDatum[]; measure: DistrictMeasure | null }) {
  const blank = maps.flatMap((m) => {
    const why = blankReason(m, measure);
    return why ? [{ m, why }] : [];
  });
  if (blank.length === 0) return null;
  return (
    <div className="kmap-blank note" data-blank-reasons="">
      <strong>{COPY.blank.heading}</strong>
      <ul>
        {blank.map(({ m, why }) => (
          <li key={m.key} data-map={m.key} data-reason={measure ? m.reasons[measure] : undefined}>
            {m.name}: {why}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function DistrictPanel({
  d,
  map,
  linkMap,
  typeQuery = "",
  askAi = false,
}: {
  d: DistrictDatum;
  map: MapDatum | undefined;
  linkMap: boolean;
  typeQuery?: string;
  /** Whether the page below mounts an Ask AI panel this district can open (K-728). */
  askAi?: boolean;
}) {
  const src = map?.sources.filter((x) => x.asOf).sort((a, b) => String(b.asOf).localeCompare(String(a.asOf)))[0];
  return (
    <div data-panel-district={d.id}>
      <p>
        {d.members.length === 0
          ? COPY.vacant
          : d.members.map(([id, name, party], i) => (
              <span key={id}>
                {i > 0 ? ", " : ""}
                <PersonName id={id} name={name} party={party} />
              </span>
            ))}
      </p>
      <dl className="kmap-figures">
        {DISTRICT_ROWS.map(({ measure, label }) => {
          const f = d.figures[measure];
          return (
            <div key={measure}>
              <dt>{label}</dt>
              <dd>
                {f ? (
                  <Fig f={districtFigure(f, measure)} />
                ) : (
                  <span className="muted" data-reason={map?.reasons[measure] ?? districtReason(d, measure) ?? undefined}>
                    {blankReason(map, measure) ?? districtBlank(d, measure) ?? COPY.none}
                  </span>
                )}
              </dd>
            </div>
          );
        })}
      </dl>
      {linkMap && map ? (
        <p>
          <Link href={`/dashboards/districts/${map.key}${typeQuery}`}>{COPY.openDistrictMap}</Link>
        </p>
      ) : null}
      {askAi && map ? (
        <p data-ask-ai-district="">
          <button
            type="button"
            className="btn link kmap-ask-ai"
            onClick={() => askAiAbout(districtMapMount(map.key, map.computedAt, d.id))}
          >
            {COPY.askAiDistrict}
          </button>
        </p>
      ) : null}
      <p className="source">
        <SessionWords map={map} />
        {map?.computedAt ? (
          <>
            {COPY.counted} <time dateTime={map.computedAt}>{formatAsOf(map.computedAt)}</time>.{" "}
          </>
        ) : null}
        {src ? <AsOf adapter={src.adapter} asOf={src.asOf} /> : null}
      </p>
    </div>
  );
}
