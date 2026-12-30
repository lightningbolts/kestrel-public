// K-452: the hearings filter's Chamber control was cramped in the 270 px sidebar ("Both chambers"
// and "House of Representatives" each broke onto two lines). The hearings and bills filters now
// name chambers the same short way and size each segment to its label, still on one row (the
// owner's rule of 2026-12-02, test/k377-frame.test.ts).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { chamberShortName } from "@/lib/chambers";

const root = join(__dirname, "..");
const read = (f: string) => readFileSync(join(root, f), "utf8");

describe("the filters' chamber control", () => {
  it("names the chambers as the bills filter does", () => {
    expect(chamberShortName("House of Representatives")).toBe("House");
    const src = read("lib/data/public.ts");
    const menus = src.slice(src.indexOf("export async function hearingMenus"));
    expect(menus.slice(0, menus.indexOf("\n}\n"))).toContain("chamberShortName(c.name)");
  });

  it("sizes each filter segment to its label, on one row", () => {
    const css = read("app/styles/bills.css");
    expect(css).toMatch(/\n\.filter-fields \.seg \{ grid-auto-columns: auto; \}/);
    expect(css).not.toMatch(/\.filter-fields \.seg[^{]*\{[^}]*(flex-wrap: wrap|display: flex)/);
    for (const f of ["components/BillFilters.tsx", "components/HearingFilters.tsx"]) {
      expect(read(f)).toContain('<div className="filter-fields">');
    }
  });
});
