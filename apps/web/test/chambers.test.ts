// Chamber and district names (decision 0124, findings F-05 and N-06): each state screen names a
// chamber by its own name, a filter over several legislatures keeps one naming style, and an
// at-large seat reads "At large", never "District AL".
import { randomBytes } from "node:crypto";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  AT_LARGE,
  chamberShortName,
  congressLine,
  districtInLine,
  districtLabel,
  districtsHeading,
  isAtLarge,
  seatHeading,
  sideLabel,
  sideLabels,
} from "@/lib/chambers";
import { chamberLabel } from "@/lib/data/bill-filters";
import { directorySentence, parseDirectory } from "@/lib/data/directory";
import { districtLabel as memberDistrict } from "@/lib/data/people";
import { yourLegislators } from "@/lib/data/reps";
import { admin } from "./fixtures";

// The chamber names the seed writes (services/ingest/src/kestrel_ingest/backfill/seed.py).
const WA = { lower: "House of Representatives", upper: "Senate" };
const CA = { lower: "Assembly", upper: "Senate" };
const NJ = { lower: "General Assembly", upper: "Senate" };
const VA = { lower: "House of Delegates", upper: "Senate" };
const MD = VA;
const WV = VA;
// Nebraska has one chamber, kind 'unicameral', which the directory leaves out of chamberNames.
const NE = {};

describe("chamber names", () => {
  it("shortens only the House of Representatives", () => {
    expect(chamberShortName("House of Representatives")).toBe("House");
    expect(chamberShortName("Assembly")).toBe("Assembly");
    expect(chamberShortName("General Assembly")).toBe("General Assembly");
    expect(chamberShortName("House of Delegates")).toBe("House of Delegates");
    expect(chamberShortName("Senate")).toBe("Senate");
    expect(chamberShortName("Legislature")).toBe("Legislature");
    // The bill filter's label goes through the same rule.
    expect(chamberLabel("House of Delegates")).toBe("House of Delegates");
    expect(chamberLabel("House of Representatives")).toBe("House");
  });

  it("labels one legislature's chambers by their own names", () => {
    expect(sideLabels([{ chamberNames: WA }])).toEqual({ lower: "House", upper: "Senate" });
    expect(sideLabels([{ chamberNames: CA }])).toEqual({ lower: "Assembly", upper: "Senate" });
    for (const l of [VA, MD, WV]) expect(sideLabels([{ chamberNames: l }])).toEqual({ lower: "House of Delegates", upper: "Senate" });
  });

  it("keeps one naming style across several legislatures, never Lower chamber beside Senate", () => {
    expect(sideLabels([{ chamberNames: WA }, { chamberNames: CA }])).toEqual({ lower: "House / Assembly", upper: "Senate" });
    expect(sideLabels([{ chamberNames: VA }, { chamberNames: MD }, { chamberNames: WV }])).toEqual({
      lower: "House of Delegates",
      upper: "Senate",
    });
    expect(sideLabels([{ chamberNames: WA }, { chamberNames: CA }, { chamberNames: NJ }, { chamberNames: VA }, { chamberNames: NE }])).toEqual({
      lower: "House / Assembly",
      upper: "Senate",
    });
    // No legislature chosen: the whole country.
    expect(sideLabels([])).toEqual({ lower: "House / Assembly", upper: "Senate" });
    // Nebraska alone names neither side.
    expect(sideLabel([undefined], "lower")).toBe("House / Assembly");
    for (const labels of [sideLabels([{ chamberNames: WA }, { chamberNames: CA }]), sideLabels([])]) {
      expect(Object.values(labels).join(" ")).not.toMatch(/Lower chamber|Upper chamber/);
    }
  });
});

describe("districts", () => {
  it("reads an at-large seat as At large", () => {
    for (const code of ["AL", "AK-AL", "At Large", "at-large"]) expect(isAtLarge(code)).toBe(true);
    for (const code of ["34", "WA-7", "Chittenden-6-1", "1A", ""]) expect(isAtLarge(code)).toBe(false);
    expect(districtLabel("lower", "AL")).toBe(AT_LARGE);
    // A U.S. House seat names its state (decision 0407).
    expect(districtLabel("congress", "AK-AL")).toBe("Alaska, at large");
    expect(districtLabel("lower", "34")).toBe("District 34");
    expect(districtLabel("congress", "WA-7")).toBe("Washington's 7th Congressional District");
    expect(memberDistrict({ kind: "upper", district: "AL", seatLabel: null })).toBe("At large");
    expect(memberDistrict({ kind: "congress", district: "AK-AL", seatLabel: null })).toBe("Alaska, at large");
  });

  it("puts a district inside a line of words", () => {
    expect(districtInLine("upper", "AL")).toBe("at large");
    expect(districtInLine("lower", "12")).toBe("District 12");
    expect(districtInLine("congress", "WA-7")).toBe("Congressional District 7");
    expect(districtInLine("congress", "AK-AL")).toBe("at-large congressional district");
    expect(congressLine("WA-7")).toBe("Congressional District 7.");
    expect(congressLine("AK-AL")).toBe("At-large congressional district.");
  });

  it("names the chamber in a seat heading", () => {
    expect(seatHeading("Assembly", "12")).toBe("Assembly District 12");
    expect(seatHeading("House of Delegates", "5")).toBe("House of Delegates District 5");
    expect(seatHeading("House of Representatives", "5")).toBe("House District 5");
    expect(seatHeading("Legislature", "5")).toBe("Legislature District 5");
    expect(seatHeading("Senate", "AL")).toBe("Senate at large");
  });
});

describe("the Your legislators heading", () => {
  const seats = (upper: string | null, lower: string | null) => ({
    districts: [
      ...(upper ? [{ kind: "upper", code: upper }] : []),
      ...(lower ? [{ kind: "lower", code: lower }] : []),
    ],
  });
  it("names each seat under its chamber's own name", () => {
    expect(districtsHeading(seats("5", "12"), "California", CA)).toBe("California Senate District 5, Assembly District 12");
    expect(districtsHeading(seats("5", "12"), "Virginia", VA)).toBe("Virginia Senate District 5, House of Delegates District 12");
    expect(districtsHeading(seats("5", "12"), "Maryland", MD)).toBe("Maryland Senate District 5, House of Delegates District 12");
    expect(districtsHeading(seats("5", "12"), "West Virginia", WV)).toBe("West Virginia Senate District 5, House of Delegates District 12");
    expect(districtsHeading(seats("34", "34"), "Washington", WA)).toBe("Washington Legislative District 34");
    // Nebraska's one chamber stands on the upper side.
    expect(districtsHeading(seats("5", null), "Nebraska", { upper: "Legislature" })).toBe("Nebraska Legislature District 5");
  });
  it("says at large for an at-large seat", () => {
    expect(districtsHeading(seats("AL", "AL"), "Puerto Rico", WA)).toBe("Puerto Rico Senate at large, House at large");
    expect(districtsHeading(seats("3", "AL"), "California", CA)).toBe("California Senate District 3, Assembly at large");
  });
});

describe("the people directory's sentence", () => {
  it("names the chosen chamber by its own name", () => {
    const legOf = (abbr: string, name: string, chamberNames: { lower?: string; upper?: string }) => ({
      abbr,
      name,
      members: 1,
      chambers: ["lower", "upper"],
      chamberNames,
    });
    const f = parseDirectory({});
    const say = (legs: ReturnType<typeof legOf>[], chamber: "lower" | "upper") =>
      directorySentence(f, { total: 3, legs, chamber, picked: [] }, 52);
    expect(say([legOf("ca", "California", CA)], "lower")).toBe("3 sitting members in California, Assembly only, by name.");
    expect(say([legOf("va", "Virginia", VA)], "lower")).toBe("3 sitting members in Virginia, House of Delegates only, by name.");
    expect(say([legOf("wa", "Washington", WA), legOf("ca", "California", CA)], "lower")).toBe(
      "3 sitting members in Washington and California, House / Assembly only, by name.",
    );
    expect(say([legOf("ca", "California", CA)], "upper")).toBe("3 sitting members in California, Senate only, by name.");
  });
});

describe("Your legislators reads the state's chamber names", () => {
  const t = randomBytes(4).toString("hex");
  const jurisdictionId = `ocd-jurisdiction/test:k87-chambers-${t}/government`;
  const abbr = `t${t}`;
  // A territory with no members, so no directory or count sees it; removed after the file.
  beforeAll(async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'territory', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [jurisdictionId, `Test ${t}`, abbr],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title) values
         ($1, $3, 'lower', 'Assembly', 'Assemblymember'), ($2, $3, 'upper', 'Senate', 'Senator')`,
        [`k87-${t}-lower`, `k87-${t}-upper`, jurisdictionId],
      );
    } finally {
      await c.end();
    }
  });
  afterAll(async () => {
    const c = await admin();
    try {
      await c.query(`delete from core.chambers where jurisdiction_id = $1`, [jurisdictionId]);
      await c.query(`delete from core.jurisdictions where id = $1`, [jurisdictionId]);
    } finally {
      await c.end();
    }
  });

  it("heads the page with the Assembly, not the House", async () => {
    const choice = { stateAbbr: abbr, districts: [{ kind: "upper" as const, code: "5" }, { kind: "lower" as const, code: "AL" }] };
    const data = await yourLegislators(choice);
    expect(data.chamberNames).toEqual({ lower: "Assembly", upper: "Senate" });
    expect(districtsHeading(choice, data.stateName, data.chamberNames)).toBe(`Test ${t} Senate District 5, Assembly at large`);
  });
});
