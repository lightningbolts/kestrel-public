// K-27 (decision 0088): the map has a light and a dark theme, and its colors meet WCAG AA in both.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { buildStyle, COLOR_TOKENS, STREET_MAXZOOM, styleUrls, type MapColors, type TileManifest } from "@/lib/map/style";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const css = read("app/globals.css");
const mapCss = read("components/map/map.css");

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}
const ratio = (a: string, b: string) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
};

// The landing pages' dark band sets its own copy of some tokens (decision 0857); no map sits on it.
const themed = css.replace(/[^{}]*\.dark-band[^{}]*\{[^{}]*\}/g, "");

/** A token's three values, in the order globals.css sets them: light, the dark media query, and data-theme dark. */
function values(name: string): string[] {
  return [...themed.matchAll(new RegExp(`--${name}: (#[0-9a-fA-F]{6});`, "g"))].map((m) => m[1]!.toLowerCase());
}
const THEMES = { light: 0, dark: 2 } as const;
const token = (name: string, theme: keyof typeof THEMES) => values(name)[THEMES[theme]]!;

describe("map theme tokens", () => {
  it("sets every map token in the light block and both dark blocks, with the same dark value", () => {
    for (const t of Object.values(COLOR_TOKENS)) {
      const v = values(t.slice(2));
      expect(v, t).toHaveLength(3);
      expect(v[1], `${t} dark media query and data-theme dark`).toBe(v[2]);
    }
  });

  for (const theme of ["light", "dark"] as const) {
    describe(theme, () => {
      const c = (name: string) => token(name, theme);

      it("parts adjacent party fills with an edge at 3 to 1 or more against each fill", () => {
        for (const p of ["dem", "rep", "ind"]) expect(ratio(c(p), c("map-edge")), p).toBeGreaterThanOrEqual(3);
      });

      it("sets party fills apart from the land at 3 to 1 or more", () => {
        for (const p of ["dem", "rep", "ind"]) expect(ratio(c(p), c("map-land")), p).toBeGreaterThanOrEqual(3);
      });

      it("draws unshaded outlines and legend swatch borders at 3 to 1 or more", () => {
        expect(ratio(c("map-line"), c("map-land"))).toBeGreaterThanOrEqual(3);
        expect(ratio(c("map-line"), c("surface"))).toBeGreaterThanOrEqual(3);
      });

      it("draws state borders, hover, and selection on a casing at 3 to 1 or more", () => {
        expect(ratio(c("map-state"), c("map-edge"))).toBeGreaterThanOrEqual(3);
        expect(ratio(c("ink"), c("map-edge"))).toBeGreaterThanOrEqual(3);
      });

      it("gives place labels 4.5 to 1 against their halo and the land", () => {
        expect(ratio(c("map-label"), c("map-halo"))).toBeGreaterThanOrEqual(4.5);
        expect(ratio(c("map-label"), c("map-land"))).toBeGreaterThanOrEqual(4.5);
      });
    });
  }

  it("outlines every legend swatch in --map-line", () => {
    expect(mapCss).toMatch(/\.kmap-legend \.swatch \{[^}]*border: 1px solid var\(--map-line\)/);
  });
});

describe("map style", () => {
  const base = "https://tiles.example.org";
  const manifest: TileManifest = {
    basemap: { key: "basemap/20261122.pmtiles", build: "20261122", built_at: "x" },
    glyphs: "fonts/{fontstack}/{range}.pbf",
    shapes: {
      layers: {
        states: "shapes/a/states.pmtiles",
        congress: "shapes/a/congress.pmtiles",
        upper: "shapes/a/upper.pmtiles",
        lower: "shapes/a/lower.pmtiles",
      },
      hash: "a",
      built_at: "x",
    },
  };
  // Each color is its own name, so a test can see which color a layer uses.
  const colors = Object.fromEntries(Object.keys(COLOR_TOKENS).map((k) => [k, k])) as MapColors;
  type Layer = { id: string; source?: string; paint?: Record<string, unknown> };
  const layers = (shapes: "states" | "lower") =>
    (buildStyle(base, manifest, colors, { shapes, split: [], stale: [] }).layers as Layer[]);
  const ids = (shapes: "states" | "lower") => layers(shapes).map((l) => l.id);

  it("draws the sea as the background and cuts shapes back to the shore", () => {
    const l = layers("lower");
    expect(l[0]!.paint!["background-color"]).toBe("water");
    expect(ids("lower").indexOf("water-top")).toBeGreaterThan(ids("lower").indexOf("shade"));
  });

  it("outlines shaded shapes in the edge color and unshaded ones in the line color", () => {
    const outline = layers("lower").find((l) => l.id === "outline")!;
    expect(JSON.stringify(outline.paint!["line-color"])).toMatch(/"line","edge"\]$/);
  });

  it("draws hover and selection over an edge-colored casing", () => {
    const l = layers("lower");
    const at = (id: string) => ids("lower").indexOf(id);
    for (const id of ["hover", "selected"]) {
      expect(at(`${id}-casing`), id).toBeGreaterThanOrEqual(0);
      expect(at(`${id}-casing`), id).toBeLessThan(at(id));
      expect(l[at(`${id}-casing`)]!.paint!["line-color"]).toBe("edge");
      expect(l[at(id)]!.paint!["line-color"]).toBe("ink");
    }
  });

  it("draws state borders over the district layers only", () => {
    expect(ids("lower")).toEqual(expect.arrayContaining(["state-casing", "state-line"]));
    expect(ids("states")).not.toContain("state-line");
    expect(layers("lower").find((l) => l.id === "state-line")!.source).toBe("states");
  });

  it("drops the outlines and the state casing when borders are off, keeping a thin state line", () => {
    const off = (shapes: "states" | "lower") =>
      (buildStyle(base, manifest, colors, { shapes, split: [], stale: [], borders: false }).layers as Layer[]).map((l) => l.id);
    expect(off("lower")).not.toContain("outline");
    expect(off("lower")).not.toContain("state-casing");
    expect(off("lower")).toContain("state-line");
    expect(off("states")).not.toContain("outline");
    // Hover and selection stay, so a shape still shows where the pointer is.
    expect(off("lower")).toEqual(expect.arrayContaining(["hover", "selected"]));
    expect(ids("lower")).toContain("outline");
  });

  it("draws streets and buildings at street level, under the fills, with outlines over them (K-723)", () => {
    const l = layers("lower");
    const at = (id: string) => ids("lower").indexOf(id);
    expect(STREET_MAXZOOM).toBeGreaterThanOrEqual(18);
    for (const id of ["streets", "buildings"]) expect(at(id), id).toBeLessThan(at("shade"));
    expect(at("building-edges")).toBeGreaterThan(at("shade"));
    expect(at("building-edges")).toBeLessThan(at("hover-casing"));
    const fill = l[at("buildings")]!;
    expect(fill.paint!["fill-color"]).toBe("building");
    expect(fill.paint!["fill-outline-color"]).toBe("buildingLine");
    expect(l[at("building-edges")]!.paint!["line-color"]).toBe("edge");
    expect(at("street-names")).toBeGreaterThan(at("selected"));
    // The fills thin out at street level so the buildings read under them.
    expect(JSON.stringify(l[at("shade")]!.paint!["fill-opacity"])).toContain('15,["*",0.5');
  });

  it("still loads everything from the tiles host", () => {
    const style = buildStyle(base, manifest, colors, { shapes: "lower", split: [], stale: [] });
    for (const u of styleUrls(style))expect(u.startsWith(`${base}/`), u).toBe(true);
  });
});
