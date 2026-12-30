// The bill filters stay inside their panel on a 320 px phone (UI test 2026-11-25): the filter
// grid's one column may shrink below its widest field, and the date pair shrinks with it.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
const rule = (selector: string) => {
  const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return [...css.matchAll(new RegExp(`(?:^|\\n)${esc} \\{([^}]*)\\}`, "g"))].map((m) => m[1]!).join(";");
};

describe("filters on a phone", () => {
  it("lets the filter grid's column shrink to the panel", () => {
    expect(rule(".filters")).toMatch(/grid-template-columns:\s*minmax\(0, 1fr\)/);
  });

  it("keeps each field and the date pair within the panel", () => {
    expect(rule(".filter-fields .field")).toMatch(/max-width:\s*100%/);
    expect(rule(".filter-fields .field")).toMatch(/min-width:\s*0/);
    // K-722: the date picker's wrapper holds the field's place in the row, so it carries the sizes.
    expect(rule(".date-pick")).toMatch(/flex:\s*0 1 156px/);
    // Outside a pair, never narrower than its mm/dd/yyyy placeholder needs in any system font (K-922).
    expect(rule(".date-pick")).toMatch(/min-width:\s*156px/);
    // K-946: a pair sits side by side where both fit and wraps where they do not. The 120 px basis
    // holds a full date (78 px) beside the calendar button (28 px) and the 8 px inset.
    expect(rule(".date-range")).toMatch(/display:\s*flex/);
    expect(rule(".date-range")).toMatch(/flex-wrap:\s*wrap/);
    expect(rule(".date-range .date-pick")).toMatch(/flex:\s*1 1 120px/);
    expect(rule(".date-range .date-pick")).toMatch(/max-width:\s*100%/);
    for (const file of ["FloorVoteFilters", "HearingFilters", "BillFilters"]) {
      const source = readFileSync(join(__dirname, `../components/${file}.tsx`), "utf8");
      expect(source, file).toContain('<span className="date-range">');
    }
  });
});
