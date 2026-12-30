// K-348: a chamber or state with no sponsorship score gives the true reason: no sponsors loaded,
// or sponsored mostly by committees. docs/decisions/0419-honest-sponsorship-score-reasons.md
import { describe, expect, it } from "vitest";
import type { Figure, Legislature } from "@/lib/data/dashboards";
import { COPY } from "@/lib/map/copy";
import { SCORE_REASONS, blankReason, readReasons, readStateReasons, stateBlanks, type MapDatum } from "@/lib/map/modes";

function map(reasons: MapDatum["reasons"]): MapDatum {
  return {
    key: "az-lower",
    bills: {},
    name: "Arizona House",
    abbr: "az",
    chamberId: "az-lower",
    sponsoredBills: 0,
    computedAt: null,
    sources: [],
    sessions: { votes: null, bills: "57th Legislature, 2nd Regular Session" },
    reasons,
  };
}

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

function state(abbr: string, reasons: Legislature["reasons"]): Legislature {
  return {
    abbr,
    reasons,
    name: abbr.toUpperCase(),
    title: abbr,
    kind: "state",
    sessionName: null,
    sessionRange: null,
    computedAt: null,
    seats: [],
    figures: { introduced: fig("introduced", 800) },
  } as unknown as Legislature;
}

describe("K-348 chamber reasons", () => {
  it("knows both new reasons", () => {
    expect(SCORE_REASONS.has("no_sponsors")).toBe(true);
    expect(SCORE_REASONS.has("committee_sponsors")).toBe(true);
  });

  it("says no sponsors have been loaded", () => {
    const m = map(readReasons({ cosponsor_bipartisan: "no_sponsors", enactment_rate: "no_sponsors" }));
    expect(blankReason(m, "cosponsor_bipartisan")).toBe("This session's bills are stored, but no sponsors have been loaded.");
    expect(blankReason(m, "enactment_rate")).toBe("This session's bills are stored, but no sponsors have been loaded.");
  });

  it("says most bills are sponsored by committees", () => {
    const m = map(readReasons({ cosponsor_bipartisan: "committee_sponsors", median_days: "committee_sponsors" }));
    const words = "Most bills this session are sponsored by committees, leaving too few legislator-sponsored bills to score.";
    expect(blankReason(m, "cosponsor_bipartisan")).toBe(words);
    expect(blankReason(m, "median_days")).toBe(words);
  });
});

describe("K-348 state reasons", () => {
  it("reads both new reasons", () => {
    expect(readStateReasons({ bipartisan_share: "no_sponsors" })).toEqual({ bipartisan_share: "no_sponsors" });
    expect(readStateReasons({ bipartisan_share: "committee_sponsors" })).toEqual({ bipartisan_share: "committee_sponsors" });
  });

  it("says why each state is unshaded", () => {
    const az = state("az", { bipartisan_share: "no_sponsors" });
    const id = state("id", { bipartisan_share: "committee_sponsors" });
    const b = stateBlanks([az, id], "bipartisan");
    expect(b.map((x) => [x.l.abbr, x.why])).toEqual([
      ["az", "This session's bills are stored with no sponsors loaded, so bipartisan sponsorship cannot be counted."],
      ["id", "Most of the state's bills are sponsored by committees, leaving too few legislator-sponsored bills to count."],
    ]);
    expect(COPY.stateBlank.reasons.no_sponsors).toMatch(/\.$/);
  });
});
