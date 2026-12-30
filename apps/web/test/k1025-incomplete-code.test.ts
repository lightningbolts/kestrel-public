import { describe, expect, it } from "vitest";
import { listedCodes } from "@/lib/data/lawHub";

describe("the law page's list of codes (K-1025)", () => {
  const al = { abbr: "al", name: "Code of Alabama" };
  const ak = { abbr: "ak", name: "Alaska Statutes" };

  it("lists Arizona as incomplete, in its place by name, with the official copy", () => {
    const rows = listedCodes([ak, al]);
    expect(rows.map((r) => r.abbr)).toEqual(["ak", "az", "al"]);
    expect(rows[1]).toHaveProperty("official", "https://www.azleg.gov/arstitle/");
  });

  it("lists the loaded code alone once Arizona has one", () => {
    const az = { abbr: "az", name: "Arizona Revised Statutes" };
    expect(listedCodes([az])).toEqual([az]);
  });
});
