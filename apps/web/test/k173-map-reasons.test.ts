// K-173: a district map never leaves a score blank without saying why, and its source line names
// the sessions its figures describe. docs/decisions/0266-the-session-a-figure-describes.md
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { COPY } from "@/lib/map/copy";
import { SCORE_REASONS, blankReason, readReasons, reasonKey, type MapDatum, type ScoreReason } from "@/lib/map/modes";

const MAPS_PY = join(__dirname, "..", "..", "..", "services", "ml", "src", "kestrel_ml", "dashboards", "maps.py");

function map(reasons: MapDatum["reasons"]): MapDatum {
  return {
    key: "ne-legislature",
    bills: {},
    name: "Nebraska Legislature",
    abbr: "ne",
    chamberId: "ne-legislature",
    sponsoredBills: 400,
    computedAt: null,
    sources: [],
    sessions: { votes: "109th Legislature (2025-2026)", bills: "109th Legislature (2025-2026)" },
    reasons,
  };
}

describe("blank score reasons", () => {
  it("knows every reason the dashboard job writes", () => {
    const py = readFileSync(MAPS_PY, "utf8");
    const start = py.indexOf("REASONS = (");
    const block = py.slice(start, py.indexOf("\n)", start));
    const written = [...block.matchAll(/^\s+"([a-z_]+)",/gm)].map((m) => m[1]);
    expect(written.length).toBeGreaterThan(5);
    expect(new Set(written)).toEqual(SCORE_REASONS);
  });

  it("has words for every reason and score", () => {
    for (const reason of SCORE_REASONS) {
      for (const measure of ["sponsored", "unity", "missed_rate", "cosponsor_bipartisan"] as const) {
        expect(COPY.blank.reasons[reasonKey(reason as ScoreReason, measure)]).toMatch(/\.$/);
      }
    }
  });

  it("says Nebraska's party unity does not apply", () => {
    const m = map(readReasons({ unity: "nonpartisan", cosponsor_bipartisan: "nonpartisan" }));
    expect(blankReason(m, "unity")).toBe("This chamber is nonpartisan, so party unity does not apply.");
    expect(blankReason(m, "cosponsor_bipartisan")).toContain("bipartisan cosponsorship does not apply");
    expect(blankReason(m, "missed_rate")).toBeNull();
    expect(blankReason(m, null)).toBeNull();
  });

  it("drops unknown measures and reasons", () => {
    expect(readReasons({ unity: "made_up", polsby_popper: "no_bills", missed_rate: "no_casts" })).toEqual({ missed_rate: "no_casts" });
    expect(readReasons(null)).toEqual({});
  });
});
