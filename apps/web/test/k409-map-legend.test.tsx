// K-409 (decision 0467): the map frame keeps one height whatever is open, the panel head keeps a
// long title clear of Close, and the legend is a titled key with a scale bar and a "No data" swatch.
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }) }));
import { KestrelMap } from "@/components/map/KestrelMap";
import { MapFrame, MapLegend, MapPanel, NO_DATA, panelCover, scaleTicks } from "@/components/map/MapParts";
import { WorkspaceMap } from "@/components/map/WorkspaceMap";
import { WorkspaceDistrictMap } from "@/components/map/WorkspaceDistrictMap";
import { binLabels } from "@/lib/map/legend";
import type { Bin } from "@/lib/map/modes";
import { MODES } from "@/lib/map/modes";
import { initialState } from "@/lib/map/state";

const css = readFileSync(new URL("../components/map/map.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
/** Every rule whose selector names `sel`, as [selector, body]. */
function rules(sel: string): [string, string][] {
  return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter((m) => m[1]!.includes(sel)).map((m) => [m[1]!.trim(), m[2]!]);
}
/** The frame element's opening tag in a render. */
const frameTag = (html: string) => html.match(/<div class="kmap-frame"[^>]*>/)?.[0] ?? "";

describe("the map frame keeps one height", () => {
  it("renders the same classes with the panel shut and open", () => {
    const shut = frameTag(renderToStaticMarkup(<MapFrame />));
    const open = frameTag(renderToStaticMarkup(<MapFrame panelOpen />));
    expect(shut).toContain('class="kmap-frame"');
    expect(open).toContain('class="kmap-frame"');
    expect(shut).not.toContain("data-panel-open");
    expect(open).toContain("data-panel-open");
  });

  it("draws a map that cannot load inside the same frame", () => {
    const html = renderToStaticMarkup(<MapFrame fallback={{ status: "nowebgl", words: "No map." }} />);
    expect(frameTag(html)).toContain('data-map-fallback="nowebgl"');
    expect(html).toContain('class="note kmap-fallback"');
    // Every map: the public map with no tiles, and both workspace maps.
    expect(frameTag(renderToStaticMarkup(<KestrelMap tilesUrl={null} initial={initialState({})} states={[]} />))).toContain(
      'data-map-fallback="notiles"',
    );
    expect(frameTag(renderToStaticMarkup(<WorkspaceMap tilesUrl={null} states={[]} />))).toContain('data-map-fallback="notiles"');
    expect(
      frameTag(renderToStaticMarkup(<WorkspaceDistrictMap tilesUrl={null} layer="lower" bbox={null} districts={[]} billsHref="" />)),
    ).toContain('data-map-fallback="notiles"');
  });

  it("fixes the frame's height in CSS and lets nothing open change it", () => {
    const [, frame] = rules(".kmap-frame").find(([s]) => s === ".kmap-frame")!;
    expect(frame).toMatch(/height: clamp\(360px, 62vh, 640px\)/);
    expect(frame).toMatch(/contain: strict/);
    // A rule on the open frame itself (not on what sits in it) must not size or move it.
    for (const [sel, body] of rules("[data-panel-open]")) {
      if (/\[data-panel-open\]\s*$/.test(sel)) expect(body).not.toMatch(/height|margin|padding|position|top|bottom/);
    }
    // The panel sits over the map, inside the frame.
    const [, panel] = rules(".kmap-panel").find(([s]) => s === ".kmap-panel")!;
    expect(panel).toMatch(/position: absolute/);
  });

  it("knows where the open panel covers the frame", () => {
    expect(panelCover(1000, 600, false)).toEqual({ left: 1000 - 340 - 12, top: 0 });
    expect(panelCover(360, 500, true)).toEqual({ left: 0, top: 500 - 310 });
  });
});

describe("the panel head keeps the title clear of Close", () => {
  const name = "Senate Legislative District 14, Upper Yakima and Kittitas Va";

  it("puts the title and the button in separate grid columns", () => {
    expect(name).toHaveLength(60);
    const html = renderToStaticMarkup(
      <MapPanel title={name} label="Details" onClose={() => undefined}>
        <p>Body</p>
      </MapPanel>,
    );
    const head = html.match(/<div class="kmap-panel-head">(.*?)<\/div>/)?.[1] ?? "";
    expect(head).toMatch(new RegExp(`^<h3 class="kmap-panel-title">${name}</h3><button[^>]*class="btn ghost sm kmap-close"[^>]*>Close</button>$`));
    const [, rule] = rules(".kmap-panel-head").find(([s]) => s === ".kmap-panel-head")!;
    expect(rule).toMatch(/display: grid/);
    expect(rule).toMatch(/grid-template-columns: minmax\(0, 1fr\) auto/);
    const gap = Number(rule.match(/column-gap: (\d+)px/)?.[1]);
    expect(gap).toBeGreaterThanOrEqual(8);
    // Long names wrap on their words, and Close is no longer laid over the title.
    expect(rules(".kmap-panel-title").map(([, b]) => b).join("")).toMatch(/overflow-wrap: break-word/);
    expect(rules(".kmap-close").map(([, b]) => b).join("")).not.toMatch(/position: absolute/);
  });
});

describe("the legend is a titled key", () => {
  const bins: Bin[] = [
    { lo: 0, hi: 25, cls: "s1" },
    { lo: 25, hi: 50, cls: "s2" },
    { lo: 50, hi: 75, cls: "s3" },
    { lo: 75, hi: 100, cls: "s4" },
  ];
  const fmt = (v: number) => `${v}%`;

  it("renders a title, the scale's steps and labels, and a No data swatch", () => {
    const html = renderToStaticMarkup(
      <MapLegend
        title="Party unity"
        scale={{ steps: binLabels(bins, fmt), format: fmt }}
        keys={[{ key: "none", swatch: "tile-empty", label: NO_DATA, noData: true }]}
      />,
    );
    expect(html).toContain('<p class="kmap-legend-title">Party unity</p>');
    for (const c of ["s1", "s2", "s3", "s4"]) expect(html).toContain(`class="kmap-step map-${c}"`);
    // Ticks at both ends and the middle, under one bar.
    expect(html).toMatch(/data-tick="end"[^>]*>0%</);
    expect(html).toMatch(/data-tick="mid"[^>]*>50%</);
    expect(html).toMatch(/data-tick="end"[^>]*>100%</);
    // Each step's full range, for screen readers.
    expect(html).toContain("<li>Over 25% to 50%</li>");
    expect(html).toMatch(/<li class="legend-item" data-no-data=""><i class="swatch tile-empty" aria-hidden="true"><\/i><span>No data<\/span><\/li>/);
  });

  it("labels one value once, in the middle", () => {
    expect(scaleTicks({ steps: binLabels([{ lo: 0.5, hi: 0.5, cls: "s4" }], String), format: String })).toEqual([
      { at: 50, text: "0.5", kind: "mid" },
    ]);
  });

  it("titles the dashboards map with its mode and gives it a No data swatch", () => {
    const html = renderToStaticMarkup(<KestrelMap tilesUrl="https://tiles.example/" initial={initialState({})} states={[]} />);
    const mode = initialState({}).mode;
    expect(html).toContain(`<p class="kmap-legend-title">${MODES[mode].label}`);
    expect(html).toContain("data-no-data");
  });

  it("titles the workspace maps with their measure", () => {
    const ws = renderToStaticMarkup(<WorkspaceMap tilesUrl="https://tiles.example/" states={[]} />);
    expect(ws).toContain('class="kmap-legend-title"');
    expect(ws).toContain("data-no-data");
    const wd = renderToStaticMarkup(<WorkspaceDistrictMap tilesUrl="https://tiles.example/" layer="lower" bbox={null} districts={[]} billsHref="" />);
    expect(wd).toContain('class="kmap-legend-title"');
    expect(wd).toContain("data-no-data");
  });

  it("styles the scale as one outlined bar with category swatches in one column", () => {
    const bar = rules(".kmap-scale-bar").map(([, b]) => b).join("");
    expect(bar).toMatch(/grid-auto-flow: column/);
    expect(bar).toMatch(/border: 1px solid var\(--map-line\)/);
    const item = rules(".kmap-keys .legend-item").map(([, b]) => b).join("");
    expect(item).toMatch(/grid-template-columns: 14px minmax\(0, 1fr\)/);
    // One width in every mode, so the key never jumps.
    const [, legend] = rules(".kmap-legend").find(([s]) => s === ".kmap-legend")!;
    expect(legend).toMatch(/width: 248px/);
  });
});
