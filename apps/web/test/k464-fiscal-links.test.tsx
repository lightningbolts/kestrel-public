// K-464 (decision 0517): Maryland's and New Jersey's fiscal notes are links the state adapters read
// from the bill page and the text database. The panel heads each "Fiscal note" with the version the
// source names, links to the official note, and, once the adapter has run, says the office has not
// published one for a bill without a note.
import { describe, expect, it } from "vitest";
import { packageHeading } from "@/components/FiscalNotes";
import { FISCAL_READ, fiscalEmpty } from "@/lib/data/fiscalNotes";
import { sourceName } from "@/lib/sources";

const read = { asOf: "2026-12-04T12:00:00Z" };

describe("Maryland and New Jersey fiscal note links", () => {
  it("names each office and cites the adapter that reads its links", () => {
    expect(FISCAL_READ.md).toEqual({ office: "Department of Legislative Services (DLS)", adapter: "md-mgaleg" });
    expect(FISCAL_READ.nj).toEqual({ office: "Office of Legislative Services (OLS)", adapter: "nj-njleg-bills" });
    expect(sourceName("md-mgaleg")).toBe("the Maryland General Assembly's website");
    expect(sourceName("nj-njleg-bills")).toBe("the New Jersey Legislature's bill database");
  });

  it("says the office has not published a note only after the adapter has run", () => {
    expect(fiscalEmpty("md", "Maryland", read)).toBe(
      "Maryland's Department of Legislative Services (DLS) has not published a fiscal note for this bill.",
    );
    expect(fiscalEmpty("nj", "New Jersey")).toBe("Kestrel has not loaded fiscal notes from New Jersey's Office of Legislative Services (OLS) yet.");
  });

  it("heads a link with the version the source names, or plainly", () => {
    const base = { status: "published" as const, proposed: false, amendment: null };
    expect(packageHeading({ ...base, versionLabel: "Revised", source: "md-dls" })).toBe("Fiscal note: Revised");
    expect(packageHeading({ ...base, versionLabel: "", source: "md-dls" })).toBe("Fiscal note");
    expect(packageHeading({ ...base, versionLabel: "1R ACS", source: "nj-ols" })).toBe("Fiscal note: 1R ACS");
  });
});
