// K-431 (decision 0489): the home map's "Bills with an action in the last seven days" legend steps
// by quartiles of the active legislatures only. Checked: production's December spread gives four
// shaded steps, each holding a state, none wider than about 20x but the open top one, with 0 left
// unshaded under the idle note; all zeros give no steps and the note; a few active states give no
// more steps than distinct values; every value's step holds it by the printed edges; a district
// count with many zeros keeps 0 as one step and splits the rest in three.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { OtherLegislatures, tileShades } from "@/components/OtherLegislatures";
import type { Legislature } from "@/lib/data/dashboards";
import { formatCount } from "@/lib/format";
import { activeBins, binOf, shadeDistricts, DISTRICT_MEASURES, type Bin, type DistrictDatum, type LayerData } from "@/lib/map/modes";

// acted_7d across 52 legislatures, production 2026-12-03 (approximate): 33 idle, 19 active.
const ACTIVE = [1, 1, 2, 2, 3, 4, 5, 5, 8, 11, 14, 19, 27, 40, 66, 120, 210, 380, 1534];
const DECEMBER = [...Array<number>(33).fill(0), ...ACTIVE];

const legislature = (abbr: string, acted: number): Legislature => ({
  abbr,
  reasons: {},
  name: `State ${abbr.toUpperCase()}`,
  title: "Legislature",
  kind: "state",
  sessionName: "2025-2026",
  computedAt: new Date("2026-12-02T15:00:00Z"),
  sources: [{ adapter: `${abbr}-feed`, asOf: "2026-12-03T10:00:00Z" }] as never,
  timeZone: "America/New_York",
  notCurrent: [],
  figures: {
    introduced: { id: `${abbr}-i`, value: 500, bills: 500 },
    acted_7d: { id: `${abbr}-a`, value: acted, bills: acted },
  } as never,
  chambers: [],
  makeup: null,
  representation: {},
  senators: [],
});
// Two-letter keys that never repeat, so every value gets its own legislature.
const states = (values: number[]) => values.map((v, i) => legislature(`${String.fromCharCode(97 + Math.floor(i / 26))}${String.fromCharCode(97 + (i % 26))}`, v));

// The step a value falls in, read from the edges the legend prints (whole numbers, "lo to hi").
const printedStep = (v: number, bins: Bin[]) => bins.find((b) => v >= b.lo && v <= b.hi)?.cls ?? null;
const labels = (html: string) =>
  [.../<div class="tile-legend">[\s\S]*?<\/div>/.exec(html)![0].matchAll(/<li>[\s\S]*?<\/i>([^<]*)<\/li>/g)].map((m) => m[1]!);

describe("K-431 activity legend steps", () => {
  it("gives production's December spread four shaded steps, each holding a state", () => {
    const bins = activeBins(DECEMBER);
    expect(bins.map((b) => b.cls)).toEqual(["s1", "s2", "s3", "s4"]);
    expect(bins.map((b) => [b.lo, b.hi])).toEqual([
      [1, 3],
      [4, 11],
      [12, 66],
      [67, 1534],
    ]);
    for (const b of bins) expect(ACTIVE.some((v) => binOf(v, bins) === b)).toBe(true);
    // No step but the open top one spans more than about 20x.
    for (const b of bins.slice(0, -1)) expect(b.hi / b.lo).toBeLessThanOrEqual(20);
    expect(bins.every((b) => Number.isInteger(b.lo) && Number.isInteger(b.hi))).toBe(true);
  });

  it("leaves idle states unshaded on the tile map and says so under the legend", () => {
    const all = states(DECEMBER);
    const { bins, shade, idle } = tileShades(all, "acted_7d");
    expect(all.filter((l) => shade(l) === null)).toHaveLength(33);
    expect(idle).toBe("33 unshaded states recorded no bill actions in the last seven days; the stored count is zero, not missing.");
    const html = renderToStaticMarkup(<OtherLegislatures states={all} congress={null} />);
    expect(labels(html)).toEqual(["1 to 3", "4 to 11", "12 to 66", `67 to ${formatCount(1534)}`]);
    expect(html).toContain(`<p class="note" data-idle="">${idle}</p>`);
    expect(html).not.toMatch(/<li>[\s\S]{0,80}<\/i>0<\/li>/);
    // Shading agrees with the printed legend for every active state.
    for (const l of all) {
      const v = l.figures.acted_7d!.value;
      expect(shade(l)).toBe(v === 0 ? null : printedStep(v, bins));
    }
  });

  it("gives no steps and the idle note when every legislature is idle", () => {
    expect(activeBins([0, 0, 0])).toEqual([]);
    const all = states([0, 0, 0, 0]);
    const { bins, idle } = tileShades(all, "acted_7d");
    expect(bins).toEqual([]);
    expect(idle).toMatch(/^4 unshaded states recorded no bill actions/);
    const html = renderToStaticMarkup(<OtherLegislatures states={all} congress={null} />);
    expect(html).not.toContain("tile-legend");
    expect(html).toContain('data-idle=""');
    expect(html).not.toMatch(/class="tile-s\d"/);
  });

  it("never gives more steps than distinct active values", () => {
    for (const vals of [[0, 0, 7, 7, 7, 7, 7], [0, 3, 3, 9, 9, 9], [2, 4, 8, 16, 32], [0, 1]]) {
      const bins = activeBins(vals);
      const distinct = new Set(vals.filter((v) => v > 0)).size;
      expect(bins.length).toBeLessThanOrEqual(distinct);
      expect(bins.at(-1)!.cls).toBe("s4");
      for (const v of vals.filter((x) => x > 0)) expect(binOf(v, bins)?.cls).toBe(printedStep(v, bins));
      for (const b of bins) expect(vals.some((v) => v > 0 && binOf(v, bins) === b)).toBe(true);
    }
  });

  it("keeps bills introduced on quartiles of every state", () => {
    const all = states([0, 1, 2]);
    const { idle } = tileShades(all, "introduced");
    expect(idle).toBeNull();
  });

  it("keeps 0 as one district step and splits the active districts in three", () => {
    const layer: LayerData = {
      maps: [
        {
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
        },
      ],
      districts: DECEMBER.map(
        (value, i): DistrictDatum => ({
          id: `m-${i}`,
          map: "m",
          code: String(i + 1),
          name: `District ${i + 1}`,
          party: "dem",
          members: [],
          figures: { acted_7d: { id: `a${i}`, value, bills: value } },
        }),
      ),
    };
    const { bins, shades } = shadeDistricts(layer, "recent", "unity");
    expect(bins.map((b) => [b.lo, b.hi, b.cls])).toEqual([
      [0, 0, "s1"],
      [1, 5, "s2"],
      [6, 27, "s3"],
      [28, 1534, "s4"],
    ]);
    shades.forEach((s) => expect(s.key).toBe(printedStep(s.value!, bins)));
    for (const b of bins) expect(shades.some((s) => s.key === b.cls)).toBe(true);
  });
});
