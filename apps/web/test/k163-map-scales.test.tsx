// K-163: dashboard figures a reader can take in at a glance. Seats by party as a stacked bar, a
// Count / Per seat (or Share) switch on the national map, and Absolute / Relative steps for a
// legislator score. docs/decisions/0180-normalized-dashboard-figures.md
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SeatBar, seatShares } from "@/components/SeatBar";
import { behindFor, legendFormat } from "@/components/map/KestrelMap";
import type { Figure, Legislature } from "@/lib/data/dashboards";
import { binLabels } from "@/lib/map/legend";
import {
  CROWDED_SHARE,
  MODES,
  billsBehind,
  binOf,
  fullestShare,
  modeWords,
  percentSnap,
  perSeatSnap,
  quantileBins,
  rateKind,
  scaleFor,
  scaleMeasure,
  scoreBins,
  scoreRangeFor,
  seatsFilled,
  shadeDistricts,
  shadedValue,
  shadeStates,
  type DistrictDatum,
  type LayerData,
} from "@/lib/map/modes";
import { initialState, mapHref, mapQuery } from "@/lib/map/state";

const fig = (measure: string, value: number, grp = "", id = `${measure}-${grp}-${value}`): Figure => ({
  id,
  chamberId: null,
  grp,
  label: "",
  measure: measure as Figure["measure"],
  value,
  kind: "bills",
  ord: 0,
});

function leg(abbr: string, f: Record<string, [number, number]>, seats: number[][] = [[30, 20]]): Legislature {
  return {
    abbr,
    reasons: {},
    name: abbr,
    title: abbr,
    kind: "state",
    sessionName: null,
    computedAt: null,
    sources: [],
    timeZone: "America/Los_Angeles",
    notCurrent: [],
    chambers: seats.map((c, i) => ({
      id: `${abbr}-${i ? "upper" : "lower"}`,
      name: i ? "Senate" : "House",
      majority: null,
      seats: c.map((n, j) => fig("seats", n, j ? "Republican" : "Democratic", `${abbr}-${i}-${j}`)),
    })),
    makeup: null,
    representation: {},
    senators: [],
    figures: Object.fromEntries(Object.entries(f).map(([m, [value, bills]]) => [m, { ...fig(m, value), bills }])),
  };
}

describe("K-163 continuous quantile steps", () => {
  it("splits skewed values into four steps that each hold about a quarter", () => {
    const v = [1.7, 85, 88, 90, 92, 94, 95, 96, 97, 98, 99, 100];
    const bins = quantileBins(v, percentSnap);
    expect(bins.map((b) => b.cls)).toEqual(["s1", "s2", "s3", "s4"]);
    expect(bins[0]!.lo).toBe(1.7);
    expect(bins.at(-1)!.hi).toBe(100);
    // Each later step starts at the last one's upper edge, so the legend says "Over".
    for (let i = 1; i < bins.length; i++) expect(bins[i]!.lo).toBe(bins[i - 1]!.hi);
    const counts = bins.map((b) => v.filter((x) => binOf(x, bins) === b).length);
    expect(Math.max(...counts)).toBeLessThanOrEqual(4);
    expect(binLabels(bins, (x) => `${x}%`)[1]!.label).toMatch(/^Over /);
  });

  it("merges steps that would repeat a cutoff and keeps the darkest step on top", () => {
    const bins = quantileBins([0, 0, 0, 0, 0, 0, 0.1, 5]);
    expect(bins.at(-1)!.cls).toBe("s4");
    expect(new Set(bins.map((b) => b.hi)).size).toBe(bins.length);
    expect(quantileBins([])).toEqual([]);
    expect(quantileBins([3, 3, 3])).toEqual([{ lo: 3, hi: 3, cls: "s2" }]);
  });

  it("adds places rather than merge close but unequal cutoffs (K-163 review)", () => {
    // Whole percents would round every cutoff to 97%, below the lowest score, and draw one color.
    const close = [97.1, 97.2, 97.3, 97.4];
    const bins = scoreBins(close, "relative");
    expect(bins.map((b) => b.hi)).toEqual([97.1, 97.2, 97.3, 97.4]);
    expect(bins.every((b) => b.extra === 1)).toBe(true);
    expect(new Set(close.map((x) => binOf(x, bins)!.cls)).size).toBe(4);
    const fmt = legendFormat("districts", "bills", "unity", null, 1);
    expect(binLabels(bins, fmt).map((x) => x.label)).toEqual(["97.1%", "Over 97.1% to 97.2%", "Over 97.2% to 97.3%", "Over 97.3% to 97.4%"]);
    // A per-seat cutoff that rounds below the lowest value keeps a third place.
    const seat = quantileBins([3.2608, 3.89], perSeatSnap);
    expect(seat.length).toBe(2);
    expect(seat[0]!.hi).toBe(3.261);
    expect(legendFormat("states", "bills", null, "rate", 1)(3.261)).toBe("3.261");
    // A finer place that empties a step is not taken: these four rates fill three shades at two
    // places, and five places would round one cutoff up and one down and leave a step empty.
    const rates = [210 / 59, 161 / 45, 473 / 132, 585 / 162];
    const fine = quantileBins(rates, perSeatSnap);
    const shades = new Set(rates.map((x) => binOf(x, fine)!.cls));
    expect(shades.size).toBe(fine.length);
    expect(fine.length).toBe(3);
    // Spread-out scores keep the legend's usual precision.
    expect(quantileBins([10, 40, 60, 90], percentSnap).some((b) => b.extra)).toBe(false);
  });

  it("snaps a cutoff to what the legend prints", () => {
    expect(percentSnap(97.46)).toBe(97);
    expect(percentSnap(0.04)).toBe(0);
    expect(percentSnap(0.06)).toBe(0.1);
    expect(percentSnap(99.6)).toBe(99.6);
    expect(perSeatSnap(4.236)).toBe(4.24);
    expect(perSeatSnap(42.36)).toBe(42.4);
  });
});

describe("K-163 legislator score: Absolute or Relative", () => {
  // Party unity as it stands in production: most districts above 90%, one at 1.7%.
  const unity = [1.7, ...Array.from({ length: 40 }, (_, i) => 90 + i / 4)];
  // Bipartisan sponsorship spreads across the whole scale.
  const spread = Array.from({ length: 40 }, (_, i) => i * 2.5);

  it("absolute is four fixed steps of 0 to 100%; relative is quartiles of the values", () => {
    expect(scoreBins(unity, "absolute").map((b) => [b.lo, b.hi])).toEqual([
      [0, 25],
      [25, 50],
      [50, 75],
      [75, 100],
    ]);
    const rel = scoreBins(unity, "relative");
    expect(rel[0]!.lo).toBe(1.7);
    expect(rel.length).toBe(4);
  });

  it("opens Relative when Absolute leaves nearly every district in one step", () => {
    expect(fullestShare(unity, scoreBins(unity, "absolute"))).toBeGreaterThanOrEqual(CROWDED_SHARE);
    expect(scoreRangeFor(unity, null)).toBe("relative");
    expect(scoreRangeFor(spread, null)).toBe("absolute");
    // A choice the reader made is kept.
    expect(scoreRangeFor(unity, "absolute")).toBe("absolute");
    expect(scoreRangeFor(spread, "relative")).toBe("relative");
  });

  it("relative shading shows differences that absolute hides", () => {
    const d = (i: number, v: number): DistrictDatum => ({
      id: `d${i}`,
      map: "m",
      code: String(i),
      name: `District ${i}`,
      party: "dem",
      members: [],
      figures: { unity: { id: `f${i}`, value: v, bills: 25 } },
    });
    const data: LayerData = {
      maps: [{ key: "m", name: "M", abbr: "wa", chamberId: "wa-lower", sponsoredBills: 0, bills: {}, computedAt: null, sources: [], sessions: { votes: null, bills: null }, reasons: {} }],
      districts: unity.map((v, i) => d(i, v)),
    };
    const keys = (r: "absolute" | "relative" | null) => new Set(shadeDistricts(data, "score", "unity", r).shades.map((x) => x.key));
    expect(keys("absolute").size).toBeLessThanOrEqual(2);
    expect(keys("relative").size).toBe(4);
    const auto = shadeDistricts(data, "score", "unity", null);
    expect(auto.range).toBe("relative");
    expect(auto.extent).toEqual({ min: 1.7, max: 99.75 });
    // The other overlays have no range.
    expect(shadeDistricts(data, "party", "unity").range).toBeNull();
  });
});

describe("K-163 national map: Count or a rate", () => {
  const big = leg("ny", { introduced: [9000, 9000], acted_7d: [900, 900], actions_per_week: [500, 500], enacted: [300, 300], enactment_rate: [3.3, 300] }, [[150, 63], [42, 21]]);
  const small = leg("vt", { introduced: [900, 900], acted_7d: [700, 700], actions_per_week: [90, 90], enacted: [90, 90], enactment_rate: [10, 90] }, [[100, 50], [20, 10]]);

  it("each count mode has a switch, and a rate is the default", () => {
    for (const mode of ["bills", "recent", "pace", "enacted"] as const) {
      expect(scaleFor(mode, null)).toBe("rate");
      expect(modeWords(mode, "count")).not.toBe(modeWords(mode, "rate"));
    }
    expect(scaleFor("velocity", "rate")).toBe("count");
    expect(modeWords("velocity", "rate")).toBe(MODES.velocity.words);
    expect(scaleMeasure("enacted", "count")).toBe("enacted");
    expect(scaleMeasure("enacted", "rate")).toBe("enactment_rate");
  });

  it("per seat divides by the seats filled in every chamber", () => {
    expect(seatsFilled(big)).toBe(276);
    expect(shadedValue(big, "bills", "rate")).toBeCloseTo(9000 / 276);
    expect(shadedValue(big, "pace", "rate")).toBeCloseTo(500 / 276);
    // A chamber with no roster leaves the rate unknown, not counted from the other chamber.
    const half = leg("mt", { introduced: [500, 500] }, [[50, 50], []]);
    expect(seatsFilled(half)).toBeNull();
    expect(shadedValue(half, "bills", "rate")).toBeNull();
    expect(shadedValue(half, "bills", "count")).toBe(500);
  });

  it("recent activity is per seat, since bills acted on span every session of the legislature", () => {
    // The summary job counts bills acted on across the legislature, so a share of one session's
    // bills could pass 100% (K-163 review). Per seat divides like with like.
    expect(rateKind("recent", "rate")).toBe("per_seat");
    expect(shadedValue(small, "recent", "rate")).toBeCloseTo(700 / 180);
    const special = leg("id", { introduced: [25, 25], acted_7d: [34, 34] });
    expect(shadedValue(special, "recent", "rate")).toBeCloseTo(34 / 50);
    const quiet = leg("id", { introduced: [40, 40], acted_7d: [5, 5] });
    expect(billsBehind(quiet, "recent", "rate")).toBe(5);
    // A count is shaded however few bills are behind it; the 20-bill rule reads the whole map (K-449).
    expect(shadedValue(quiet, "recent", "rate")).toBeCloseTo(5 / 50);
  });

  it("a share is of the session's bills, and billsBehind counts the session's bills", () => {
    const quiet = leg("id", { introduced: [40, 40], enacted: [5, 5], enactment_rate: [12.5, 5] });
    expect(shadedValue(quiet, "enacted", "count")).toBe(5);
    expect(billsBehind(quiet, "enacted", "rate")).toBe(40);
    expect(shadedValue(quiet, "enacted", "rate")).toBe(12.5);
    // Enactment: the stored rate, or the count of bills enacted.
    expect(shadedValue(small, "enacted", "rate")).toBe(10);
    expect(shadedValue(small, "enacted", "count")).toBe(90);
  });

  it("the rate reorders states that the count ranks by size", () => {
    const top = (scale: "count" | "rate") => {
      const m = shadeStates([big, small], "recent", "lower", scale);
      return m.shades.find((x) => x.key === m.bins.at(-1)?.cls)?.abbr;
    };
    expect(top("count")).toBe("ny");
    expect(top("rate")).toBe("vt");
  });

  it("a roster past its target leaves a per-seat figure out of the bins and marks the state", () => {
    const late = { adapter: "openstates-people", lastSuccess: null };
    const stale = { ...leg("vt", { introduced: [900, 900] }, [[100, 50], [20, 10]]), makeup: { computedAt: new Date(), sources: [], notCurrent: [late] } };
    const ny = leg("ny", { introduced: [9000, 9000] }, [[150, 63], [42, 21]]);
    expect(behindFor(stale, "bills", "rate")).toEqual([late]);
    expect(behindFor(stale, "bills", "count")).toEqual([]);
    const m = shadeStates([ny, stale], "bills", "lower", "rate");
    expect(m.bins).toEqual(quantileBins([9000 / 276], perSeatSnap));
    // The count reads the bill source alone, so the stale roster changes nothing there.
    expect(shadeStates([ny, stale], "bills", "lower", "count").bins.at(-1)!.hi).toBe(9000);
  });

  it("keeps a chosen scale and score range in the address, and leaves defaults out", () => {
    const s = initialState({ mode: "bills" });
    expect(s.scale).toBeNull();
    expect(mapQuery(s).scale).toBeNull();
    expect(mapHref({ ...s, scale: "count" })).toBe("/dashboards?view=states&mode=bills&scale=count");
    // A mode with no switch drops the scale.
    expect(mapQuery({ ...s, mode: "velocity", scale: "count" }).scale).toBeNull();
    const d = initialState({ view: "districts", overlay: "score", score: "unity", range: "relative" });
    expect(d.range).toBe("relative");
    expect(mapHref(d)).toContain("range=relative");
    expect(mapQuery({ ...d, overlay: "party" }).range).toBeNull();
    expect(initialState({ scale: "huge", range: "wide" })).toMatchObject({ scale: null, range: null });
  });
});

describe("K-163 seats by party as a stacked bar", () => {
  const seats = [fig("seats", 57, "Democratic", "a"), fig("seats", 41, "Republican", "b"), fig("seats", 98, "*", "c")];

  it("draws each party's share, marks half the seats, and links every number", () => {
    expect(seatShares(seats.slice(0, 2)).map((x) => Math.round(x))).toEqual([58, 42]);
    const html = renderToStaticMarkup(<SeatBar seats={seats} label="House: seats by party" />);
    expect(html).toMatch(/class="seatbar-part party-dem" style="width:58\.\d+%"/);
    expect(html).toContain("seatbar-half");
    // The bar is for the eye; the counts and shares below it are links for everyone.
    expect(html).toMatch(/<div class="seatbar-track" aria-hidden="true"/);
    expect(html).toContain('href="/dashboards/figures/a"');
    const text = html
      .replace(/<div class="seatbar-track"[\s\S]*?<\/div>/, "")
      .replace(/<a [\s\S]*?<\/a>/g, "")
      .replace(/<[^>]+>/g, " ");
    expect(text.match(/\d/g)).toBeNull();
    // The "*" all-members figure is not a party.
    expect(html).not.toContain('href="/dashboards/figures/c"');
  });

  it("draws nothing with no seats, and leaves the key out where a table lists them", () => {
    expect(renderToStaticMarkup(<SeatBar seats={[]} label="x" />)).toBe("");
    expect(renderToStaticMarkup(<SeatBar seats={seats} label="x" showKey={false} />)).not.toContain("seatbar-key");
  });
});
