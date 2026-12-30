// K-623 (decision 0648): with the compare bar on the page, the public header is solid, so redline
// text never shows through it in the strip just above the bar (owner screenshot, 2026-12-07).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(join(__dirname, "..", "app", "globals.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

function body(selector: string): string {
  for (const m of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) if (m[1]!.trim() === selector) return m[2]!;
  return "";
}

describe("the header over the compare bar (K-623)", () => {
  it("is solid and unblurred when a compare bar is on the page", () => {
    const solid = body("html:has(.diff-bar) .pub-nav::before");
    expect(solid).toMatch(/background:\s*var\(--bg\)/);
    expect(solid).toMatch(/(^|;)\s*backdrop-filter:\s*none/);
  });

  it("stays translucent everywhere else", () => {
    expect(body(".pub-nav::before")).toMatch(/background:\s*var\(--header-bg\)/);
  });

  it("the compare bar sticks at the header's full height", () => {
    expect(css).toMatch(/html:has\(\.pub-nav\)\s*\{\s*--sticky-top:\s*57px;/);
  });
});
