// K-478 (decision 0530): Connecticut's, Illinois's, Michigan's and Ohio's fiscal notes are links
// their state adapters read. Each office is listed with the adapter whose runs date the panel, so
// a bill with no note says the office has not published one only after that adapter has run.
import { describe, expect, it } from "vitest";
import { FISCAL_BLOCKED, FISCAL_NONE, FISCAL_READ, fiscalEmpty } from "@/lib/data/fiscalNotes";
import { sourceName } from "@/lib/sources";

const ADAPTERS: Record<string, string> = {
  ct: "ct-cga",
  il: "il-ilga",
  mi: "mi-legislature",
  oh: "oh-solar",
};

describe("fiscal note links from the Connecticut, Illinois, Michigan and Ohio adapters", () => {
  it("lists each office with the adapter that reads its links", () => {
    for (const [abbr, adapter] of Object.entries(ADAPTERS)) {
      expect(FISCAL_READ[abbr]?.adapter).toBe(adapter);
      expect(sourceName(adapter)).not.toBe(adapter);
      expect(FISCAL_NONE).not.toContain(abbr);
      expect(FISCAL_BLOCKED).not.toContain(abbr);
    }
  });

  it("says the office has not published a note only after the adapter has run", () => {
    const read = { asOf: "2026-12-04T12:00:00Z" };
    expect(fiscalEmpty("ct", "Connecticut", read)).toBe(
      "Connecticut's Office of Fiscal Analysis (OFA) has not published a fiscal note for this bill.",
    );
    expect(fiscalEmpty("il", "Illinois", read)).toBe(
      "Illinois's General Assembly has not published a fiscal note for this bill.",
    );
    expect(fiscalEmpty("mi", "Michigan", read)).toBe(
      "Michigan's Legislature has not published a fiscal note for this bill.",
    );
    expect(fiscalEmpty("oh", "Ohio")).toBe(
      "Kestrel has not loaded fiscal notes from Ohio's Legislative Service Commission (LSC) yet.",
    );
  });
});
