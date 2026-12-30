"use client";
// The topic comparison's map (K-1070, decision 0934): the states on the dashboards' own MapLibre map
// (components/map/engine.ts), shaded by one figure or one answer a state. A hover names the state and
// its value, and a click opens its address. The tables under it hold the same figures for the
// keyboard, and `fallback` stands in where the browser cannot draw the map.
import "maplibre-gl/dist/maplibre-gl.css";
import "@/components/map/map.css";
import "@/components/topics/topics.css";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { Map as MapLibreMap, MapMouseEvent } from "maplibre-gl";
import { buildStyle, type TileManifest } from "@/lib/map/style";
import { useSoftNav } from "@/lib/softNav";
import { openReveal, revealHref } from "@/lib/topics/reveal";
import { MapFrame, MapLegend, type LegendKey } from "@/components/map/MapParts";
import { US_BOUNDS, addHatch, createMap, placeTip, readColors, useThemeTick, type MapStatus } from "@/components/map/engine";

export type StateShape = {
  abbr: string;
  name: string;
  /** The value under the name in the hover note. */
  value: string;
  shade: string;
  /** Nothing known: drawn with a dashed outline, so it never reads as a plain zero. */
  unknown?: boolean;
  /** Where a click goes; none where the state has no page of its own here. */
  href?: string;
};

/** Alaska and Hawaii lie outside the first view, so each has a button. */
const PLACES = {
  States: US_BOUNDS,
  Alaska: [[-172, 52], [-129, 71.5]],
  Hawaii: [[-160.6, 18.7], [-154.6, 22.4]],
} satisfies Record<string, [[number, number], [number, number]]>;

export function TopicStatesMap({
  tilesUrl,
  states,
  title,
  label,
  keys,
  fallback,
  keysBelow = false,
}: {
  tilesUrl: string | null;
  states: StateShape[];
  title: ReactNode;
  /** The map's name for a screen reader. */
  label: string;
  keys: LegendKey[];
  fallback: ReactNode;
  /** The legend under the map, where the frame is too narrow to hold it without hiding states. */
  keysBelow?: boolean;
}) {
  const container = useRef<HTMLDivElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const hoverRef = useRef<string | null>(null);
  const [manifest, setManifest] = useState<TileManifest | null>(null);
  const [status, setStatus] = useState<MapStatus>(tilesUrl ? "loading" : "notiles");
  const themeTick = useThemeTick();
  const go = useSoftNav();
  const byId = useMemo(() => new Map(states.map((s) => [s.abbr, s])), [states]);
  const stale = useMemo(() => states.filter((s) => s.unknown).map((s) => s.abbr), [states]);
  const live = useRef({ byId, go });
  live.current = { byId, go };

  useEffect(() => {
    if (!tilesUrl) return;
    let cancelled = false;
    let map: MapLibreMap | null = null;
    (async () => {
      try {
        if (!container.current) return;
        const made = await createMap({
          tilesUrl,
          container: container.current,
          view: { shapes: "states", split: [], stale: [] },
          maxZoom: 8,
          cancelled: () => cancelled,
        });
        if (!made) return;
        map = made.map;
        const m = map;
        const at = (point: MapMouseEvent["point"]) => {
          const layers = m.getLayer("water-top") ? ["shade", "water-top"] : ["shade"];
          const top = m.queryRenderedFeatures(point, { layers })[0];
          return top?.layer.id === "shade" && typeof top.id === "string" ? live.current.byId.get(top.id) : undefined;
        };
        const hover = (id: string | null) => {
          if (hoverRef.current === id) return;
          for (const [abbr, hov] of [[hoverRef.current, false], [id, true]] as const) {
            if (abbr) m.setFeatureState({ source: "states", sourceLayer: "states", id: abbr }, { hov });
          }
          hoverRef.current = id;
        };
        const leave = () => {
          hover(null);
          m.getCanvas().style.cursor = "";
          if (tipRef.current) tipRef.current.hidden = true;
        };
        m.on("mousemove", (e: MapMouseEvent) => {
          const s = at(e.point);
          const tip = tipRef.current;
          if (!s || !tip) return leave();
          hover(s.abbr);
          m.getCanvas().style.cursor = s.href ? "pointer" : "";
          tip.children[0]!.textContent = s.name;
          tip.children[1]!.textContent = s.value;
          tip.hidden = false;
          placeTip(tip, e.point, m.getContainer());
        });
        m.getCanvasContainer().addEventListener("mouseleave", leave);
        m.on("click", (e: MapMouseEvent) => {
          const s = at(e.point);
          if (!s?.href) return;
          const { go: open } = live.current;
          if (revealHref(s.href, window.location)) openReveal(s.href, (to) => open(to, { scroll: false }));
          else open(s.href);
        });
        mapRef.current = m;
        setManifest(made.manifest);
        setStatus("ready");
      } catch (error) {
        const gpu = (error as Error | null)?.name === "GPUInitializationError";
        if (!gpu) console.warn("map failed to load", error);
        if (!cancelled) setStatus(gpu ? "nowebgl" : "failed");
      }
    })();
    return () => {
      cancelled = true;
      mapRef.current = null;
      map?.remove();
    };
  }, [tilesUrl]);

  useEffect(() => {
    const map = mapRef.current;
    if (status !== "ready" || !map || !manifest || !tilesUrl) return;
    const colors = readColors();
    addHatch(map, colors);
    map.setStyle(buildStyle(tilesUrl, manifest, colors, { shapes: "states", split: [], stale }) as never, { diff: true });
    const apply = () => {
      if (!map.getSource("states")) return;
      map.removeFeatureState({ source: "states", sourceLayer: "states" });
      for (const s of byId.values()) map.setFeatureState({ source: "states", sourceLayer: "states", id: s.abbr }, { k: s.shade });
    };
    if (map.isStyleLoaded()) apply();
    else map.once("idle", apply);
  }, [status, manifest, tilesUrl, byId, stale, themeTick]);

  if (status !== "loading" && status !== "ready") return <>{fallback}</>;
  return (
    <div className="kmap topic-states-map" data-states-map={status}>
      <div className="topic-map-places" role="group" aria-label="Part of the map">
        {(Object.keys(PLACES) as (keyof typeof PLACES)[]).map((k) => (
          <button key={k} type="button" className="btn small" disabled={status === "loading"} onClick={() => mapRef.current?.fitBounds(PLACES[k], { padding: 16, duration: 400 })}>
            {k}
          </button>
        ))}
      </div>
      <MapFrame busy={status === "loading"}>
        <div ref={container} className="kmap-canvas" role="region" aria-label={label} />
        {status === "loading" ? <p className="kmap-loading">Loading the map</p> : null}
        {keysBelow ? null : <MapLegend title={title} keys={keys} />}
        <div ref={tipRef} className="kmap-tip" hidden aria-hidden="true">
          <strong />
          <span />
        </div>
      </MapFrame>
      {keysBelow ? (
        <ul className="topic-map-keys">
          {keys.map((k) => <li key={k.key}><i className={`swatch ${k.swatch === "tile-empty" ? "topic-shade-none" : k.noData ? "topic-shade-unread" : `topic-shade-${k.swatch?.replace("map-", "")}`}`} aria-hidden="true" />{k.label}</li>)}
        </ul>
      ) : null}
      <noscript>{fallback}</noscript>
    </div>
  );
}
