// K-612 (decision 0638): above 640 px the map legend is a details element left closed (it folds
// on phones), so its body must show without the open attribute. Browsers hide a closed details'
// content through ::details-content (content-visibility: hidden) whatever the body's display, and
// in production the desktop legend was an empty card until that was opened too.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const css = readFileSync(new URL("../components/map/map.css", import.meta.url), "utf8");

function block(query: string): string {
  const at = css.indexOf(`@media ${query} {`);
  expect(at, query).toBeGreaterThanOrEqual(0);
  let depth = 0;
  for (let i = css.indexOf("{", at); i < css.length; i++) {
    if (css[i] === "{") depth++;
    if (css[i] === "}" && --depth === 0) return css.slice(at, i + 1);
  }
  return "";
}

describe("the map legend on wider screens (K-612)", () => {
  const wide = block("(min-width: 641px)");

  it("opens a closed legend's content, not only its body's display", () => {
    expect(wide).toMatch(/\.kmap-legend::details-content\s*\{\s*content-visibility:\s*visible;\s*\}/);
    expect(wide).toContain(".kmap-legend > .kmap-legend-body { display: grid; }");
  });

  it("leaves the phone legend folded", () => {
    expect(block("(max-width: 640px)")).not.toContain("details-content");
  });
});
