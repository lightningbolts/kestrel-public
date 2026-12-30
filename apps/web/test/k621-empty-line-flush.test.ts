// K-621 (decision 0646): an empty-state line under a heading lines up with the heading. Only an
// empty state that is a box, or sits in one, takes box padding. The owner saw "No votes on this bill
// yet." sitting 20 px in from the Votes heading on 2026-12-07, left over from K-613 dropping the box.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = (f: string) => readFileSync(join(__dirname, "..", "app", f), "utf8");

/** Every rule body whose selector list is exactly `selector`, at any nesting. */
function bodies(source: string, selector: string): string[] {
  const out: string[] = [];
  const flat = source.replace(/\/\*[\s\S]*?\*\//g, "");
  for (const m of flat.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (m[1]!.trim() === selector) out.push(m[2]!);
  }
  return out;
}

describe("a bare empty-state line has no box padding (K-621)", () => {
  it("the base .empty rule sets no padding", () => {
    const base = bodies(css("globals.css"), ".empty");
    expect(base.length).toBe(1);
    expect(base[0]).not.toMatch(/padding/);
  });

  // K-628 (decision 0652) took the card off every box, so no empty state is inset any more: a
  // boxed one lines up with its heading like a bare one.
  it("no rule pads an empty state, boxed or not", () => {
    expect(bodies(css("globals.css"), ":is(.box.empty, .box .empty)")).toEqual([]);
  });

  it("the narrow-screen rule never pads an empty state or a box", () => {
    const util = css("styles/utilities.css").replace(/\/\*[\s\S]*?\*\//g, "");
    const narrow = util.match(/@media \(max-width: 640px\) \{([^{}]*)\{/)?.[1] ?? "";
    expect(narrow).not.toMatch(/\.empty/);
    expect(narrow.split(",").map((s) => s.trim())).toContain(".pad:not(.box)");
  });
});
