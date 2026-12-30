// K-87 (UI test 2026-11-25, D-05): continuous legend steps do not read as sharing an edge.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { binLabels } from "@/lib/map/legend";
import { binOf, modeBins, quartileBins, rangeBins } from "@/lib/map/modes";

describe("continuous legend steps do not share an edge (D-05)", () => {
  const f = (v: number) => String(Math.round(v * 10) / 10);
  it("says 'Over' on every step after the first that starts at the last one's edge", () => {
    const bins = modeBins(32, false);
    expect(binLabels(bins, f).map((x) => x.label)).toEqual(["0 to 8", "Over 8 to 16", "Over 16 to 24", "Over 24 to 32"]);
    // A value on an edge is in the lower step, as the label says.
    expect(binOf(8, bins)?.cls).toBe("s1");
    expect(binOf(8.01, bins)?.cls).toBe("s2");
    const shape = rangeBins(0.04, 0.78);
    const two = (v: number) => v.toFixed(2);
    expect(binLabels(shape, two).map((x) => x.label)).toEqual(["0.04 to 0.23", "Over 0.23 to 0.41", "Over 0.41 to 0.59", "Over 0.59 to 0.78"]);
  });

  it("snaps inner cutoffs to the legend's precision, so a score lands in the step its label names", () => {
    // Shape scores 0.040 to 0.781: the exact first cutoff is 0.22525, which the legend prints as 0.23.
    const two = (v: number) => v.toFixed(2);
    const exact = rangeBins(0.04, 0.781);
    expect(binOf(0.23, exact)?.cls).toBe("s2");
    const shape = rangeBins(0.04, 0.781, 2);
    expect(shape.map((b) => b.hi)).toEqual([0.23, 0.41, 0.6, 0.781]);
    expect(binLabels(shape, two)[1]!.label).toBe("Over 0.23 to 0.41");
    expect(binOf(0.23, shape)?.cls).toBe("s1");
    expect(binOf(0.231, shape)?.cls).toBe("s2");
    // Unity in whole percents.
    expect(rangeBins(41.2, 97.6, 0).map((b) => b.hi)).toEqual([55, 69, 84, 97.6]);
    // Too narrow to snap without two cutoffs meeting: the exact cutoffs stay.
    expect(rangeBins(0.501, 0.509, 2).map((b) => b.hi)).toEqual(rangeBins(0.501, 0.509).map((b) => b.hi));
  });

  it("whole counts keep their own words, and a step that rounds to one value names it once", () => {
    expect(binLabels(modeBins(100, true), f).map((x) => x.label)).toEqual(["0 to 25", "26 to 50", "51 to 75", "76 to 100"]);
    expect(binLabels(quartileBins([300, 500, 800, 1200, 1500, 2000, 2600, 3700, 12857]), f).map((x) => x.label)).toEqual([
      "0 to 800",
      "801 to 1500",
      "1501 to 2600",
      "2601 to 12857",
    ]);
    expect(binLabels(rangeBins(0.5, 0.5), f).map((x) => x.label)).toEqual(["0.5"]);
    expect(binLabels(modeBins(0.2, false), (v) => v.toFixed(0)).map((x) => x.label)).toEqual(["0", "0", "0", "0"]);
  });

  it("the map legend writes its steps through binLabels", () => {
    const src = readFileSync(new URL("../components/map/KestrelMap.tsx", import.meta.url), "utf8");
    expect(src).toContain("binLabels(shading.bins, fmt)");
    expect(src).not.toContain("function binLabel(");
  });
});
