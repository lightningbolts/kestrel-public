// K-87 (UI test 2026-11-25, F-22): the map's style loads only the shapes it draws, so the States
// view does not fetch the congress, upper, and lower files; and the map makes no throwaway WebGL
// context and keeps its hatch canvas off the GPU, the two slow calls in a browser without a GPU.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { buildStyle, type MapColors } from "@/lib/map/style";

describe("the map loads only the shapes it draws (F-22)", () => {
  const manifest = {
    basemap: { key: "basemap/b.pmtiles", build: "b", built_at: "x" },
    glyphs: "fonts/{fontstack}/{range}.pbf",
    shapes: {
      layers: { states: "shapes/a/states.pmtiles", congress: "shapes/a/congress.pmtiles", upper: "shapes/a/upper.pmtiles", lower: "shapes/a/lower.pmtiles" },
      hash: "a",
      built_at: "x",
    },
  };
  const colors = new Proxy({}, { get: () => "#123456" }) as MapColors;
  const shapeSources = (shapes: "states" | "congress" | "upper" | "lower") =>
    Object.keys((buildStyle("https://t", manifest, colors, { shapes, split: [], stale: [] }) as { sources: object }).sources)
      .filter((k) => ["states", "congress", "upper", "lower"].includes(k))
      .sort();

  it("the States view fetches the states file only; a district view adds its own layer", () => {
    expect(shapeSources("states")).toEqual(["states"]);
    expect(shapeSources("lower")).toEqual(["lower", "states"]);
    expect(shapeSources("upper")).toEqual(["states", "upper"]);
    expect(shapeSources("congress")).toEqual(["congress", "states"]);
  });

  it("feature-state calls skip a source the style no longer has", () => {
    const src = readFileSync(new URL("../components/map/KestrelMap.tsx", import.meta.url), "utf8");
    // Every call that touches a source left over from the last view checks it first.
    for (const m of src.matchAll(/^.*(removeFeatureState|setFeatureState)\(\{ source: (prev|sel)\.source.*$/gm)) {
      expect(m[0], m[0]).toMatch(/map\.getSource\((prev|sel)\.source\)/);
    }
  });

  it("makes no test WebGL context, and reads the hatch from a canvas kept in memory", () => {
    const src = readFileSync(new URL("../components/map/KestrelMap.tsx", import.meta.url), "utf8");
    // The hatch canvas lives in the shared map engine (K-475), which every map uses.
    const engine = readFileSync(new URL("../components/map/engine.ts", import.meta.url), "utf8");
    expect(src).not.toMatch(/getContext\("webgl2?"\)/);
    expect(engine).not.toMatch(/getContext\("webgl2?"\)/);
    // A browser without WebGL2 still gets the "cannot display the map" note, from MapLibre's own error.
    expect(src).toMatch(/name === "GPUInitializationError"\) \{\s*if \(!cancelled\) setStatus\("nowebgl"\)/);
    expect(engine).toContain('getContext("2d", { willReadFrequently: true })');
    expect(src).toMatch(/\baddHatch\(/);
  });
});
