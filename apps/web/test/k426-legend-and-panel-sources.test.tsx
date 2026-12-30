// K-426 (decision 0484): the map legend's tick labels never touch, and a dashboard panel with
// several sources cites the newest on its line and lists the rest one a line.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { PanelSource } from "@/components/Dashboard";
import { MapLegend, SCALE_BAR_PX, TICK_GAP_PX, scaleTicks, tickBox } from "@/components/map/MapParts";
import type { Panel } from "@/lib/data/dashboards";
import { binLabels } from "@/lib/map/legend";
import type { Bin } from "@/lib/map/modes";

/** Bins from step edges: [a, b, c] gives a to b and b to c. */
const binsOf = (edges: number[]): Bin[] =>
  edges.slice(0, -1).map((lo, i) => ({ lo, hi: edges[i + 1]!, cls: `s${i + 1}` as Bin["cls"] }));
const two = (v: number) => v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const scaleOf = (edges: number[], format = two) => ({ steps: binLabels(binsOf(edges), format), format });

/** Every pair of neighboring labels is at least TICK_GAP_PX apart, by estimated box. */
function expectApart(edges: number[], format = two, width = SCALE_BAR_PX) {
  const ticks = scaleTicks(scaleOf(edges, format), width);
  const boxes = ticks.map((t, i) => tickBox(t, i, ticks.length, width));
  for (let i = 1; i < boxes.length; i++) {
    expect(boxes[i]![0] - boxes[i - 1]![1], `${ticks[i - 1]!.text} | ${ticks[i]!.text}`).toBeGreaterThanOrEqual(TICK_GAP_PX);
  }
  // The ends sit inside the bar.
  expect(boxes[0]![0]).toBeGreaterThanOrEqual(0);
  expect(boxes.at(-1)![1]).toBeLessThanOrEqual(width);
  return ticks;
}

describe("map legend ticks", () => {
  // Production, 2026-12-03: "Bill activity, Per seat" read "2.11  9.55  20.80  28.90149.08".
  const production = [2.11, 9.55, 20.8, 28.9, 149.08];

  it("writes the production ticks to a precision fitted to the range, apart on a 222 px bar", () => {
    const ticks = expectApart(production);
    expect(ticks.map((t) => t.text)).toEqual(["2.1", "9.6", "21", "29", "149"]);
    expect(ticks[0]!.kind).toBe("end");
    expect(ticks.at(-1)!.kind).toBe("end");
    const html = renderToStaticMarkup(<MapLegend title="Bill activity" sub="Per seat" scale={scaleOf(production)} />);
    expect(html).toMatch(/data-tick="end"[^>]*>2\.1</);
    expect(html).toMatch(/data-tick="end"[^>]*>149</);
    // The screen-reader list keeps every step's full range.
    expect(html).toContain("<li>Over 28.90 to 149.08</li>");
  });

  it("keeps two near-equal top ticks distinct, and drops an inner one that would still touch", () => {
    const near = [2.11, 9.55, 20.8, 148.9, 149.08];
    const ticks = expectApart(near);
    // 148.9 and 149.08 both round to 149, so they keep a place each; the inner one then has no room.
    expect(ticks.map((t) => t.text)).toEqual(["2.1", "9.6", "21", "149.1"]);
    const html = renderToStaticMarkup(<MapLegend title="Bill activity" scale={scaleOf(near)} />);
    expect(html).toContain("<li>Over 20.80 to 148.90</li>");
    expect(html).toContain("<li>Over 148.90 to 149.08</li>");
  });

  it("keeps labels apart for wide counts, shares, and ratios", () => {
    const count = (v: number) => Math.round(v).toLocaleString("en-US");
    expectApart([0, 1200, 4800, 9900, 12408], count);
    expectApart([90.5, 95.25, 97.75, 99.5, 99.75], (v) => `${v.toFixed(2)}%`);
    expectApart([0.31, 0.92, 1.05, 1.1, 3.47], (v) => `${v.toFixed(2)}×`);
    expectApart(production, two, 160);
  });

  it("never rounds a share to 100% when it is not", () => {
    const ticks = scaleTicks(scaleOf([80.25, 90.5, 95.25, 99.5, 99.75], (v) => `${v.toFixed(2)}%`));
    expect(ticks.at(-1)!.text).toBe("99.8%");
    expect(ticks.map((t) => t.text)).not.toContain("100%");
  });
});

describe("panel source lines", () => {
  const panel = (sources: { adapter: string; asOf: string }[]) =>
    ({
      sessionName: "2025–2026 Regular Session",
      sources,
      computedAt: new Date("2026-12-03T12:48:00Z"),
      timeZone: "America/Los_Angeles",
    }) as unknown as Panel;

  it("cites the span of all three sources on the line and lists all three inside the disclosure", () => {
    const html = renderToStaticMarkup(
      <PanelSource
        panel={panel([
          { adapter: "openstates", asOf: "2026-11-26T20:50:00Z" },
          { adapter: "openstates-people", asOf: "2026-12-03T12:14:00Z" },
          { adapter: "wa-wslws", asOf: "2026-12-03T00:11:00Z" },
        ])}
      />,
    );
    const line = html.match(/<p class="source" data-source="">(.*?)<\/p>/)?.[1] ?? "";
    expect(line).toMatch(/^2025–2026 Regular Session\. <span>As of .+ to .+, from 3 sources\. <\/span>Counted Dec 3, 2026, 4:48 AM PST\.$/);
    expect(html.match(/<p class="source"/g)).toHaveLength(1);
    expect(html).toContain("View all 3 sources");
    const items = html.match(/<li>.*?<\/li>/g) ?? [];
    expect(items).toHaveLength(3);
    expect(items[1]).toContain("Washington Legislative Web Services, as of Dec 2, 2026, 4:11 PM PST");
    expect(items[2]).toContain("as of Nov 26, 2026, 12:50 PM PST");
    expect(html).not.toContain("; ");
  });

  it("keeps one source on one line, with no list", () => {
    const html = renderToStaticMarkup(<PanelSource panel={panel([{ adapter: "wa-wslws", asOf: "2026-12-03T00:11:00Z" }])} />);
    expect(html).toBe(
      '<p class="source" data-source="">2025–2026 Regular Session. <span>As of Dec 2, 2026, 4:11 PM PST, from Washington Legislative Web Services. </span>Counted Dec 3, 2026, 4:48 AM PST.</p>',
    );
  });
});
