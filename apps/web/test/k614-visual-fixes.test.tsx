// K-614 (decision 0640): the owner's 2026-12-07 review of the bill, workspace bill, home, people and
// bill list pages. Each block pins one fix.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { BillCodeChanges, groupCodeChanges } from "@/components/BillCodeChanges";
import { centerLabelAngle, edgeLabelSide } from "@/components/BillGraph";
import { Timeline, laneName } from "@/components/Timeline";
import type { Action } from "@/lib/data/bills";

const read = (p: string) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const us = (cite: string, kind = "amends") => ({ cite, kind, path: `/law/us/${encodeURIComponent(cite)}` });

describe("code sections a bill changes", () => {
  it("lists cites in code order, numbers compared as numbers", () => {
    const rows = groupCodeChanges([us("29 U.S.C. 1001"), us("10 U.S.C. 1144"), us("5 U.S.C. 8421a"), us("5 U.S.C. 8421"), us("5 U.S.C. 8414")])[0]!.rows;
    expect(rows.map((r) => r.cite)).toEqual(["5 U.S.C. 8414", "5 U.S.C. 8421", "5 U.S.C. 8421a", "10 U.S.C. 1144", "29 U.S.C. 1001"]);
  });

  it("draws the list on the page's own band, not in a white card", () => {
    const html = renderToStaticMarkup(<BillCodeChanges abbr="us" changes={[us("5 U.S.C. 8414")]} sources={[]} timeZone="America/New_York" />);
    expect(html).toContain('class="law-changes"');
    expect(html).not.toMatch(/class="(?:[^"]* )?box(?: [^"]*)?"/);
  });
});

describe("connections graph labels", () => {
  it("sets an edge's label beside its line, never on it", () => {
    const vertical = edgeLabelSide({ x: 0, y: 0 }, { x: 0, y: -200 });
    expect(vertical.anchor).toBe("start");
    expect(vertical.dx).toBeGreaterThan(5);
    const level = edgeLabelSide({ x: 0, y: 0 }, { x: 200, y: 0 });
    expect(level.anchor).toBe("middle");
    expect(level.dy).toBeLessThan(-5);
  });

  it("puts the center's label in the widest gap between its edges", () => {
    // One bill straight up, two below to each side: the label must not sit above the center.
    const positions = new Map([
      ["c", { x: 0, y: 0 }],
      ["up", { x: 0, y: -200 }],
      ["dl", { x: -170, y: 100 }],
      ["dr", { x: 170, y: 100 }],
    ]);
    const edges = [
      { from: "c", to: "up" },
      { from: "c", to: "dl" },
      { from: "dr", to: "c" },
    ];
    const angle = centerLabelAngle({ x: 0, y: 0 }, edges, positions, "c")!;
    const edgeAngles = [-Math.PI / 2, Math.atan2(100, -170), Math.atan2(100, 170)];
    for (const e of edgeAngles) {
      const d = Math.abs(Math.atan2(Math.sin(angle - e), Math.cos(angle - e)));
      expect(d).toBeGreaterThan(Math.PI / 6);
    }
    expect(centerLabelAngle({ x: 0, y: 0 }, [], positions, "c")).toBeNull();
  });

  it("draws label halos in the band's own color", () => {
    const bills = read("app/styles/bills.css");
    expect(bills).toMatch(/\.bill-graph-label \{[^}]*stroke: var\(--graph-halo, var\(--bg\)\)/);
    expect(bills).toMatch(/\.bill-graph-edge-label \{[^}]*stroke: var\(--graph-halo, var\(--bg\)\)/);
    const globals = read("app/globals.css");
    expect(globals).toContain(".bands > * { --graph-halo: var(--bg); }");
    expect(globals).toMatch(/\.bands > :nth-child\(even\) \{[^}]*--graph-halo: var\(--raised\)/);
  });
});

describe("bill timeline", () => {
  const act = (id: string, actedOn: string, chamberId: string | null, description: string): Action => ({
    id,
    actedOn,
    chamberId,
    actor: "legislature",
    description,
  });
  const chambers = [
    { id: "H", kind: "lower", name: "House of Representatives", seats: 435 },
    { id: "S", kind: "upper", name: "Senate", seats: 100 },
  ];

  it("centers a one-day bill's actions under one date instead of a day-to-same-day axis", () => {
    const actions = ["Introduced", "Referred", "Referred", "Referred"].map((d, i) => act(`a${i}`, "2026-12-04", "H", d));
    const html = renderToStaticMarkup(
      <Timeline actions={actions} stages={[{ from: "introduced", to: "in_committee", occurredOn: "2026-12-04" }]} chambers={chambers} originChamberId="H" abbr="us" />,
    );
    expect(html.match(/Dec 4, 2026<\/span>/g)).toHaveLength(1);
    expect(html).toContain('class="btl-month at" style="left:50.000%"');
    expect(html).toContain('class="btl-dot many" style="left:50.000%"');
  });

  it("keeps the first and last dots off the frame's edges", () => {
    const actions = [act("a", "2025-01-01", "H", "Introduced"), act("b", "2025-03-01", "S", "Passed")];
    const html = renderToStaticMarkup(<Timeline actions={actions} stages={[]} chambers={chambers} originChamberId="H" abbr="wa" />);
    const lefts = [...html.matchAll(/class="btl-dot" style="left:([0-9.]+)%"/g)].map((m) => Number(m[1]));
    expect(Math.min(...lefts)).toBeGreaterThan(2);
    expect(Math.max(...lefts)).toBeLessThan(98);
  });

  it("names the House lane in one word and draws no white card", () => {
    expect(laneName("House of Representatives")).toBe("House");
    expect(laneName("House of Delegates")).toBe("House");
    expect(laneName("Assembly")).toBe("Assembly");
    const html = renderToStaticMarkup(<Timeline actions={[act("a", "2025-01-01", "H", "x")]} stages={[]} chambers={chambers} originChamberId="H" abbr="us" />);
    expect(html).toContain('<div class="btl-name">House</div>');
    expect(html).not.toMatch(/<figure class="(?:[^"]* )?box(?: [^"]*)?"/);
    expect(renderToStaticMarkup(<Timeline actions={[]} stages={[]} chambers={chambers} originChamberId="H" abbr="us" />)).toBe(
      '<p class="empty">No actions recorded yet.</p>',
    );
  });
});

describe("home featured vote", () => {
  it("tops-aligns the band and stacks the arc over its key", () => {
    const css = read("app/styles/home.css");
    expect(css).toMatch(/\.featured-vote \{[^}]*align-items: start/);
    expect(css).toContain(".home-vote .seat-chart { grid-template-columns: minmax(0, 1fr);");
    expect(css).toContain(".home-vote .seat-svg { width: 100%; }");
  });
});

describe("people directory", () => {
  it("shows the chamber's makeup above the directory", () => {
    const page = read("app/(public)/people/(index)/page.tsx");
    expect(page.indexOf("<Makeup")).toBeGreaterThan(0);
    expect(page.indexOf("<Makeup")).toBeLessThan(page.indexOf("<PeopleFilterPanel"));
  });
});

describe("source line under a pager", () => {
  it("keeps one height for one source or several", () => {
    expect(read("app/globals.css")).toContain("main .pager + .source { display: flex; align-items: center; min-height: 28px; }");
    expect(read("app/styles/workspace.css")).toContain(".ws-area .pager + .source { display: flex; align-items: center; min-height: 28px; }");
  });
});
