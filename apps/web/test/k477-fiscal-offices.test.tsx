// K-477 (decision 0529): North Carolina's, Virginia's and Wisconsin's fiscal notes are links their
// state adapters already read; South Carolina's come from each bill's fiscal impact statement
// listing, read by its own runner. Each office is listed with the adapter whose runs date the
// panel, so a bill with no note says the office has not published one only after that adapter ran.
import { describe, expect, it } from "vitest";
import { FISCAL_BLOCKED, FISCAL_NONE, FISCAL_READ, fiscalEmpty } from "@/lib/data/fiscalNotes";
import { sourceName } from "@/lib/sources";

const ADAPTERS: Record<string, string> = {
  nc: "nc-ncleg",
  sc: "sc-rfa-fiscal-notes",
  va: "va-lis",
  wi: "wi-legis",
};

describe("fiscal note links for North Carolina, South Carolina, Virginia and Wisconsin", () => {
  it("lists each office with the adapter that reads its links", () => {
    for (const [abbr, adapter] of Object.entries(ADAPTERS)) {
      expect(FISCAL_READ[abbr]?.adapter).toBe(adapter);
      expect(sourceName(adapter)).not.toBe(adapter);
      expect(FISCAL_NONE).not.toContain(abbr);
      expect(FISCAL_BLOCKED).not.toContain(abbr);
    }
  });

  it("says the office has not published a note only after the adapter has run", () => {
    expect(fiscalEmpty("sc", "South Carolina", { asOf: "2026-12-04T12:00:00Z" })).toBe(
      "South Carolina's Revenue and Fiscal Affairs Office has not published a fiscal note for this bill.",
    );
    expect(fiscalEmpty("nc", "North Carolina")).toBe(
      "Kestrel has not loaded fiscal notes from North Carolina's Fiscal Research Division yet.",
    );
  });
});
