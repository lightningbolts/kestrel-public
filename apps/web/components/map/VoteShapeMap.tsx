"use client";
// The vote page's District map drawn on the districts' real shapes (K-226, decision 0305), with
// MapLibre GL and the dashboards' tiles (decision 0082). Each district, or on the U.S. Senate each
// state, is shaded by how its member or members voted, in the seat chart's color groups
// (lib/seats groupOf): party colors only for party, Aye and Nay in the vote colors, and a
// multi-member district or a split Senate delegation hatched in its two largest groups. Hovering
// names the members, their party, and their vote; clicking a single-member district opens the
// member in the side panel, and clicking any other lists its members there.
//
// The tile grid (components/DistrictMap.tsx) stays under the map as the keyboard path, every seat
// a focusable, labeled element, and it is the whole view when WebGL, the tiles, or this map's data
// are not available.
import "maplibre-gl/dist/maplibre-gl.css";
import "./map.css";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { Map as MapLibreMap, MapMouseEvent } from "maplibre-gl";
import type { VoteMapData, VoteMapSeat } from "@/lib/data/voteMap";
import { COLOR_TOKENS, type MapColors, type TileManifest } from "@/lib/map/style";
import { voteStyle } from "@/lib/map/voteStyle";
import {
  emptyNote,
  memberHref,
  patterns,
  seatLine,
  shadeUnits,
  thinSwatch,
  unplaced,
  voteLegend,
  type UnitShade,
} from "@/lib/map/voteShading";
import { legendText, MAP_MODES, VOTE_MODES, type ColorMode } from "@/lib/seats";
import { MapFrame, MapLegend, MapPanel, NO_DATA, keepClear, type LegendKey } from "./MapParts";
import { useOptionalSidePanel } from "@/components/SidePanel";
import { useSoftNav } from "@/lib/softNav";

type Status = "loading" | "ready" | "nowebgl" | "notiles" | "failed";

const US_BOUNDS: [[number, number], [number, number]] = [
  [-125, 24.3],
  [-66.8, 49.5],
];
const HATCH_RATIO = 2;
const TIP_LINES = 6;

const FALLBACK: Record<Exclude<Status, "loading" | "ready">, string> = {
  nowebgl: "This browser cannot display the district shapes. The tile map below shows every seat.",
  notiles: "The district shapes are not available right now. The tile map below shows every seat.",
  failed: "The district shapes did not load. Reload to try again. The tile map below shows every seat.",
};

function readColors(): MapColors {
  const css = getComputedStyle(document.documentElement);
  const out = {} as MapColors;
  for (const [k, token] of Object.entries(COLOR_TOKENS) as [keyof MapColors, string][]) {
    out[k] = css.getPropertyValue(token).trim() || "#888888";
  }
  return out;
}

/**
 * A CSS color (a token, or a color-mix of tokens) as rgb() that MapLibre can read: the browser
 * computes it on a probe element, and a one-pixel canvas turns any color syntax into numbers.
 */
function colorResolver(): { resolve: (css: string) => string; done: () => void } {
  const probe = document.createElement("span");
  probe.style.display = "none";
  document.body.appendChild(probe);
  const canvas = document.createElement("canvas");
  canvas.width = 1;
  canvas.height = 1;
  const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
  const memo = new Map<string, string>();
  const resolve = (css: string) => {
    const known = memo.get(css);
    if (known) return known;
    probe.style.backgroundColor = "";
    probe.style.backgroundColor = css;
    const computed = getComputedStyle(probe).backgroundColor || "#888888";
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = "#888888";
    ctx.fillStyle = computed;
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
    const out = `rgb(${r}, ${g}, ${b})`;
    memo.set(css, out);
    return out;
  };
  return { resolve, done: () => probe.remove() };
}

/** Even diagonal stripes of two colors, wide enough to read as two colors rather than a blend. */
function hatchImage(a: string, b: string): { width: number; height: number; data: Uint8ClampedArray } {
  const size = 12 * HATCH_RATIO;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
  ctx.fillStyle = b;
  ctx.fillRect(0, 0, size, size);
  ctx.strokeStyle = a;
  ctx.lineWidth = size / 2 / Math.SQRT2;
  for (const o of [-size, 0, size]) {
    ctx.beginPath();
    ctx.moveTo(o, size);
    ctx.lineTo(o + size, 0);
    ctx.stroke();
  }
  return { width: size, height: size, data: ctx.getImageData(0, 0, size, size).data };
}

/** Thin diagonal lines of the edge color on the fill: a hollow (not-voting) seat's shape. */
function thinImage(line: string, fill: string): { width: number; height: number; data: Uint8ClampedArray } {
  const size = 8 * HATCH_RATIO;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
  ctx.fillStyle = fill;
  ctx.fillRect(0, 0, size, size);
  ctx.strokeStyle = line;
  ctx.lineWidth = 1.5 * HATCH_RATIO;
  for (const o of [-size, 0, size]) {
    ctx.beginPath();
    ctx.moveTo(o, size);
    ctx.lineTo(o + size, 0);
    ctx.stroke();
  }
  return { width: size, height: size, data: ctx.getImageData(0, 0, size, size).data };
}

/** Follows the site theme: the data-theme attribute, or the system setting when it has none. */
function useThemeTick(): number {
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const bump = () => setTick((t) => t + 1);
    const observer = new MutationObserver(bump);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    media.addEventListener("change", bump);
    return () => {
      observer.disconnect();
      media.removeEventListener("change", bump);
    };
  }, []);
  return tick;
}

export function VoteShapeMap({
  voteId,
  tilesUrl,
  mode,
  label,
  children,
}: {
  voteId: string;
  /** The tiles' base URL (TILES_URL), or null when none is set up. */
  tilesUrl: string | null;
  mode: ColorMode;
  label: string;
  /** The tile grid and its figures, drawn by the server: the keyboard path and the fallback. */
  children: ReactNode;
}) {
  const [status, setStatus] = useState<Status>(tilesUrl ? "loading" : "notiles");
  const [data, setData] = useState<VoteMapData | null>(null);
  const [manifest, setManifest] = useState<TileManifest | null>(null);
  const [picked, setPicked] = useState<UnitShade | null>(null);
  const [tilesOpen, setTilesOpen] = useState(true);
  const container = useRef<HTMLDivElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const hoverRef = useRef<string | null>(null);
  const pickedRef = useRef<string | null>(null);
  const themeTick = useThemeTick();
  const panel = useOptionalSidePanel();
  const nav = useSoftNav();

  const senate = data?.source === "states";
  const units = useMemo(() => (data ? shadeUnits(data.seats, mode, senate) : []), [data, mode, senate]);
  const byId = useMemo(() => new Map(units.map((u) => [u.id, u])), [units]);
  const rows = useMemo(() => (data ? voteLegend(data.seats, mode) : []), [data, mode]);
  const hatched = useMemo(() => patterns(units), [units]);
  const missing = useMemo(() => (data ? unplaced(data.seats) : []), [data]);

  // Load the manifest, the seats, MapLibre and PMTiles, then make the map. Runs once per vote.
  useEffect(() => {
    if (!tilesUrl) return;
    let cancelled = false;
    let map: MapLibreMap | null = null;
    (async () => {
      try {
        const [m, d] = await Promise.all([
          fetch(`${tilesUrl.replace(/\/+$/, "")}/current.json`).then((r) =>
            r.ok ? (r.json() as Promise<TileManifest>) : Promise.reject(new Error(`manifest ${r.status}`)),
          ),
          fetch(`/votes/${voteId}/map`).then((r) =>
            r.ok ? (r.json() as Promise<VoteMapData>) : Promise.reject(new Error(`vote map ${r.status}`)),
          ),
        ]);
        if (!m.shapes) throw new Error("no shapes in the manifest");
        const [maplibre, pmtiles] = await Promise.all([import("maplibre-gl"), import("pmtiles")]);
        if (cancelled || !container.current) return;
        const g = globalThis as { __kestrelPmtiles?: boolean };
        if (!g.__kestrelPmtiles) {
          maplibre.setWorkerUrl(new URL("maplibre-gl/dist/maplibre-gl-worker.mjs", import.meta.url).href);
          maplibre.addProtocol("pmtiles", new pmtiles.Protocol().tile);
          g.__kestrelPmtiles = true;
        }
        const bbox = d.bbox;
        map = new maplibre.Map({
          container: container.current,
          style: voteStyle(tilesUrl, m, readColors(), d.source, []) as never,
          bounds: bbox && bbox.length === 4 ? [[bbox[0]!, bbox[1]!], [bbox[2]!, bbox[3]!]] : US_BOUNDS,
          fitBoundsOptions: { padding: 16 },
          attributionControl: { compact: false },
          dragRotate: false,
          pitchWithRotate: false,
          touchPitch: false,
          renderWorldCopies: false,
          cooperativeGestures: true,
          minZoom: 2,
          maxZoom: 12,
        });
        map.touchZoomRotate.disableRotation();
        map.addControl(new maplibre.NavigationControl({ showCompass: false }), "top-left");
        map.on("load", () => {
          if (cancelled) return;
          mapRef.current = map;
          setManifest(m);
          setData(d);
          setStatus("ready");
          setTilesOpen(false);
        });
        map.on("error", (e) => console.warn("vote map", e.error?.message ?? e));
      } catch (error) {
        if ((error as Error | null)?.name === "GPUInitializationError") {
          if (!cancelled) setStatus("nowebgl");
          return;
        }
        console.warn("vote map failed to load", error);
        if (!cancelled) setStatus("failed");
      }
    })();
    return () => {
      cancelled = true;
      mapRef.current = null;
      map?.remove();
    };
  }, [tilesUrl, voteId]);

  // Once the legend is drawn, fit the chamber again so the legend over the map's foot hides none of it.
  useEffect(() => {
    const map = mapRef.current;
    if (status !== "ready" || !map || !data) return;
    const legend = container.current?.parentElement?.querySelector<HTMLElement>(".kmap-legend");
    const bbox = data.bbox;
    const bounds: [[number, number], [number, number]] =
      bbox && bbox.length === 4 ? [[bbox[0]!, bbox[1]!], [bbox[2]!, bbox[3]!]] : US_BOUNDS;
    map.fitBounds(bounds, { padding: { top: 16, right: 16, left: 16, bottom: 16 + (legend?.offsetHeight ?? 0) }, animate: false });
  }, [status, data]);

  // Redraw: the style for the theme and the hatches, then each shape's fill as feature state.
  useEffect(() => {
    const map = mapRef.current;
    if (status !== "ready" || !map || !manifest || !tilesUrl || !data) return;
    const source = data.source;
    const { resolve, done } = colorResolver();
    const colors = readColors();
    for (const h of hatched) {
      const draw = h.kind === "thin" ? thinImage : hatchImage;
      const image = draw(resolve(h.fills[0]), resolve(h.fills[1]));
      if (map.hasImage(h.image)) map.updateImage(h.image, image);
      else map.addImage(h.image, image, { pixelRatio: HATCH_RATIO });
    }
    // Every color is read now, while the probe is in the page.
    const states = units.map((u) => ({
      id: u.id,
      c: u.fills.length === 1 ? resolve(u.fills[0]!) : null,
      o: u.stroke ? resolve(u.stroke) : null,
    }));
    done();
    map.setStyle(voteStyle(tilesUrl, manifest, colors, source, hatched) as never, { diff: true });
    const apply = () => {
      if (!map.getSource(source)) return;
      map.removeFeatureState({ source, sourceLayer: source });
      for (const { id, c, o } of states) {
        map.setFeatureState({ source, sourceLayer: source, id }, { c, o, sel: pickedRef.current === id });
      }
    };
    if (map.isStyleLoaded()) apply();
    else map.once("idle", apply);
  }, [status, manifest, tilesUrl, data, units, hatched, themeTick]);

  // The picked shape: a heavy outline.
  useEffect(() => {
    const map = mapRef.current;
    if (status !== "ready" || !map || !data) return;
    const source = data.source;
    const prev = pickedRef.current;
    if (prev && map.getSource(source)) map.setFeatureState({ source, sourceLayer: source, id: prev }, { sel: false });
    pickedRef.current = picked?.id ?? null;
    if (picked && map.getSource(source)) map.setFeatureState({ source, sourceLayer: source, id: picked.id }, { sel: true });
  }, [picked, status, data]);

  // Hover and click.
  useEffect(() => {
    const map = mapRef.current;
    if (status !== "ready" || !map || !data) return;
    const source = data.source;
    const unitAt = (point: MapMouseEvent["point"]): UnitShade | null => {
      const layers = map.getLayer("water-top") ? ["shade", "water-top"] : ["shade"];
      const top = map.queryRenderedFeatures(point, { layers })[0];
      if (!top || top.layer.id !== "shade" || top.id === undefined) return null;
      return byId.get(String(top.id)) ?? null;
    };
    const setHover = (id: string | null) => {
      const prev = hoverRef.current;
      if (prev === id) return;
      if (prev && map.getSource(source)) map.setFeatureState({ source, sourceLayer: source, id: prev }, { hov: false });
      hoverRef.current = id;
      if (id) map.setFeatureState({ source, sourceLayer: source, id }, { hov: true });
    };
    const hideTip = () => {
      setHover(null);
      if (tipRef.current) tipRef.current.hidden = true;
    };
    const onMove = (e: MapMouseEvent) => {
      const u = unitAt(e.point);
      map.getCanvas().style.cursor = u ? "pointer" : "";
      const tip = tipRef.current;
      if (!u || !tip) return hideTip();
      setHover(u.id);
      tip.replaceChildren();
      const name = document.createElement("strong");
      name.textContent = u.name;
      tip.appendChild(name);
      for (const s of u.seats.slice(0, TIP_LINES)) {
        const line = document.createElement("span");
        line.textContent = seatLine(s);
        tip.appendChild(line);
      }
      if (u.seats.length > TIP_LINES) {
        const more = document.createElement("span");
        more.textContent = `and ${u.seats.length - TIP_LINES} more; click to list them`;
        tip.appendChild(more);
      }
      tip.hidden = false;
      const frame = map.getContainer();
      const gap = 14;
      const right = e.point.x + gap + tip.offsetWidth > frame.clientWidth;
      const below = e.point.y + gap + tip.offsetHeight > frame.clientHeight;
      const x = right ? e.point.x - gap - tip.offsetWidth : e.point.x + gap;
      const y = below ? e.point.y - gap - tip.offsetHeight : e.point.y + gap;
      tip.style.transform = `translate(${Math.max(4, x)}px, ${Math.max(4, y)}px)`;
    };
    const onClick = (e: MapMouseEvent) => {
      const u = unitAt(e.point);
      if (!u) return setPicked(null);
      const only = u.seats.length === 1 ? memberHref(u.seats[0]!) : null;
      if (only) {
        setPicked(null);
        if (!panel?.open(only, map.getCanvas())) nav(only);
        return;
      }
      setPicked(u);
      // The list opens over the map; a shape clicked where it or the legend sits moves into the clear part.
      const shift = container.current?.parentElement ? keepClear(container.current.parentElement, e.point) : null;
      if (shift) map.panBy(shift, { duration: 300 });
    };
    const canvas = map.getCanvasContainer();
    map.on("mousemove", onMove);
    map.on("click", onClick);
    canvas.addEventListener("mouseleave", hideTip);
    return () => {
      map.off("mousemove", onMove);
      map.off("click", onClick);
      canvas.removeEventListener("mouseleave", hideTip);
      hideTip();
    };
  }, [status, data, byId, panel, nav]);

  // A new color mode keeps the picked shape, with its seats in the new groups.
  useEffect(() => {
    setPicked((p) => (p ? (byId.get(p.id) ?? null) : null));
  }, [byId]);

  const legendKeys: LegendKey[] = rows.map((r) => {
    const t = legendText(r);
    return {
      key: r.key,
      label: (
        <>
          {t.label} <span className="num">{t.count}</span>
        </>
      ),
      style: { background: r.stroke ? thinSwatch(r.stroke, r.fill) : r.fill, borderColor: r.stroke ?? undefined, borderWidth: r.stroke ? 2 : undefined },
    };
  });
  if (hatched.some((h) => h.kind === "hatch")) {
    legendKeys.push({
      key: "hatch",
      swatch: "vote-hatch",
      label: senate ? "Senators voted apart (two groups shown)" : "Seats voted apart (two largest groups shown)",
    });
  }
  // Shapes the vote leaves unshaded: districts with no cast, or a plan older than today's shapes.
  if (data && ((data.empty ?? []).length > 0 || !data.current)) legendKeys.push({ key: "none", swatch: "tile-empty", label: NO_DATA, noData: true });

  const tiles = (
    <details
      className="vote-tiles"
      open={tilesOpen}
      onToggle={(e) => setTilesOpen((e.currentTarget as HTMLDetailsElement).open)}
    >
      <summary>Tile map, one tile per district, every seat reachable by keyboard</summary>
      {children}
    </details>
  );

  if (status === "nowebgl" || status === "notiles" || status === "failed") {
    return (
      <div className="kmap">
        <MapFrame fallback={{ status, words: FALLBACK[status] }} />
        {children}
      </div>
    );
  }

  return (
    <div className="kmap vote-map" data-vote-map={status}>
      <MapFrame busy={status === "loading"} panelOpen={picked !== null}>
        <div ref={container} className="kmap-canvas" role="region" aria-label={`${label}, district shapes`} />
        {status === "loading" ? <p className="kmap-loading">Loading the district shapes…</p> : null}
        <div ref={tipRef} className="kmap-tip" hidden aria-hidden="true" />
        {picked ? (
          <MapPanel title={picked.name} label={picked.name} role="dialog" onClose={() => setPicked(null)}>
            <ul className="kmap-senators">
              {picked.seats.map((s, i) => (
                <li key={`${s.personId ?? s.name}-${i}`}>
                  <Member s={s} />
                </li>
              ))}
            </ul>
          </MapPanel>
        ) : null}
        {status === "ready" && rows.length > 0 ? <MapLegend title={modeTitle(mode)} keys={legendKeys} /> : null}
      </MapFrame>
      {status === "ready" && data ? (
        <p className="note">
          {senate ? "State shapes: each state shaded by its two senators." : "District shapes: Census TIGER/Line, shaded by each district's seats."}
          {missing.length > 0
            ? ` ${missing.length} ${missing.length === 1 ? "seat is" : "seats are"} not on the map (no district on record for the vote date): ${missing
                .map((s) => s.name)
                .join(", ")}.`
            : ""}
          {emptyNote(data.empty ?? [])}
          {!data.current ? " This vote was taken under an earlier district plan, so its districts are not shaded on today's shapes; the tile map below places them." : ""}
        </p>
      ) : null}
      {tiles}
    </div>
  );
}

function Member({ s }: { s: VoteMapSeat }) {
  const href = memberHref(s);
  const line = seatLine(s);
  return href ? <Link href={href}>{line}</Link> : <span>{line}</span>;
}

/** The legend's title: the color mode's own label. */
function modeTitle(mode: ColorMode): string {
  return (MAP_MODES.find((m) => m.value === mode) ?? VOTE_MODES.find((m) => m.value === mode))?.label ?? "";
}
