// K-182: every map combination shows data or says why it can't. Each state mode has a district
// version (Rising topic aside), the view switch carries the figure across, and every blank state or
// district has a stated reason, an idle note, or the 20-bill rule behind it.
// docs/decisions/0270-every-map-combination.md
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { Figure, Legislature } from "@/lib/data/dashboards";
import { COPY } from "@/lib/map/copy";
import {
  DISTRICT_MEASURES,
  MIN_BILLS,
  MODES,
  OVERLAYS,
  allUnderMinimum,
  billsBehind,
  blankReason,
  districtBlank,
  districtReason,
  idleNote,
  modeScales,
  overlayMeasure,
  readStateReasons,
  scaleMeasure,
  shadeDistricts,
  shadeStates,
  stateBlanks,
  type DistrictDatum,
  type DistrictMeasure,
  type LayerData,
  type MapDatum,
  type Mode,
  type Overlay,
  type Scale,
} from "@/lib/map/modes";
import { initialState, switchView, withOverlay } from "@/lib/map/state";

const ML = join(__dirname, "..", "..", "..", "services", "ml", "src", "kestrel_ml", "dashboards");

const fig = (measure: string, value: number): Figure => ({
  id: `${measure}-${value}`,
  chamberId: null,
  grp: "*",
  label: "",
  measure: measure as Figure["measure"],
  value,
  kind: "bills",
  ord: 0,
});

/** A state with every summary figure at `value` over `bills` bills, less the ones in `missing`. */
function state(abbr: string, value: number, bills: number, reasons: Legislature["reasons"] = {}): Legislature {
  const measures = ["introduced", "enacted", "enactment_rate", "acted_7d", "actions_per_week", "median_days", "multi_sponsor", "bipartisan_share", "top_topic"];
  return {
    abbr,
    reasons,
    name: abbr.toUpperCase(),
    title: abbr,
    kind: "state",
    sessionName: null,
    computedAt: null,
    sources: [],
    timeZone: "America/New_York",
    notCurrent: [],
    chambers: [{ id: `${abbr}-lower`, name: "House", majority: null, seats: [fig("seats", 100)] }],
    makeup: null,
    representation: {},
    senators: [],
    figures: Object.fromEntries(measures.filter((m) => !(m in reasons)).map((m) => [m, { ...fig(m, value), bills }])),
  };
}

const SHADE_MODES = (Object.keys(MODES) as Mode[]).filter((m) => MODES[m].draw === "shade");

function scalesOf(mode: Mode): (Scale | null)[] {
  return modeScales(mode) ? ["count", "rate"] : [null];
}

describe("K-182 every state mode has a district version", () => {
  it("switches each state mode to the matching overlay and back", () => {
    for (const mode of SHADE_MODES) {
      const s = { ...initialState({}), mode };
      const d = switchView(s, "districts");
      expect(d.view).toBe("districts");
      if (mode === "topics") {
        expect(d.overlay).toBe(s.overlay); // a state mode only; the map says so
        continue;
      }
      expect(d.overlay, mode).not.toBe("party");
      const measure = overlayMeasure(d.overlay, d.score);
      expect(DISTRICT_MEASURES).toContain(measure);
      expect(switchView(d, "states").mode, mode).toBe(mode);
    }
  });

  it("has a district measure for every overlay but Party, and for every activity measure the job writes", () => {
    for (const o of Object.keys(OVERLAYS) as Overlay[]) {
      const m = overlayMeasure(o, "unity");
      if (o === "party") expect(m).toBeNull();
      else expect(DISTRICT_MEASURES).toContain(m);
    }
    const py = readFileSync(join(ML, "maps.py"), "utf8");
    const activity = /ACTIVITY_MEASURES = \(([^)]*)\)/.exec(py)![1]!.match(/"([a-z_0-9]+)"/g)!.map((x) => x.slice(1, -1));
    expect(activity.length).toBe(5);
    for (const m of activity) expect(DISTRICT_MEASURES).toContain(m);
  });
});

describe("K-182 every state combination is shaded or explained", () => {
  const states = [
    state("ok", 30, 40),
    state("idle", 0, 0),
    state("small", 5, 5),
    state("blank", 30, 40, { bipartisan_share: "sponsors_unlinked", median_days: "no_passed_bills" }),
    state("prime", 30, 40, { bipartisan_share: "prime_only" }),
  ];

  for (const mode of SHADE_MODES) {
    for (const scale of scalesOf(mode)) {
      it(`${mode} / ${scale ?? "one scale"}`, () => {
        const shaded = shadeStates(states, mode, "lower", scale).shades;
        const m = scaleMeasure(mode, scale)!;
        const blanks = new Set(stateBlanks(states, mode, scale).map((b) => b.l.abbr));
        const idle = idleNote(states, mode, scale);
        for (const l of states) {
          const sh = shaded.find((x) => x.abbr === l.abbr)!;
          if (sh.key !== null) continue;
          const explained =
            blanks.has(l.abbr) ||
            (idle !== null && l.figures[m]?.value === 0) ||
            billsBehind(l, mode, scale) < MIN_BILLS ||
            (mode === "topics" && l.figures[m] === undefined);
          expect(explained, `${l.abbr} blank without a reason`).toBe(true);
        }
        expect(shaded.find((x) => x.abbr === "ok")!.key).not.toBeNull();
      });
    }
  }

  it("says the count is zero, not too small, when nothing was acted on", () => {
    const quiet = [state("a", 0, 0), state("b", 0, 0), state("dc", 12, 48)];
    for (const mode of ["recent", "pace"] as const) {
      for (const scale of ["count", "rate"] as const) {
        expect(allUnderMinimum(quiet, mode, scale)).toBe(false);
        expect(idleNote(quiet, mode, scale)).toContain("2 unshaded states");
      }
    }
    expect(idleNote(quiet, "recent", "count")).toContain("the last seven days");
    expect(idleNote(quiet, "pace", "count")).toContain("the last four weeks");
    expect(idleNote(quiet, "bills", "count")).toBeNull();
  });

  it("names why bipartisan sponsorship is blank, state by state", () => {
    const b = stateBlanks(states, "bipartisan", null);
    expect(b.map((x) => x.l.abbr)).toEqual(["blank", "prime"]);
    expect(b[1]!.why).toBe(COPY.stateBlank.reasons.prime_only);
  });

  it("knows every state reason the dashboard job writes", () => {
    const py = readFileSync(join(ML, "metrics.py"), "utf8");
    const start = py.indexOf("def summary_reasons");
    const body = py.slice(start, py.indexOf("\ndef ", start + 10));
    const written = new Set([...body.matchAll(/out\[m\] = "([a-z_]+)"/g)].map((x) => x[1]!));
    expect(written.size).toBe(6);
    // The party reason comes through a variable, the bipartisan panel's own reason (K-336): the
    // table words no_major_parties (K-344); nonpartisan is told by the seats (nonpartisan()).
    expect(body).toContain("out[m] = no_party");
    expect(new Set(Object.keys(COPY.stateBlank.reasons))).toEqual(new Set([...written, "no_major_parties"]));
    expect(readStateReasons({ bipartisan_share: "prime_only", introduced: "prime_only", median_days: "made_up" })).toEqual({
      bipartisan_share: "prime_only",
    });
  });
});

describe("K-182 every district combination is shaded or explained", () => {
  const mapDatum = (key: string, bills: number, reasons: MapDatum["reasons"] = {}): MapDatum => ({
    key,
    name: key,
    abbr: key.slice(0, 2),
    chamberId: `${key}-lower`,
    sponsoredBills: bills,
    bills: Object.fromEntries(DISTRICT_MEASURES.map((m) => [m, bills])),
    computedAt: null,
    sources: [],
    sessions: { votes: null, bills: null },
    reasons,
  });
  const district = (map: string, i: number, bills: number, skip: DistrictMeasure[] = []): DistrictDatum => ({
    id: `${map}-${i}`,
    map,
    code: String(i),
    name: `District ${i}`,
    party: "dem",
    members: [],
    figures: Object.fromEntries(
      DISTRICT_MEASURES.filter((m) => !skip.includes(m)).map((m) => [m, { id: `${map}-${i}-${m}`, value: 10 + i, bills }]),
    ),
  });
  const unlinked: DistrictMeasure[] = ["acted_7d", "actions_per_week", "enacted", "enactment_rate", "median_days", "cosponsor_bipartisan"];
  const data: LayerData = {
    maps: [
      mapDatum("big", 400),
      mapDatum("none", 400, Object.fromEntries(unlinked.map((m) => [m, "sponsors_unlinked"]))),
      mapDatum("tiny", 4),
    ],
    districts: [
      district("big", 1, 30),
      district("big", 2, 25),
      district("none", 1, 30, unlinked),
      district("tiny", 1, 4),
    ],
  };

  for (const overlay of (Object.keys(OVERLAYS) as Overlay[]).filter((o) => o !== "party" && o !== "score")) {
    it(overlay, () => check(overlay, "unity"));
  }
  for (const score of ["unity", "missed_rate", "cosponsor_bipartisan"] as const) {
    it(`score / ${score}`, () => check("score", score));
  }

  function check(overlay: Overlay, score: "unity" | "missed_rate" | "cosponsor_bipartisan") {
    const measure = overlayMeasure(overlay, score)!;
    const { shades } = shadeDistricts(data, overlay, score);
    const maps = new Map(data.maps.map((m) => [m.key, m]));
    for (const d of data.districts) {
      const sh = shades.find((x) => x.id === d.id)!;
      if (sh.value !== null) continue;
      const map = maps.get(d.map)!;
      const explained = blankReason(map, measure) !== null || map.sponsoredBills < MIN_BILLS || (d.figures[measure]?.bills ?? 0) < MIN_BILLS;
      expect(explained, `${d.id} ${measure} blank without a reason`).toBe(true);
    }
    expect(shades.find((x) => x.id === "big-1")!.value, measure).not.toBeNull();
  }
});

describe("K-182 review fixes", () => {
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
  const d = (i: number, figures: DistrictDatum["figures"]): DistrictDatum => ({
    id: `m-${i}`,
    map: "m",
    code: String(i),
    name: `District ${i}`,
    party: "dem",
    members: [],
    figures,
  });

  it("shades a district whose only figure is a 0% enactment rate", () => {
    const data: LayerData = {
      maps: [map],
      districts: [
        d(1, { sponsored: { id: "s1", value: 30, bills: 30 }, enactment_rate: { id: "r1", value: 0, bills: 0 } }),
        d(2, { sponsored: { id: "s2", value: 25, bills: 25 }, enactment_rate: { id: "r2", value: 0, bills: 0 } }),
      ],
    };
    const { shades, bins } = shadeDistricts(data, "enacted", "unity");
    expect(bins).toEqual([{ lo: 0, hi: 0, cls: "s1" }]);
    expect(shades.map((s) => s.key)).toEqual(["s1", "s1"]);
  });

  it("keeps Rising topic through Districts and back, and follows a district figure the reader picks", () => {
    const s = { ...initialState({}), mode: "topics" as Mode };
    expect(switchView(switchView(s, "districts"), "states").mode).toBe("topics");
    const picked = withOverlay(switchView(s, "districts"), { overlay: "recent" });
    expect(switchView(picked, "states").mode).toBe("recent");
    expect(withOverlay(picked, { overlay: "score", score: "cosponsor_bipartisan" }).mode).toBe("bipartisan");
    expect(withOverlay(picked, { overlay: "score", score: "unity" }).mode).toBe("recent");
  });

  it("says why one district has no rate or median when the rest of its map does", () => {
    const none = d(3, { sponsored: { id: "s3", value: 0, bills: 0 } });
    const some = d(4, { sponsored: { id: "s4", value: 12, bills: 12 }, enactment_rate: { id: "r4", value: 0, bills: 0 } });
    expect(districtReason(none, "enactment_rate")).toBe("no_sponsored_bills");
    expect(districtReason(none, "median_days")).toBe("no_sponsored_bills");
    expect(districtReason(some, "median_days")).toBe("no_passed_bills");
    expect(districtReason(some, "enactment_rate")).toBeNull();
    expect(districtReason(none, "acted_7d")).toBeNull();
    expect(districtBlank(none, "enactment_rate")).toBe(COPY.blank.reasons.no_sponsored_bills);
  });
});
