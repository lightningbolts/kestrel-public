import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// K-635: on desktop the /people Party switch split its width equally, so "All" sat in a pill as wide
// as "Independents and others". Each segment takes its label's width at every viewport width.
const css = readFileSync(join(__dirname, "../app/styles/people.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

function topLevel(src: string): string {
  let depth = 0;
  let out = "";
  let inMedia = false;
  for (let i = 0; i < src.length; i++) {
    const c = src[i]!;
    if (c === "@" && depth === 0) inMedia = true;
    if (c === "{") depth++;
    if (!inMedia) out += c;
    if (c === "}") {
      depth--;
      if (depth === 0) inMedia = false;
    }
  }
  return out;
}

describe("people filter switches", () => {
  it("size each segment to its label outside any media query", () => {
    const base = topLevel(css);
    const rule = [...base.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find((m) => m[1]!.trim() === ".people-filters .seg");
    expect(rule?.[2]).toMatch(/grid-auto-columns:\s*auto/);
  });
});
