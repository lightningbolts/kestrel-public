// The MapLibre style for the dashboards map (spec section 7 "Tiles", design spec "Geographic map").
// Every source, glyph and tile URL is built from the tiles base (our R2 domain, TILES_URL) and the
// manifest the tile job writes there, so the map loads nothing from any other host. There is no
// sprite: the map draws no icons. Colors come from the site's tokens, read in the browser, so the
// basemap follows the light or dark theme. docs/decisions/0082-maplibre-map.md
import type { Layer } from "./modes";

/** current.json, written by services/ingest/src/kestrel_ingest/maptiles/build.py. */
export type TileManifest = {
  basemap?: { key: string; build: string; built_at: string };
  glyphs?: string;
  shapes?: { layers: Record<"states" | "congress" | "upper" | "lower", string>; hash: string; built_at: string };
};

export type MapColors = {
  land: string;
  water: string;
  road: string;
  /** Building fills at street level, a step off the land. */
  building: string;
  /** Building outlines under the shapes' fills. */
  buildingLine: string;
  /** Parts adjacent shapes, so no two party fills touch (3:1 or more against each fill). */
  edge: string;
  /** The outline of an unshaded shape (3:1 or more against land). */
  line: string;
  /** State borders over the district layers, drawn on an edge-colored casing. */
  state: string;
  label: string;
  halo: string;
  ink: string;
  s1: string;
  s2: string;
  s3: string;
  s4: string;
  /** Answers that are kinds, with no order among them (K-1183). */
  k1: string;
  k2: string;
  k3: string;
  k4: string;
  k5: string;
  dem: string;
  rep: string;
  ind: string;
  /** A lean short of three in four, and one close to even (K-1080). */
  demPale: string;
  repPale: string;
  indPale: string;
  vacant: string;
};

/** The tokens each color comes from (app/globals.css, decision 0088). Each has a light and a dark
 * value, so the basemap and the shapes follow the site theme. */
export const COLOR_TOKENS: Record<keyof MapColors, string> = {
  land: "--map-land",
  water: "--map-water",
  road: "--map-road",
  building: "--map-building",
  buildingLine: "--map-building-line",
  edge: "--map-edge",
  line: "--map-line",
  state: "--map-state",
  label: "--map-label",
  halo: "--map-halo",
  ink: "--ink",
  s1: "--map-s1",
  s2: "--map-s2",
  s3: "--map-s3",
  s4: "--map-s4",
  k1: "--map-k1",
  k2: "--map-k2",
  k3: "--map-k3",
  k4: "--map-k4",
  k5: "--map-k5",
  dem: "--dem",
  rep: "--rep",
  ind: "--ind",
  demPale: "--dem-pale",
  repPale: "--rep-pale",
  indPale: "--ind-pale",
  vacant: "--map-vacant",
};

export const FONT = "Noto Sans Regular";
export const OSM_ATTRIBUTION = '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>';
export const TIGER_ATTRIBUTION = "U.S. Census Bureau TIGER/Line";

/** Which shapes are drawn and how. */
export type StyleView = {
  /** "states", or one district layer. */
  shapes: "states" | Layer;
  /** Ids drawn with the two-party hatch (a district split between parties, or a split legislature). */
  split: string[];
  /** Ids drawn with a dashed outline: states whose source is not current. */
  stale: string[];
  /** Outlines between shapes and the cased state borders. Off, only a thin state line stays over a
   * district layer, so the shading reads as one surface. Default on. */
  borders?: boolean;
};

function join(base: string, key: string): string {
  return `${base.replace(/\/+$/, "")}/${key.replace(/^\/+/, "")}`;
}

/** The pmtiles:// URL MapLibre reads a file through. */
export function pmtilesUrl(base: string, key: string): string {
  return `pmtiles://${join(base, key)}`;
}

const SHADE = ["coalesce", ["feature-state", "k"], "none"];
const ON = (state: string) => ["boolean", ["feature-state", state], false];

/** A width that grows with the zoom: [zoom, width] pairs. */
function byZoom(...stops: [number, number][]): unknown[] {
  return ["interpolate", ["linear"], ["zoom"], ...stops.flat()];
}

/** The map zooms to street level, where every building and side street is drawn (K-723). The
 * basemap's tiles stop at 15 and MapLibre draws them larger past it. */
export const STREET_MAXZOOM = 18;

/** Fills are solid at the national view and let the roads show through as the reader zooms in,
 * and thinner still at street level, so the streets and buildings read under the shading. */
function fillOpacity(shown: unknown[]): unknown[] {
  return ["interpolate", ["linear"], ["zoom"], 6, shown, 11, ["*", 0.72, shown], 15, ["*", 0.5, shown]];
}

// Loose types: the style spec's own types are heavy to import on the server, and the map checks
// the style when it loads it.
type Json = Record<string, unknown>;

/**
 * The map's style for one view and one theme. Layers, bottom to top: land and water, roads,
 * side streets and buildings (street level), the shapes' fills, water again (so a shape drawn over a lake or bay is cut to the shore), the
 * outlines that part adjacent fills, state borders, building outlines, hover and selection, then
 * place and street names.
 */
export function buildStyle(base: string, manifest: TileManifest, c: MapColors, view: StyleView): Json {
  const shapes = manifest.shapes?.layers;
  const sources: Json = {};
  // The sea is wherever the basemap has no earth, so the background is the water color.
  const layers: Json[] = [{ id: "background", type: "background", paint: { "background-color": c.water } }];
  // Water polygons. The basemap's untyped "water" areas are simplified into long wedges at middle
  // zooms, so they are left out; above the shapes only the sea and lakes are drawn, which cuts a
  // district drawn over a lake or bay back to the shore.
  const water = (id: string, filter: unknown[]): Json => ({
    id,
    type: "fill",
    source: "basemap",
    "source-layer": "water",
    filter: ["all", ["match", ["geometry-type"], ["Polygon", "MultiPolygon"], true, false], filter],
    paint: { "fill-color": c.water },
  });
  if (manifest.basemap) {
    sources.basemap = {
      type: "vector",
      url: pmtilesUrl(base, manifest.basemap.key),
      attribution: OSM_ATTRIBUTION,
    };
    layers.push(
      { id: "earth", type: "fill", source: "basemap", "source-layer": "earth", paint: { "fill-color": c.land } },
      water("water", ["any", ["!=", ["get", "kind"], "water"], ["has", "kind_detail"]]),
      {
        id: "roads",
        type: "line",
        source: "basemap",
        "source-layer": "roads",
        minzoom: 5,
        filter: ["in", ["get", "kind"], ["literal", ["highway", "major_road"]]],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": c.road,
          "line-width": byZoom([5, 0.5], [8, 1], [12, 3], [15, 7], [18, 22]),
        },
      },
      // Street level (K-723): side streets, then buildings with their outlines.
      {
        id: "streets",
        type: "line",
        source: "basemap",
        "source-layer": "roads",
        minzoom: 12,
        filter: ["in", ["get", "kind"], ["literal", ["minor_road", "other"]]],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": c.road,
          "line-width": byZoom([12, 0.5], [15, 3], [18, 14]),
        },
      },
      {
        id: "buildings",
        type: "fill",
        source: "basemap",
        "source-layer": "buildings",
        minzoom: 14,
        paint: {
          "fill-color": c.building,
          "fill-outline-color": c.buildingLine,
          "fill-opacity": byZoom([14, 0], [15, 1]),
        },
      },
    );
  }
  if (shapes) {
    // Only the shapes this view draws: the states (their borders sit over every view) and the
    // shown district layer. Each source fetches its file's header on load, so listing all four made
    // the States view wait on three files it never draws (UI test 2026-11-25, F-22).
    for (const name of new Set(["states", view.shapes] as const)) {
      sources[name] = {
        type: "vector",
        url: pmtilesUrl(base, shapes[name]),
        promoteId: "id",
        attribution: TIGER_ATTRIBUTION,
      };
    }
    const source = view.shapes;
    const states = source === "states";
    const shape = { source, "source-layer": source };
    layers.push(
      {
        id: "shade",
        type: "fill",
        ...shape,
        paint: {
          "fill-color": [
            "match",
            SHADE,
            "s1",
            c.s1,
            "s2",
            c.s2,
            "s3",
            c.s3,
            "s4",
            c.s4,
            "k1",
            c.k1,
            "k2",
            c.k2,
            "k3",
            c.k3,
            "k4",
            c.k4,
            "k5",
            c.k5,
            "dem",
            c.dem,
            "rep",
            c.rep,
            "ind",
            c.ind,
            "dem-pale",
            c.demPale,
            "rep-pale",
            c.repPale,
            "even",
            c.indPale,
            "vacant",
            c.vacant,
            c.land,
          ],
          "fill-opacity": fillOpacity(["match", SHADE, "none", 0, "split", 0, 1]),
        },
      },
      {
        id: "hatch",
        type: "fill",
        ...shape,
        filter: ["in", ["get", "id"], ["literal", view.split]],
        paint: { "fill-pattern": "split", "fill-opacity": fillOpacity(["literal", 1]) },
      },
    );
    if (manifest.basemap) {
      const kind = ["in", ["get", "kind"], ["literal", ["ocean", "lake"]]];
      const open = ["any", kind, ["==", ["get", "kind_detail"], "lake"]];
      layers.push(water("water-top", open));
    }
    const borders = view.borders !== false;
    if (borders) {
      layers.push({
        id: "outline",
        type: "line",
        ...shape,
        layout: { "line-join": "round" },
        paint: {
          // A shaded shape is parted from its neighbors by the edge color, so two party fills never touch.
          "line-color": ["case", ["==", SHADE, "none"], c.line, c.edge],
          "line-width": states ? byZoom([3, 0.9], [6, 1.6], [10, 2.5]) : byZoom([3, 0.25], [6, 0.7], [9, 1.3], [12, 2]),
        },
      });
    }
    if (!states) {
      // State borders over a district layer: a dark (or light) line on an edge-colored casing.
      const border = { source: "states", "source-layer": "states", layout: { "line-join": "round" } };
      if (borders) {
        layers.push({
          id: "state-casing",
          type: "line",
          ...border,
          paint: { "line-color": c.edge, "line-width": byZoom([3, 1.8], [8, 4]) },
        });
      }
      layers.push({
        id: "state-line",
        type: "line",
        ...border,
        paint: { "line-color": c.state, "line-width": borders ? byZoom([3, 0.6], [8, 1.5]) : byZoom([3, 0.4], [8, 0.8]) },
      });
    }
    layers.push({
      id: "stale",
      type: "line",
      ...shape,
      filter: ["in", ["get", "id"], ["literal", view.stale]],
      paint: { "line-color": c.ink, "line-width": 1.4, "line-dasharray": [2, 1.5] },
    });
  }
  if (manifest.basemap) {
    // Building outlines over the shapes' fills in the edge color, the color that parts fills, so a
    // building shows on every shade at street level.
    layers.push({
      id: "building-edges",
      type: "line",
      source: "basemap",
      "source-layer": "buildings",
      minzoom: 15,
      paint: { "line-color": c.edge, "line-width": byZoom([15, 0.5], [18, 1.2]), "line-opacity": 0.7 },
    });
    layers.push({
      id: "boundaries",
      type: "line",
      source: "basemap",
      "source-layer": "boundaries",
      filter: ["==", ["get", "kind"], "country"],
      paint: { "line-color": c.line, "line-width": byZoom([3, 0.8], [8, 1.5]) },
    });
  }
  if (shapes) {
    const shape = { source: view.shapes, "source-layer": view.shapes, layout: { "line-join": "round" } };
    // Hover and selection: an ink line on an edge-colored casing, so it shows on every fill.
    layers.push(
      {
        id: "hover-casing",
        type: "line",
        ...shape,
        paint: { "line-color": c.edge, "line-width": 4, "line-opacity": ["case", ON("hov"), 1, 0] },
      },
      {
        id: "hover",
        type: "line",
        ...shape,
        paint: { "line-color": c.ink, "line-width": 1.5, "line-opacity": ["case", ON("hov"), 1, 0] },
      },
      {
        id: "selected-casing",
        type: "line",
        ...shape,
        paint: { "line-color": c.edge, "line-width": 6, "line-opacity": ["case", ON("sel"), 1, 0] },
      },
      {
        id: "selected",
        type: "line",
        ...shape,
        paint: { "line-color": c.ink, "line-width": 3, "line-opacity": ["case", ON("sel"), 1, 0] },
      },
    );
  }
  if (manifest.basemap && manifest.glyphs) {
    const text = { "text-color": c.label, "text-halo-color": c.halo, "text-halo-width": 1.6, "text-halo-blur": 0.4 };
    layers.push(
      {
        id: "regions",
        type: "symbol",
        source: "basemap",
        "source-layer": "places",
        minzoom: 3,
        maxzoom: 7,
        filter: ["==", ["get", "kind"], "region"],
        layout: {
          // Postal abbreviations at the national view, full names once there is room.
          "text-field": ["step", ["zoom"], ["coalesce", ["get", "ref"], ["get", "name"]], 5, ["get", "name"]],
          "text-font": [FONT],
          "text-transform": "uppercase",
          "text-letter-spacing": 0.08,
          "text-size": byZoom([3, 10.5], [7, 13]),
          "text-max-width": 7,
        },
        paint: text,
      },
      {
        id: "places",
        type: "symbol",
        source: "basemap",
        "source-layer": "places",
        minzoom: 5,
        filter: ["all", ["==", ["get", "kind"], "locality"], ["<=", ["get", "min_zoom"], ["zoom"]]],
        layout: {
          "text-field": ["get", "name"],
          "text-font": [FONT],
          "text-size": byZoom([5, 11], [8, 13], [12, 15]),
          "text-max-width": 8,
          "symbol-sort-key": ["*", -1, ["coalesce", ["get", "population_rank"], 0]],
        },
        paint: text,
      },
      {
        id: "street-names",
        type: "symbol",
        source: "basemap",
        "source-layer": "roads",
        minzoom: 14,
        filter: ["all", ["has", "name"], ["in", ["get", "kind"], ["literal", ["highway", "major_road", "minor_road"]]]],
        layout: {
          "symbol-placement": "line",
          "text-field": ["get", "name"],
          "text-font": [FONT],
          "text-size": byZoom([14, 11], [18, 14]),
        },
        paint: text,
      },
    );
  }
  sources.pin = { type: "geojson", data: { type: "FeatureCollection", features: [] } };
  layers.push({
    id: "pin",
    type: "circle",
    source: "pin",
    paint: { "circle-radius": 6, "circle-color": c.ink, "circle-stroke-color": c.edge, "circle-stroke-width": 3 },
  });
  const style: Json = { version: 8, sources, layers };
  if (manifest.glyphs) style.glyphs = join(base, manifest.glyphs);
  return style;
}

/** Every URL a style can make the map fetch, for the no-third-party-host check. */
export function styleUrls(style: Json): string[] {
  const urls: string[] = [];
  if (typeof style.glyphs === "string") urls.push(style.glyphs);
  if (typeof style.sprite === "string") urls.push(style.sprite);
  for (const s of Object.values((style.sources ?? {}) as Record<string, Json>)) {
    if (typeof s.url === "string") urls.push(s.url.replace(/^pmtiles:\/\//, ""));
    if (Array.isArray(s.tiles)) urls.push(...(s.tiles as string[]));
  }
  return urls;
}
