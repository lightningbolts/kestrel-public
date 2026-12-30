// K-613 finding F22: the embed summary keeps its drawn size but takes a 44 px tap layer at 900 px
// and below, like the other small text controls.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const read = (path: string) => readFileSync(join(__dirname, "..", path), "utf8");

/** The slice of CSS from the 900 px media query that holds the tap layer. */
function tapLayerRule(css: string): string {
  let at = -1;
  while ((at = css.indexOf("@media (max-width: 900px)", at + 1)) >= 0) {
    const block = css.slice(at, at + 900);
    if (block.includes(".embed-toggle")) return block;
  }
  return "";
}

describe("the embed summary's tap layer (F22)", () => {
  it("is the embed summary's own class in the markup", () => {
    expect(read("components/WeighIn.tsx")).toContain('<summary className="note embed-toggle">Embed this box on your site</summary>');
  });

  it("is part of the 900 px rule that gives small controls a 44 px hit area", () => {
    const rule = tapLayerRule(read("app/styles/controls.css"));
    expect(rule).toMatch(/\.btn\.link,\s*\.source-toggle-row,\s*\.fold-btn,\s*\.embed-toggle\s*\{[^}]*position:\s*relative/);
    expect(rule).toMatch(
      /\.btn\.link::after,\s*\.source-toggle-row::after,\s*\.fold-btn::after,\s*\.embed-toggle::after\s*\{[^}]*top:\s*calc\(50% - 22px\)/,
    );
  });
});
