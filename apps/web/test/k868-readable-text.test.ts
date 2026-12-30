// K-868: text stays at full strength and on the type scale. The token test (K-377) checks each text
// color against each surface, but a rule that fades an element with opacity lowers that contrast
// after the fact: the Ask code block's Copy label in muted at 80% read 3.4:1, under the 4.5:1 floor
// (design spec section 9). A fade is allowed only where the text is disabled, busy, or not text.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const mapCss = readFileSync(join(WEB, "components/map/map.css"), "utf8");
const stripComments = (s: string) => s.replace(/\/\*[\s\S]*?\*\//g, "");

/** Selectors of rules that set an opacity strictly between 0 and 1. */
function partialFades(css: string): string[] {
  const out: string[] = [];
  for (const m of stripComments(css).matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const v = /(?:^|[;\s])opacity:\s*([\d.]+)/.exec(m[2]!);
    if (!v) continue;
    const n = Number(v[1]);
    if (n > 0 && n < 1) out.push(m[1]!.trim().split("\n").pop()!.trim());
  }
  return out;
}

// Disabled controls (WCAG exempts them), a list redrawing under aria-busy, a date range that is off
// (its fields are disabled too), a folder tree waiting on a move, and an SVG block under the pointer.
const ALLOWED = /disabled|aria-busy|data-off|data-pending|:hover rect/;

describe("readable text", () => {
  it("fades text with opacity only when it is disabled, busy, or not text", () => {
    const fades = [...partialFades(siteCss()), ...partialFades(mapCss)];
    expect(fades.filter((s) => !ALLOWED.test(s))).toEqual([]);
  });

  it("shows the code block's Copy label at full strength", () => {
    const rule = /\.ask-code-copy \{([^}]*)\}/.exec(stripComments(siteCss()))?.[1] ?? "";
    expect(rule).toContain("color: var(--muted)");
    expect(rule).not.toMatch(/opacity/);
  });

  it("sets the map's credits on the type scale", () => {
    const sizes = [...stripComments(mapCss).matchAll(/font-size:\s*([^;}]+)/g)].map((m) => m[1]!.trim());
    expect(sizes.filter((s) => !/^var\(--text-/.test(s) && s !== "inherit")).toEqual([]);
  });
});
