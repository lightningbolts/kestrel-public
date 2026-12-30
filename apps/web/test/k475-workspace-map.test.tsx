// K-475 (decision 0527): the workspace Insights maps match the public dashboards map feature for
// feature. They run on the same engine (components/map/engine.ts), with the same toolbar, outline
// switch, full screen, hover note, details panel, legend, and (for the states map) time slider; a
// click opens the panel instead of leaving the page, and every number in it links to its bills.
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {}, replace: () => {} }) }));
import { WorkspaceMap, wsInSpan, wsSeries, type WsMapState } from "@/components/map/WorkspaceMap";
import { WorkspaceDistrictMap } from "@/components/map/WorkspaceDistrictMap";
import { figureHref } from "@/lib/data/insights";

const src = (f: string) => readFileSync(new URL(`../components/map/${f}`, import.meta.url), "utf8");

const states: WsMapState[] = [
  { abbr: "wa", name: "Washington", tracked: 3, moved: 1, href: "/w/x/insights/bills?panel=state&state=wa", movedHref: "/w/x/insights/bills?panel=state&state=wa&moved=1", introduced: ["2026-01-12", "2026-02-03", "2026-11-20"] },
  { abbr: "or", name: "Oregon", tracked: 1, moved: 0, href: "/w/x/insights/bills?panel=state&state=or", movedHref: "/w/x/insights/bills?panel=state&state=or&moved=1", introduced: ["2025-03-03"] },
];

function groups(html: string): string[] {
  const bar = html.slice(html.indexOf('class="kmap-controls"'), html.indexOf("kmap-words"));
  return [...bar.matchAll(/data-tb="(\w+)"/g)].map((m) => m[1]!);
}

describe("K-475 one engine for every map", () => {
  it("makes every map through createMap, and only there", () => {
    for (const f of ["KestrelMap.tsx", "WorkspaceDistrictMap.tsx"]) {
      expect(src(f), f).toMatch(/createMap\(/);
      expect(src(f), f).not.toMatch(/new maplibre\.Map/);
      expect(src(f), f).toMatch(/useFullScreen\(/);
      expect(src(f), f).toMatch(/placeTip\(/);
    }
    // K-594: the workspace states map is the public map itself, so it has the panel, the engine,
    // and every control by construction rather than a second copy.
    expect(src("WorkspaceMap.tsx")).toMatch(/<KestrelMap/);
    expect(src("WorkspaceMap.tsx")).not.toMatch(/new maplibre\.Map/);
    // A click opens the details panel; it never sends the reader off the map.
    for (const f of ["KestrelMap.tsx", "WorkspaceDistrictMap.tsx"]) {
      expect(src(f), f).not.toMatch(/router\.push/);
      expect(src(f), f).toMatch(/<MapPanel/);
    }
  });
});

describe("K-475 the workspace states map", () => {
  const html = renderToStaticMarkup(<WorkspaceMap tilesUrl="https://tiles.example/" states={states} today="2026-11-20" />);

  it("has the public map's toolbar, outline switch, and full screen", () => {
    expect(html).toContain('role="toolbar"');
    // K-594: the measure group joins what to map and the view actions, as on the public map.
    expect(groups(html)).toEqual(["what", "measure", "view"]);
    expect(html).toContain("Hide borders");
    expect(html).toContain("Full screen");
  });

  it("has the time slider and the pointer's hover note", () => {
    expect(html).toMatch(/class="kmap-range"/);
    expect(html).toContain('aria-label="From"');
    expect(html).toContain('aria-label="To"');
    expect(html).toMatch(/class="kmap-tip" hidden=""/);
  });

  it("counts the tracked bills introduced in a span, and links them", () => {
    const s = wsSeries(states, "2026-11-20");
    expect(s.weeks).toBe(104);
    expect(s.states.wa!.i.reduce((a, b) => a + b, 0)).toBe(3);
    const [wa, or] = wsInSpan(states, { from: "2026-01-01", to: "2026-06-30" });
    expect(wa!.tracked).toBe(2);
    expect(or!.tracked).toBe(0);
    expect(wa!.href).toBe("/w/x/insights/bills?panel=state&state=wa&from=2026-01-01&to=2026-06-30");
  });

  it("carries the span to the bills page", () => {
    expect(figureHref("x", { panel: "state", state: "wa", from: "2026-01-01", to: "2026-06-30" })).toBe(
      "/w/x/insights/bills?panel=state&state=wa&from=2026-01-01&to=2026-06-30",
    );
    expect(figureHref("x", { panel: "state", state: "wa", from: "2026-01-01" })).not.toContain("from=");
  });
});

describe("K-475 the workspace district map", () => {
  it("has the public map's toolbar, outline switch, full screen, and hover note", () => {
    const html = renderToStaticMarkup(
      <WorkspaceDistrictMap tilesUrl="https://tiles.example/" layer="lower" bbox={null} districts={[]} billsHref="" />,
    );
    expect(html).toContain('role="toolbar"');
    expect(groups(html)).toEqual(["what", "view"]);
    expect(html).toContain("Hide borders");
    expect(html).toContain("Full screen");
    expect(html).toMatch(/class="kmap-tip" hidden=""/);
  });
});
