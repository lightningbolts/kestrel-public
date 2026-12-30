// K-672: a loaded state code names its publisher host on the source line, never the raw adapter
// id. The row below stands in for what loadCodes merges into CODES from core.statute_codes.
import type { Code } from "@/lib/data/statutes";
import { CODES } from "@/lib/data/statutes";
import { sourceName, sourcePhrase } from "@/lib/sources";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const NJ: Code = {
  abbr: "nj",
  name: "New Jersey Statutes",
  short: "N.J. Stat. Ann.",
  prefix: "N.J. Stat. Ann.",
  jurisdictionId: "ocd-jurisdiction/country:us/state:nj/government",
  source: "nj-statutes",
  timeZone: "America/New_York",
  homeUrl: "https://lis.njleg.state.nj.us/",
  slugPrefix: "NJ",
};

beforeAll(() => {
  CODES[NJ.abbr] = NJ;
});

afterAll(() => {
  delete CODES[NJ.abbr];
});

describe("a loaded state code's source", () => {
  it("names the publisher host, never the adapter id", () => {
    const name = sourceName("nj-statutes");
    expect(name).toContain("New Jersey Statutes");
    expect(name).toContain("lis.njleg.state.nj.us");
    expect(name).not.toContain("nj-statutes");

    const phrase = sourcePhrase("nj-statutes", "2026-12-08T17:00:00Z");
    expect(phrase).toContain("lis.njleg.state.nj.us");
    expect(phrase).not.toContain("nj-statutes");
  });

  it("keeps the built-in Washington source unchanged", () => {
    expect(sourceName("wa-rcw")).toBe("the Code Reviser's RCW files");
    expect(sourcePhrase("wa-rcw", null)).toBe(
      "From the Code Reviser's RCW files, last read time not recorded",
    );
  });

  it("leaves an unknown id as it was", () => {
    expect(sourceName("zz-unknown")).toBe("zz-unknown");
    expect(sourcePhrase("zz-unknown", null)).toBe(
      "From zz-unknown, last read time not recorded",
    );
  });
});
