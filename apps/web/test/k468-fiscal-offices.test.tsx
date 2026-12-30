// K-468 (decision 0521): ten more legislatures' fiscal notes are links their state adapters already
// read. Each office is listed with the adapter whose runs date the panel, so a bill with no note
// says the office has not published one only after that adapter has run.
import { describe, expect, it } from "vitest";
import { FISCAL_BLOCKED, FISCAL_NONE, FISCAL_READ, fiscalEmpty } from "@/lib/data/fiscalNotes";
import { sourceName } from "@/lib/sources";

const ADAPTERS: Record<string, string> = {
  pa: "pa-palegis",
  ia: "ia-legis",
  la: "la-legis",
  ne: "ne-legislature",
  ky: "ky-lrc",
  ks: "ks-kslegislature",
  de: "de-legis",
  id: "id-legislature",
  nm: "nm-nmlegis",
  mo: "mo-legislature",
};

describe("fiscal note links from ten more state adapters", () => {
  it("lists each office with the adapter that reads its links", () => {
    for (const [abbr, adapter] of Object.entries(ADAPTERS)) {
      expect(FISCAL_READ[abbr]?.adapter).toBe(adapter);
      expect(sourceName(adapter)).not.toBe(adapter);
      expect(FISCAL_NONE).not.toContain(abbr);
      expect(FISCAL_BLOCKED).not.toContain(abbr);
    }
  });

  it("says the office has not published a note only after the adapter has run", () => {
    expect(fiscalEmpty("pa", "Pennsylvania", { asOf: "2026-12-04T12:00:00Z" })).toBe(
      "Pennsylvania's General Assembly has not published a fiscal note for this bill.",
    );
    expect(fiscalEmpty("ks", "Kansas")).toBe("Kestrel has not loaded fiscal notes from Kansas's Division of the Budget yet.");
  });
});
