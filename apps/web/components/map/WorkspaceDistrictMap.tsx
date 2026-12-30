"use client";
// The workspace district map (K-239, decision 0315): one legislature's districts on one chamber's
// layer, shaded by the distinct tracked bills across each district's members for a measure. It
// draws from the same tiles and style as the workspace state map (lib/map/style.ts) and joins the
// precomputed figures (app.ws_district_figures) as feature state, so it runs no query (AGENTS.md
// rule 25). It never uses party colors or the position colors; the shades are --s1 to --s4.
// Since K-475 (decision 0527) it runs on the public map's engine (./engine.ts) with the same
// toolbar, hover note, details panel, outline switch, and full screen. Selecting a district opens a
// panel with each count linked to the bills behind it. The table the page renders under the map
// carries every count, and it is the whole view without WebGL or tiles.
import "maplibre-gl/dist/maplibre-gl.css";
import "./map.css";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Map as MapLibreMap, MapMouseEvent } from "maplibre-gl";
import { formatCount, plural } from "@/lib/format";
import { PersonName } from "@/components/PersonName";
import { partyLetter } from "@/lib/party";
import { binLabels } from "@/lib/map/legend";
import { DISTRICT_MAP_MODES, type DistrictMapMode } from "@/lib/map/district-modes";
import { binOf, modeBins } from "@/lib/map/modes";
import { buildStyle, type TileManifest } from "@/lib/map/style";
import { COPY as MAP_COPY } from "@/lib/map/copy";
import { MapFrame, MapLegend, MapPanel, keepClear } from "./MapParts";
import { US_BOUNDS, addHatch, createMap, placeTip, readColors, useFullScreen, useThemeTick, type MapStatus } from "./engine";
import { WS_DISTRICT_COPY as COPY } from "@/lib/map/workspace-district-copy";
import { MenuSelect } from "@/components/MenuSelect";

export type { DistrictMapMode };
export type DistrictMapLayer = "congress" | "upper" | "lower";
/** One district on the map: its counts per measure. */
export type DistrictMapDistrict = {
  id: string;
  name: string;
  counts: Record<DistrictMapMode, number>;
  /** Who holds the district: a reader looks for a member, not a number (K-1063). */
  members?: { id: string; name: string; party: string | null }[];
};

/** The districts a measure reaches and the few with the most, in words over the map (K-1063). */
export function districtLeaders(districts: readonly DistrictMapDistrict[], mode: DistrictMapMode) {
  const reached = districts.filter((d) => d.counts[mode] > 0);
  return {
    reached: reached.length,
    top: [...reached].sort((a, b) => b.counts[mode] - a.counts[mode]).slice(0, 3),
  };
}

const memberNames = (d: DistrictMapDistrict) =>
  (d.members ?? []).map((m) => (m.party ? `${m.name} (${partyLetter(m.party)})` : m.name)).join(", ");

/** Each district's shade class for a mode: s1 to s4 for a count above zero, none for zero. */
export function districtShades(districts: DistrictMapDistrict[], mode: DistrictMapMode) {
  const values = districts.map((d) => d.counts[mode]);
  const raw = modeBins(Math.max(0, ...values), true);
  const bins = raw.map((b, i) => ({
    ...b,
    lo: i === 0 ? Math.min(1, b.hi) : b.lo,
    cls: `s${i + 1 + (4 - raw.length)}`,
  }));
  const keys = new Map(
    districts.map((d) => [d.id, d.counts[mode] > 0 ? (binOf(d.counts[mode], bins)?.cls ?? "none") : "none"]),
  );
  return { bins, keys };
}

/** The view box from a map's bbox (west, south, east, north). */
export function boundsOf(bbox: number[] | null): [[number, number], [number, number]] {
  const [w, so, e, n] = bbox ?? [];
  if (bbox?.length !== 4 || ![w, so, e, n].every((x) => Number.isFinite(x))) return US_BOUNDS;
  return [
    [w as number, so as number],
    [e as number, n as number],
  ];
}

export function WorkspaceDistrictMap({
  tilesUrl,
  layer,
  bbox,
  districts,
  billsHref,
  modes = DISTRICT_MAP_MODES,
}: {
  tilesUrl: string | null;
  layer: DistrictMapLayer;
  bbox: number[] | null;
  districts: DistrictMapDistrict[];
  /** The bills page for this map; a district and a measure finish it. */
  billsHref: string;
  modes?: readonly DistrictMapMode[];
}) {
  const container = useRef<HTMLDivElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const hoverRef = useRef<string | null>(null);
  const selRef = useRef<string | null>(null);
  const [manifest, setManifest] = useState<TileManifest | null>(null);
  const [status, setStatus] = useState<MapStatus>(tilesUrl ? "loading" : "notiles");
  const [mode, setMode] = useState<DistrictMapMode>(modes[0] ?? "sponsored");
  const [borders, setBorders] = useState(true);
  const [selected, setSelected] = useState<string | null>(null);
  const { full, setFull, toggleFull } = useFullScreen(rootRef);
  const themeTick = useThemeTick();
  const shading = useMemo(() => districtShades(districts, mode), [districts, mode]);
  const leaders = useMemo(() => districtLeaders(districts, mode), [districts, mode]);
  const hrefOf = (id: string, m: DistrictMapMode) => `${billsHref}&district=${encodeURIComponent(id)}&measure=${m}`;
  const byId = useMemo(() => new Map(districts.map((d) => [d.id, d])), [districts]);
  const live = useRef({ mode, byId });
  live.current = { mode, byId };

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
          view: { shapes: layer, split: [], stale: [] },
          bounds: boundsOf(bbox),
          cancelled: () => cancelled,
        });
        if (!made) return;
        map = made.map;
        if (!made.manifest.shapes?.layers?.[layer]) throw new Error(`no ${layer} shapes in the manifest`);
        const m = map;
        const at = (point: MapMouseEvent["point"]) => {
          const layers = m.getLayer("water-top") ? ["shade", "water-top"] : ["shade"];
          const top = m.queryRenderedFeatures(point, { layers })[0];
          const id = top?.layer.id === "shade" && typeof top.id === "string" ? top.id : null;
          return id && live.current.byId.has(id) ? id : null;
        };
        const hover = (id: string | null) => {
          const prev = hoverRef.current;
          if (prev === id) return;
          if (prev) m.setFeatureState({ source: layer, sourceLayer: layer, id: prev }, { hov: false });
          hoverRef.current = id;
          if (id) m.setFeatureState({ source: layer, sourceLayer: layer, id }, { hov: true });
        };
        const hideTip = () => {
          hover(null);
          if (tipRef.current) tipRef.current.hidden = true;
        };
        m.on("mousemove", (e: MapMouseEvent) => {
          const id = at(e.point);
          const d = id ? live.current.byId.get(id) : undefined;
          m.getCanvas().style.cursor = d ? "pointer" : "";
          const tip = tipRef.current;
          if (!d || !tip) return hideTip();
          hover(id);
          tip.children[0]!.textContent = d.name;
          tip.children[1]!.textContent = memberNames(d);
          tip.children[2]!.textContent = `${COPY.modes[live.current.mode]}: ${formatCount(d.counts[live.current.mode])}`;
          tip.hidden = false;
          placeTip(tip, e.point, m.getContainer());
        });
        m.getCanvasContainer().addEventListener("mouseleave", hideTip);
        m.on("click", (e: MapMouseEvent) => {
          const id = at(e.point);
          setSelected(id);
          const frame = container.current?.parentElement;
          const shift = id && frame ? keepClear(frame, e.point) : null;
          if (shift) m.panBy(shift, { duration: 300 });
        });
        if (cancelled) return;
        mapRef.current = m;
        setManifest(made.manifest);
        setStatus("ready");
      } catch (error) {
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
    // The page remounts the map (a key) when the layer or legislature changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Redraw: the style for the theme and the outline switch, then each district's shade.
  useEffect(() => {
    const map = mapRef.current;
    if (status !== "ready" || !map || !manifest || !tilesUrl) return;
    const colors = readColors();
    addHatch(map, colors);
    map.setStyle(buildStyle(tilesUrl, manifest, colors, { shapes: layer, split: [], stale: [], borders }) as never, { diff: true });
    const apply = () => {
      if (!map.getSource(layer)) return;
      map.removeFeatureState({ source: layer, sourceLayer: layer });
      for (const [id, k] of shading.keys) map.setFeatureState({ source: layer, sourceLayer: layer, id }, { k });
      if (selRef.current) map.setFeatureState({ source: layer, sourceLayer: layer, id: selRef.current }, { sel: true });
    };
    if (map.isStyleLoaded()) apply();
    else map.once("idle", apply);
  }, [status, manifest, tilesUrl, shading, layer, borders, themeTick]);

  // The selected district: a heavy outline.
  useEffect(() => {
    const map = mapRef.current;
    if (status !== "ready" || !map) return;
    if (selRef.current) map.setFeatureState({ source: layer, sourceLayer: layer, id: selRef.current }, { sel: false });
    selRef.current = selected;
    if (selected) map.setFeatureState({ source: layer, sourceLayer: layer, id: selected }, { sel: true });
  }, [selected, status, layer]);

  const sel = selected ? byId.get(selected) : undefined;
  if (status === "notiles" || status === "nowebgl" || status === "failed") {
    return (
      <div className="kmap" data-ws-district-map={layer}>
        <MapFrame fallback={{ status, words: COPY.fallback[status] }} />
      </div>
    );
  }
  return (
    <div
      ref={rootRef}
      className="kmap"
      data-ws-district-map={layer}
      data-full={full ? "" : undefined}
      onKeyDown={(e) => {
        if (e.key !== "Escape") return;
        if (selected) setSelected(null);
        else if (full && !document.fullscreenElement) setFull(false);
      }}
    >
      {/* The public map's toolbar (K-475): what to map, then the view actions at the row's end. */}
      <div className="kmap-controls" role="toolbar" aria-label={MAP_COPY.toolbarLabel}>
        <div className="kmap-tb" data-tb="what">
          {/* The public map's menu, so every map switches its measure the same way (K-594). */}
          <MenuSelect
            name="mode"
            label={COPY.modeLabel}
            options={modes.map((m) => ({ value: m, label: COPY.modes[m] }))}
            defaultValue={mode}
            onChange={(v) => setMode(v as DistrictMapMode)}
          />
        </div>
        <div className="kmap-tb" data-tb="view">
          <button type="button" className="btn ghost" onClick={() => setBorders((b) => !b)}>
            {borders ? MAP_COPY.bordersOn : MAP_COPY.bordersOff}
          </button>
          <button type="button" className="btn ghost" onClick={toggleFull}>
            {full ? MAP_COPY.exitFullScreen : MAP_COPY.fullScreen}
          </button>
        </div>
      </div>
      <p className="note kmap-words">{COPY.words[mode]}</p>
      <p className="kmap-leaders" data-leaders={mode} aria-live="polite">
        {leaders.reached === 0
          ? COPY.noneReached
          : COPY.reached.replace("{n}", plural(leaders.reached, "district")).replace("{have}", leaders.reached === 1 ? "has" : "have")}
        {leaders.top.length > 0 ? ` ${COPY.most} ` : null}
        {leaders.top.map((d, i) => (
          <span key={d.id}>
            {i > 0 ? ", " : null}
            {memberNames(d) || d.name}{" "}
            <Link className="fig" href={hrefOf(d.id, mode)} prefetch={false} aria-label={`${plural(d.counts[mode], "bill")}, ${d.name}`}>
              {formatCount(d.counts[mode])}
            </Link>
          </span>
        ))}
        {leaders.top.length > 0 ? "." : null}
      </p>
      <MapFrame busy={status === "loading"} panelOpen={sel !== undefined}>
        <div ref={container} className="kmap-canvas" role="region" aria-label={COPY.mapLabel} />
        {status === "loading" ? <p className="kmap-loading">{COPY.loading}</p> : null}
        <MapLegend
          title={COPY.modes[mode]}
          scale={{ steps: binLabels(shading.bins, formatCount), format: formatCount }}
          keys={[{ key: "none", swatch: "tile-empty", label: COPY.unshaded, noData: true }]}
        />
        <div ref={tipRef} className="kmap-tip" hidden aria-hidden="true">
          <strong />
          <span />
          <span />
        </div>
        {sel ? (
          <MapPanel title={sel.name} label={MAP_COPY.panelLabel} closeLabel={MAP_COPY.close} onClose={() => setSelected(null)}>
            <div data-panel-district={sel.id}>
              {sel.members?.length ? (
                <p className="kmap-members">
                  {sel.members.map((m, i) => (
                    <span key={m.id}>
                      {i > 0 ? ", " : null}
                      <PersonName id={m.id} name={m.name} party={m.party} />
                    </span>
                  ))}
                </p>
              ) : null}
              <dl className="kmap-figures">
                {modes.map((m) => (
                  <div key={m} data-current={mode === m ? "" : undefined}>
                    <dt>{COPY.modes[m]}</dt>
                    <dd>
                      <Link className="fig" href={hrefOf(sel.id, m)} prefetch={false}>
                        {formatCount(sel.counts[m])}
                      </Link>
                    </dd>
                  </div>
                ))}
              </dl>
              <p>
                <Link href={hrefOf(sel.id, mode)}>{COPY.open.replace("{name}", sel.name)}</Link>
              </p>
            </div>
          </MapPanel>
        ) : null}
      </MapFrame>
    </div>
  );
}
