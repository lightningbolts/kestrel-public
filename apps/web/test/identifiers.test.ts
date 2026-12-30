// Bulk input resolves to the bill key of AGENTS.md rule 6: Washington prefixes are version labels.
import { describe, expect, it } from "vitest";
import { parseIdentifier, splitIdentifiers } from "@/lib/identifiers";

describe("parseIdentifier", () => {
  it("drops Washington version prefixes", () => {
    for (const input of ["SB 5001", "SSB 5001", "ESSB 5001", "2SSB 5001", "E2SSB 5001", "essb5001"]) {
      expect(parseIdentifier(input, "wa"), input).toMatchObject({ billType: "SB", baseNumber: 5001 });
    }
    expect(parseIdentifier("E2SHB 1000", "wa")).toMatchObject({ billType: "HB", baseNumber: 1000 });
    expect(parseIdentifier("HJM 4000", "wa")).toMatchObject({ billType: "HJM", baseNumber: 4000 });
  });

  it("keeps other states' types whole and rejects non-numbers", () => {
    expect(parseIdentifier("H.R. 25", "us")).toMatchObject({ billType: "HR", baseNumber: 25 });
    expect(parseIdentifier("S 12", "us")).toMatchObject({ billType: "S", baseNumber: 12 });
    expect(parseIdentifier("housing", "wa")).toBeNull();
    expect(parseIdentifier("HB 0", "wa")).toBeNull();
    expect(parseIdentifier("XB 12", "wa")).toBeNull();
  });

  it("splits pasted lists", () => {
    expect(splitIdentifiers("HB 1, SB 2;\nESSB 5001 ,, ")).toEqual(["HB 1", "SB 2", "ESSB 5001"]);
  });
});
