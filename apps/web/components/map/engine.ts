"use client";
// The one map engine behind the public dashboards map and the workspace maps (K-475, decision
// 0527): the same tiles, style, colors, controls, full screen, and hover note, so a workspace map is
// never a weaker copy. docs/decisions/0082-maplibre-map.md
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import type { Map as MapLibreMap } from "maplibre-gl";
import { buildStyle, COLOR_TOKENS, STREET_MAXZOOM, type MapColors, type StyleView, type TileManifest } from "@/lib/map/style";

export const US_BOUNDS: [[number, number], [number, number]] = [
  [-125, 24.3],
  [-66.8, 49.5],
];

export function readColors(): MapColors {
  const css = getComputedStyle(document.documentElement);
  const out = {} as MapColors;
  for (const [k, token] of Object.entries(COLOR_TOKENS) as [keyof MapColors, string][]) {
    out[k] = css.getPropertyValue(token).trim() || "#888888";
  }
  return out;
}

/** The hatch's pixel density: drawn at twice its size on the map, so the stripes stay crisp. */
const HATCH_RATIO = 2;

/** The two-party hatch, drawn in the current theme's party colors: even stripes of each, wide
 * enough to read as two colors rather than a blend. */
function hatch(c: MapColors): { width: number; height: number; data: Uint8ClampedArray } {
  const size = 12 * HATCH_RATIO;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  // Read back once with getImageData: a canvas kept in memory, not on the GPU, makes that read
  // cheap (it took up to 1.5 s in a browser without a GPU; UI test 2026-11-25, F-22).
  const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
  ctx.fillStyle = c.rep;
  ctx.fillRect(0, 0, size, size);
  ctx.strokeStyle = c.dem;
  ctx.lineWidth = size / 2 / Math.SQRT2;
  for (const o of [-size, 0, size]) {
    ctx.beginPath();
    ctx.moveTo(o, size);
    ctx.lineTo(o + size, 0);
    ctx.stroke();
  }
  return { width: size, height: size, data: ctx.getImageData(0, 0, size, size).data };
}

export function addHatch(map: MapLibreMap, c: MapColors) {
  const image = hatch(c);
  if (map.hasImage("split")) map.updateImage("split", image);
  else map.addImage("split", image, { pixelRatio: HATCH_RATIO });
}

/** Follows the site theme: the data-theme attribute, or the system setting when it has none. */
export function useThemeTick(): number {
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

export type MapStatus = "loading" | "ready" | "nowebgl" | "notiles" | "failed";

/**
 * Loads the tiles' manifest, MapLibre, and PMTiles, and makes the map in `container`: zoom buttons
 * top left, no rotation, cooperative gestures so the page scrolls past it, and the party hatch.
 * Resolves with the map once its style has loaded; throws GPUInitializationError without WebGL2.
 */
export async function createMap(opts: {
  tilesUrl: string;
  container: HTMLElement;
  view: StyleView;
  bounds?: [[number, number], [number, number]];
  maxZoom?: number;
  cancelled: () => boolean;
}): Promise<{ map: MapLibreMap; manifest: TileManifest } | null> {
  const res = await fetch(`${opts.tilesUrl.replace(/\/+$/, "")}/current.json`);
  if (!res.ok) throw new Error(`manifest ${res.status}`);
  const manifest = (await res.json()) as TileManifest;
  if (!manifest.shapes) throw new Error("no shapes in the manifest");
  const [maplibre, pmtiles] = await Promise.all([import("maplibre-gl"), import("pmtiles")]);
  if (opts.cancelled()) return null;
  const g = globalThis as { __kestrelPmtiles?: boolean };
  if (!g.__kestrelPmtiles) {
    maplibre.setWorkerUrl(new URL("maplibre-gl/dist/maplibre-gl-worker.mjs", import.meta.url).href);
    maplibre.addProtocol("pmtiles", new pmtiles.Protocol().tile);
    g.__kestrelPmtiles = true;
  }
  const map = new maplibre.Map({
    container: opts.container,
    style: buildStyle(opts.tilesUrl, manifest, readColors(), opts.view) as never,
    bounds: opts.bounds ?? US_BOUNDS,
    fitBoundsOptions: { padding: 16 },
    attributionControl: { compact: false },
    dragRotate: false,
    pitchWithRotate: false,
    touchPitch: false,
    renderWorldCopies: false,
    // The page scrolls past the map; zooming takes Ctrl or Cmd with the wheel, or two fingers.
    cooperativeGestures: true,
    // The district tiles start at zoom 2; below it a phone-width frame would show no districts.
    minZoom: 2,
    // Street level, where the buildings are (K-723).
    maxZoom: opts.maxZoom ?? STREET_MAXZOOM,
  });
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibre.NavigationControl({ showCompass: false }), "top-left");
  map.on("style.load", () => {
    if (!map.hasImage("split")) addHatch(map, readColors());
  });
  map.on("styleimagemissing", (e: { id: string }) => {
    if (e.id === "split" && !map.hasImage("split")) addHatch(map, readColors());
  });
  map.on("error", (e) => console.warn("map", e.error?.message ?? e));
  await new Promise<void>((resolve) => map.on("load", () => resolve()));
  // Gone while it loaded: nothing else holds the map, so it goes now.
  if (opts.cancelled()) {
    map.remove();
    return null;
  }
  return { map, manifest };
}

/**
 * Full screen: the whole map block (controls, map, search) is pinned over the page, and the
 * browser's own full screen is asked for too. Where the browser refuses or has none (iPhone
 * Safari, embedded views), the pinned block still fills the window.
 */
export function useFullScreen(root: RefObject<HTMLElement | null>) {
  const [full, setFull] = useState(false);
  const nativeFull = useRef(false);
  useEffect(() => {
    const sync = () => {
      if (root.current && document.fullscreenElement === root.current) nativeFull.current = true;
      else if (nativeFull.current) {
        nativeFull.current = false;
        setFull(false);
      }
    };
    document.addEventListener("fullscreenchange", sync);
    return () => document.removeEventListener("fullscreenchange", sync);
  }, [root]);
  const toggleFull = useCallback(() => {
    const el = root.current;
    if (!el) return;
    if (full) {
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
      setFull(false);
      return;
    }
    setFull(true);
    if (document.fullscreenEnabled && el.requestFullscreen) void el.requestFullscreen().catch(() => undefined);
  }, [full, root]);
  return { full, setFull, toggleFull };
}

/** Puts the hover note beside the pointer, flipped to the other side near the frame's right or
 * bottom edge. */
export function placeTip(tip: HTMLElement, point: { x: number; y: number }, frame: HTMLElement) {
  const gap = 14;
  const right = point.x + gap + tip.offsetWidth > frame.clientWidth;
  const below = point.y + gap + tip.offsetHeight > frame.clientHeight;
  const x = right ? point.x - gap - tip.offsetWidth : point.x + gap;
  const y = below ? point.y - gap - tip.offsetHeight : point.y + gap;
  tip.style.transform = `translate(${Math.max(4, x)}px, ${Math.max(4, y)}px)`;
}
