// K-475 (decision 0527): the dashboards map's control row is one aligned toolbar in three groups
// (what to map | how to measure | view actions), every control one height; and the details panel
// never covers the map's zoom buttons, on a desktop or a phone.
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {}, replace: () => {} }) }));
import { KestrelMap } from "@/components/map/KestrelMap";
import { ZOOM_CLEAR, panelCover, zoomBox } from "@/components/map/MapParts";
import { initialState } from "@/lib/map/state";

const css = readFileSync(new URL("../components/map/map.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
/** Every rule whose selector names `sel`, as [selector, body], outside or inside a media query. */
function rules(sel: string): [string, string][] {
  return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter((m) => m[1]!.includes(sel)).map((m) => [m[1]!.trim(), m[2]!]);
}
const body = (sel: string) => rules(sel).find(([s]) => s === sel)?.[1] ?? "";

/** The toolbar's markup: from its opening tag to the line of words under it. */
function toolbar(html: string): string {
  const start = html.indexOf('class="kmap-controls"');
  return html.slice(start, html.indexOf("kmap-words", start));
}
/** The toolbar groups in order, each as [name, markup]. */
function groups(bar: string): [string, string][] {
  const at = [...bar.matchAll(/data-tb="(\w+)"/g)].map((m) => ({ name: m[1]!, i: m.index! }));
  return at.map((g, k) => [g.name, bar.slice(g.i, at[k + 1]?.i ?? bar.length)]);
}

const render = (sp: Record<string, string> = {}) =>
  renderToStaticMarkup(
    <KestrelMap
      tilesUrl="https://tiles.example/"
      initial={initialState(sp)}
      states={[]}
      billTypes={[
        { value: "all", label: "All" },
        { value: "bills", label: "Bills" },
      ]}
    />,
  );

describe("K-475 the map's toolbar", () => {
  it("is one row of three groups: what to map, how to measure, view actions", () => {
    for (const view of ["states", "districts"]) {
      const bar = toolbar(render({ view }));
      expect(bar).toContain('role="toolbar"');
      expect(groups(bar).map(([n]) => n)).toEqual(["what", "measure", "view"]);
    }
  });

  it("puts each control in its group", () => {
    const g = Object.fromEntries(groups(toolbar(render())));
    // What to map: the view, the mode (or the district layer), and the bill type.
    expect(g.what).toContain('aria-label="Map view"');
    expect(g.what).toMatch(/name="mode"/);
    expect(g.what).toMatch(/name="layer"/);
    expect(g.what).toMatch(/name="type"/);
    // How to measure: Count or Per seat, the chamber, and the district figure and its range.
    expect(g.measure).toContain('aria-label="Scale"');
    expect(g.measure).toMatch(/name="chamber"/);
    expect(g.measure).toMatch(/name="overlay"/);
    expect(g.measure).toMatch(/name="score"/);
    expect(g.measure).not.toMatch(/name="(mode|type|layer)"/);
    // View actions: the outline and full-screen buttons, and nothing else.
    expect(g.view).toContain("Hide borders");
    expect(g.view).toContain("Full screen");
    expect(g.view).not.toMatch(/<select|aria-label="Scale"/);
  });

  it("draws every button at the control height, not the small one", () => {
    const g = Object.fromEntries(groups(toolbar(render())));
    const buttons = [...g.view!.matchAll(/<button[^>]*class="([^"]*)"/g)].map((m) => m[1]);
    expect(buttons).toHaveLength(2);
    for (const c of buttons) {
      expect(c).toContain("btn");
      expect(c!.split(" ")).not.toContain("sm");
    }
  });

  it("lays the groups out in fixed rows by the map's width, every control one height", () => {
    const bar = body(".kmap-controls");
    expect(bar).toMatch(/display: grid/);
    expect(bar).toMatch(/align-items: center/);
    // One group to a row when narrow; what to map and the view actions over how to measure on a
    // laptop; all three in one row when they fit. The map's own width decides (a container query).
    expect(bar).toMatch(/grid-template-areas: "what" "measure" "view"/);
    expect(css).toMatch(/container: kmap \/ inline-size/);
    expect(css).toMatch(/@container kmap \(min-width: \d+px\) \{\s*\.kmap-controls \{[^}]*grid-template-areas: "what view" "measure measure"/);
    expect(css).toMatch(/grid-template-areas: "what measure view"/);
    const group = body(".kmap-tb");
    expect(group).toMatch(/display: flex/);
    expect(group).toMatch(/align-items: center/);
    expect(rules(".kmap-tb >").map(([, b]) => b).join("")).toMatch(/var\(--control-h\)/);
    expect(body(".kmap-tb .btn")).toMatch(/height: var\(--control-h\)/);
    // The old two-row menu grid, where the bill type fell under the mode, is gone.
    expect(css).not.toMatch(/\.kmap-menus/);
  });

  it("stacks the two views' controls in one cell, so switching views never moves the frame", () => {
    const bar = toolbar(render());
    // Each stack holds the states control and the districts control in the same grid cell.
    expect(bar.match(/class="kmap-stack"/g)?.length).toBeGreaterThanOrEqual(2);
    expect(body(".kmap-stack")).toMatch(/display: (inline-)?grid/);
    expect(body(".kmap-stack > *")).toMatch(/grid-area: 1 \/ 1/);
  });

  it("keeps a district map page's toolbar to its own controls", () => {
    const html = renderToStaticMarkup(
      <KestrelMap
        tilesUrl="https://tiles.example/"
        initial={initialState({})}
        district={{
          key: "wa-lower",
          name: "Washington, House",
          chamberId: "wa-lower",
          layer: "lower",
          bbox: [],
          data: { maps: [], districts: [] } as never,
        }}
      />,
    );
    const g = Object.fromEntries(groups(toolbar(html)));
    expect(g.what ?? "").not.toContain('aria-label="Map view"');
    expect(g.measure).toMatch(/name="overlay"/);
    expect(g.view).toContain("Full screen");
  });
});

describe("K-475 the details panel never covers the zoom buttons", () => {
  const overlaps = (a: { left: number; top: number; right: number; bottom: number }, b: typeof a) =>
    a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

  it("leaves the zoom buttons clear at every frame size", () => {
    for (const w of [320, 343, 375, 414, 600, 641, 700, 768, 900, 1024, 1280, 1600]) {
      for (const h of [300, 320, 360, 420, 503, 640, 900]) {
        const phone = w <= 640;
        const c = panelCover(w, h, phone);
        const panel = { left: c.left, top: c.top, right: phone ? w : w - 12, bottom: phone ? h : h - 32 };
        expect(overlaps(panel, zoomBox(w, phone)), `${w}x${h}`).toBe(false);
      }
    }
  });

  it("sizes the panel in CSS to the same clear space", () => {
    expect(ZOOM_CLEAR.x).toBeGreaterThan(0);
    // The side column leaves the zoom column clear, and the phone sheet stops under the buttons.
    expect(body(".kmap-panel")).toMatch(/width: min\(340px, calc\(100% - var\(--kmap-zoom-x\)\)\)/);
    const phone = rules(".kmap-panel").filter(([s]) => s === ".kmap-panel").map(([, b]) => b).join("");
    expect(phone).toMatch(/max-height: min\(62%, calc\(100% - var\(--kmap-zoom-y\)\)\)/);
    expect(css).toMatch(/--kmap-zoom-x: \d+px/);
    expect(css).toMatch(/--kmap-zoom-y: \d+px/);
  });

  it("uses the redesign's panel padding and radius, and a head centered on Close", () => {
    const panel = body(".kmap-panel");
    expect(panel).toMatch(/padding: var\(--space-4\) var\(--space-5\)/);
    expect(body(".kmap-legend, .kmap-panel, .kmap-tip")).toMatch(/border-radius: 14px/);
    const head = body(".kmap-panel-head");
    expect(head).toMatch(/align-items: center/);
    // The title no longer carries a computed top padding to line up with the button.
    expect(body(".kmap-panel-title")).not.toMatch(/padding-top/);
  });
});
