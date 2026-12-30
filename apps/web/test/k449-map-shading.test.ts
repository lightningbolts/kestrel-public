// K-449 (decision 0505): every state and district with a figure is shaded, however few bills are
// behind it; the 20-bill rule reads the bills behind the whole map. Pace and the enactment rate
// step by quantiles, so one step no longer holds nearly every district.
import { describe, expect, it } from "vitest";
import {
  MIN_BILLS,
  districtValue,
  layerUnderMinimum,
  paceSnap,
  shadeDistricts,
  zeroOrQuantileBins,
  type DistrictDatum,
  type LayerData,
} from "@/lib/map/modes";

function district(id: string, figures: Record<string, [number, number]>): DistrictDatum {
  return {
    id,
    figures: Object.fromEntries(Object.entries(figures).map(([m, [value, bills]]) => [m, { id: `${id}-${m}`, value, bills }])),
  } as unknown as DistrictDatum;
}

function layer(districts: DistrictDatum[], maps: Partial<LayerData["maps"][number]>[] = []): LayerData {
  return { districts, maps } as unknown as LayerData;
}

describe("K-449 district shading", () => {
  it("shades a district with fewer than 20 bills behind its figure", () => {
    const d = district("nd-1", { sponsored: [18, 18], median_days: [41, 2], enactment_rate: [50, 4] });
    expect(districtValue(d, "sponsored")).toBe(18);
    expect(districtValue(d, "median_days")).toBe(41);
    expect(districtValue(d, "enactment_rate")).toBe(50);
    expect(districtValue(district("x", {}), "sponsored")).toBeNull();
  });

  it("leaves a whole layer blank only when fewer than 20 bills stand behind it", () => {
    const few = layer([district("a", { median_days: [10, 3] }), district("b", { median_days: [20, 4] })]);
    expect(layerUnderMinimum(few, "median_days")).toBe(true);
    expect(shadeDistricts(few, "velocity", "unity").shades.every((x) => x.key === null)).toBe(true);
    const many = layer(Array.from({ length: MIN_BILLS }, (_, i) => district(`d${i}`, { median_days: [i, 1] })));
    expect(layerUnderMinimum(many, "median_days")).toBe(false);
    expect(shadeDistricts(many, "velocity", "unity").shades.every((x) => x.key !== null)).toBe(true);
    // The shape score counts no bills.
    expect(layerUnderMinimum(layer([district("a", { polsby_popper: [0.3, 0] })]), "polsby_popper")).toBe(false);
  });

  it("steps pace by quantiles, keeping 0 in its own step when a quarter or more are 0", () => {
    const values = [0, 0, 0, 0, 0.3, 0.5, 0.8, 1.2, 2.5, 7, 15, 29];
    const bins = zeroOrQuantileBins(values, paceSnap);
    expect(bins[0]).toEqual({ lo: 0, hi: 0, cls: "s1" });
    expect(bins.map((b) => b.cls)).toEqual(["s1", "s2", "s3", "s4"]);
    // No step holds more than half of the active values.
    const counts = bins.slice(1).map((b, i) => values.filter((v) => v > (i === 0 ? 0 : bins[i]!.hi) && v <= b.hi).length);
    for (const n of counts) expect(n).toBeLessThanOrEqual(4);
  });

  it("steps the enactment rate by quantiles, not equal steps up to the largest", () => {
    const values = [1, 2, 2, 3, 3, 4, 5, 6, 8, 10, 12, 95];
    const bins = zeroOrQuantileBins(values, (v) => Math.round(v));
    expect(bins).toHaveLength(4);
    expect(bins[0]!.hi).toBeLessThan(10);
    expect(bins.at(-1)!.hi).toBe(95);
  });

  it("puts every value 0 in one step", () => {
    expect(zeroOrQuantileBins([0, 0, 0], paceSnap)).toEqual([{ lo: 0, hi: 0, cls: "s1" }]);
    expect(zeroOrQuantileBins([], paceSnap)).toEqual([]);
  });
});
