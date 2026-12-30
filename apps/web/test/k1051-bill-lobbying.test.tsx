// K-1051 kept main's wording when it put the bill's lobbying section in one move: a filing's label ends
// where the filing does (K-996), and each legislature's own word for a filing is used (K-1006).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { BillLobbyingTable } from "@/components/lobbying/BillLobbying";

const filing = (i: number, start: string, end: string) => ({ key: "f1", filer: "Dana Ortiz", url: `https://example.org/${i}`, start, end });
const table = (place: string, filings: ReturnType<typeof filing>[]) =>
  renderToStaticMarkup(
    <BillLobbyingTable
      place={place as never}
      data={{ place, placeName: place, orgs: [{ orgId: "o1", name: "Acme Health", first: filings[0]!.start, last: filings[0]!.start, filingCount: filings.length, filings }], total: 1, page: 1, size: 25 } as never}
    />,
  ).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

describe("the bill's lobbying table", () => {
  it("ends a New York report's label where the report ends", () => {
    const text = table("ny", [filing(1, "2026-03-01", "2026-04-30"), filing(2, "2026-01-01", "2026-02-28")]);
    expect(text).toContain("January to February 2026");
    expect(text).not.toContain("January to June");
  });
  it("calls Iowa's filings declarations, never reports or filings", () => {
    const text = table("ia", [filing(1, "2026-02-01", "2026-02-28"), filing(2, "2026-01-01", "2026-01-31")]);
    expect(text).toContain("Declarations");
    expect(text).toContain("2 declarations");
    expect(text).toContain("Show all 2 declarations");
    expect(text).not.toMatch(/reports?\b|filings?\b/i);
  });
  it("keeps the usual words elsewhere", () => {
    const text = table("wa", [filing(1, "2026-02-01", "2026-02-28"), filing(2, "2026-01-01", "2026-01-31")]);
    expect(text).toContain("Filings");
    expect(text).toContain("2 reports");
  });
});
