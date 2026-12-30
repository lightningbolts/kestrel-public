// K-610: on a phone or tablet, a section under a stacked .pp-cols block (the person page's voting
// record, a committee's members in the chamber) must take the full width. The desktop rule for
// .pp-cols + .band-main is more specific than the small-screen reset, so it squeezed the section to
// 0 px at 375 px and 360 px at 768 px in production (2026-12-07).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(join(__dirname, "../app/globals.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

/** The body of the first `@media (max-width: 900px)` block that mentions .band-main. */
function smallScreenBlock(): string {
  let from = 0;
  for (;;) {
    const at = css.indexOf("@media (max-width: 900px)", from);
    if (at < 0) return "";
    let depth = 0;
    let i = css.indexOf("{", at);
    const start = i;
    for (; i < css.length; i++) {
      if (css[i] === "{") depth++;
      else if (css[i] === "}" && --depth === 0) break;
    }
    const body = css.slice(start + 1, i);
    if (body.includes(".band-main")) return body;
    from = i;
  }
}

describe("a section under a stacked column block takes the full width on small screens", () => {
  it("resets both band-main widths, the .pp-cols one by name", () => {
    const block = smallScreenBlock();
    const rule = block.match(/([^{}]+)\{\s*max-width:\s*none;?\s*\}/);
    expect(rule, block).not.toBeNull();
    const selectors = rule![1]!.split(",").map((s) => s.trim());
    expect(selectors).toContain(".bands > .band-main");
    expect(selectors).toContain(".bands > .pp-cols + .band-main");
  });
});
