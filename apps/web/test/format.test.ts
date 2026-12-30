// The formatting rules of docs/decisions/0038-frame-and-formatting.md: one date style, a time
// that names its zone, whole-point percents that never round a split vote to unanimous, and
// govinfo sponsor strings read as names.
import { describe, expect, it } from "vitest";
import { formatAsOf, formatCount, formatDate, formatDateTime, formatPercent, formatShare, formatTime, plural } from "@/lib/format";
import { rangeSummary } from "@/lib/paging";
import { sourcePhrase } from "@/lib/sources";
import { parseRawSponsor } from "@/lib/sponsors";

describe("dates and times", () => {
  it("prints a legislative date as stored, with no zone shift", () => {
    expect(formatDate("2026-11-03")).toBe("Nov 3, 2026");
    expect(formatDate("2026-01-01")).toBe("Jan 1, 2026");
    expect(formatDate(null)).toBe("");
  });

  it("prints a moment in the jurisdiction's zone and names the zone", () => {
    // 07:30 UTC on Nov 4 is 11:30 PM on Nov 3 in Washington.
    expect(formatDateTime("2026-11-04T07:30:00Z")).toBe("Nov 3, 2026, 11:30 PM PST");
    expect(formatDateTime("2026-11-04T07:30:00Z", "America/New_York")).toBe("Nov 4, 2026, 2:30 AM EST");
    expect(formatTime("2026-03-10T17:00:00Z")).toBe("10:00 AM PDT");
    expect(formatAsOf(null)).toBe("");
  });
});

describe("counts and percents", () => {
  it("uses thousands separators and plural nouns", () => {
    expect(formatCount(12408)).toBe("12,408");
    expect(plural(1, "day")).toBe("1 day");
    expect(plural(3, "day")).toBe("3 days");
    expect(plural(1200, "bill")).toBe("1,200 bills");
  });

  it("prints whole points, but never rounds a split to 0% or 100%", () => {
    expect(formatPercent(87.04)).toBe("87%");
    expect(formatPercent(100)).toBe("100%");
    expect(formatPercent(0)).toBe("0%");
    expect(formatPercent(99.6)).toBe("99.6%");
    expect(formatPercent(0.3)).toBe("0.3%");
    expect(formatPercent(99.97)).toBe("more than 99.9%");
    expect(formatShare(0.833)).toBe("83%");
  });
});

describe("pager summaries", () => {
  it("states the rows shown and the total when known", () => {
    expect(rangeSummary({ one: "Bill", many: "Bills" }, 101, 50, 1312)).toBe("Bills 101 to 150 of 1,312.");
    expect(rangeSummary({ one: "Bill", many: "Bills" }, 1, 50)).toBe("Bills 1 to 50.");
    expect(rangeSummary({ one: "Bill", many: "Bills" }, 7, 1, 7)).toBe("Bill 7 of 7.");
    expect(rangeSummary({ one: "Bill", many: "Bills" }, 1, 0)).toBeNull();
  });
});

describe("source lines", () => {
  it("says in words when a source has no read time", () => {
    expect(sourcePhrase("govinfo-billstatus", null)).toBe("From govinfo, last read time not recorded");
    expect(sourcePhrase(null, null)).toBe("Source and read time not recorded");
    expect(sourcePhrase("govinfo-billstatus", "2026-11-04T07:30:00Z")).toBe("As of Nov 3, 2026, 11:30 PM PST, from govinfo");
  });
});

describe("govinfo sponsor names", () => {
  it("reads a House member, a senator, and an at-large seat", () => {
    expect(parseRawSponsor("Rep. McClain, Lisa C. [R-MI-9]")).toEqual({
      name: "Lisa C. McClain",
      familyName: "McClain",
      party: "R",
      state: "MI",
      district: "MI-9",
    });
    expect(parseRawSponsor("Sen. Murray, Patty [D-WA]")?.district).toBe("WA");
    expect(parseRawSponsor("Rep. Johnson, Dusty [R-SD-At Large]")?.district).toBe("SD-AL");
    expect(parseRawSponsor("Rep. Smith, Adam [D-WA-09]")?.district).toBe("WA-9");
  });

  it("returns null for any other form", () => {
    expect(parseRawSponsor("Committee on Rules")).toBeNull();
    expect(parseRawSponsor("Rep. Smith")).toBeNull();
  });
});
