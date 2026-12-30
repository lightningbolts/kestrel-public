// K-225: district counts step by quartiles, as scores do, so a few districts with many bills no
// longer leave the rest in the lightest step. docs/decisions/0307-district-count-quartiles.md
import { describe, expect, it } from "vitest";
import { DISTRICT_MEASURES, shadeDistricts, type DistrictDatum, type LayerData, type MapDatum } from "@/lib/map/modes";

const map: MapDatum = {
  key: "m",
  name: "m",
  abbr: "wa",
  chamberId: "wa-lower",
  sponsoredBills: 400,
  bills: Object.fromEntries(DISTRICT_MEASURES.map((x) => [x, 400])),
  computedAt: null,
  sources: [],
  sessions: { votes: null, bills: null },
  reasons: {},
};

const layer = (values: number[]): LayerData => ({
  maps: [map],
  districts: values.map(
    (value, i): DistrictDatum => ({
      id: `m-${i}`,
      map: "m",
      code: String(i + 1),
      name: `District ${i + 1}`,
      party: "dem",
      members: [],
      figures: { sponsored: { id: `s${i}`, value, bills: value } },
    }),
  ),
});

describe("K-225 district counts use quartile steps", () => {
  // Bills sponsored as production holds them: most districts near the median, two far above.
  const values = [3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 16, 90, 120];

  it("puts about a quarter of the districts in each step", () => {
    const { shades, bins } = shadeDistricts(layer(values), "bills", "unity");
    expect(bins).toEqual([
      { lo: 0, hi: 6, cls: "s1" },
      { lo: 7, hi: 9, cls: "s2" },
      { lo: 10, hi: 14, cls: "s3" },
      { lo: 15, hi: 120, cls: "s4" },
    ]);
    const per = (cls: string) => shades.filter((s) => s.key === cls).length;
    expect([per("s1"), per("s2"), per("s3"), per("s4")]).toEqual([4, 3, 4, 3]);
  });

  it("no longer leaves the districts under the outliers in one step", () => {
    const { shades } = shadeDistricts(layer(values), "bills", "unity");
    // Equal steps to 120 would put every district from 3 to 16 in s1.
    expect(new Set(shades.slice(0, 12).map((s) => s.key)).size).toBeGreaterThan(1);
  });

  it("keeps one step holding 0 when every district is 0", () => {
    const { bins } = shadeDistricts(layer([0, 0, 0]), "bills", "unity");
    expect(bins).toEqual([{ lo: 0, hi: 0, cls: "s1" }]);
  });
});
