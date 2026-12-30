// The vote page's district-shapes style (K-226, decision 0305): the dashboards style of
// lib/map/style.ts, with the same basemap, tile sources, outlines, state borders, and hover and
// selection lines, but with each shape's fill read from its feature state as a color, so the
// vote's color groups (lib/seats groupOf) need no fixed list in the style. Hatched shapes get one
// pattern layer per pair of fills.
import { buildStyle, type MapColors, type TileManifest } from "./style";
import type { VoteMapSource } from "@/lib/data/voteMap";

type Json = Record<string, unknown>;

const FILL = ["coalesce", ["feature-state", "c"], "none"];
const SHOWN = ["case", ["==", FILL, "none"], 0, 1];

/** Solid at the national view; the roads show through as the reader zooms in, as on the dashboards. */
function opacity(shown: unknown): unknown[] {
  return ["interpolate", ["linear"], ["zoom"], 6, shown, 11, ["*", 0.72, shown]];
}

export function voteStyle(
  base: string,
  manifest: TileManifest,
  c: MapColors,
  source: VoteMapSource,
  hatches: { image: string; ids: string[] }[],
): Json {
  const style = buildStyle(base, manifest, c, { shapes: source, split: [], stale: [] });
  const layers = (style.layers as Json[]).flatMap((layer): Json[] => {
    if (layer.id === "shade") {
      return [
        {
          ...layer,
          paint: {
            "fill-color": ["to-color", ["coalesce", ["feature-state", "c"], c.land], c.land],
            "fill-opacity": opacity(SHOWN),
          },
        },
      ];
    }
    if (layer.id === "hatch") {
      return hatches.map((h, i) => ({
        id: `hatch-${i}`,
        type: "fill",
        source,
        "source-layer": source,
        filter: ["in", ["get", "id"], ["literal", h.ids]],
        paint: { "fill-pattern": h.image, "fill-opacity": opacity(1) },
      }));
    }
    if (layer.id === "outline") {
      // A not-voting seat in the Party and vote view is paper edged in its party's color.
      return [
        layer,
        {
          id: "vote-edge",
          type: "line",
          source,
          "source-layer": source,
          layout: { "line-join": "round" },
          paint: {
            "line-color": ["to-color", ["coalesce", ["feature-state", "o"], "rgba(0,0,0,0)"], "rgba(0,0,0,0)"],
            "line-width": 2,
          },
        },
      ];
    }
    return [layer];
  });
  return { ...style, layers };
}
