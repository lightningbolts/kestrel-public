// K-87 (UI test 2026-11-25, N-02; decision 0130): "failed" is plum in light mode and magenta in
// dark mode, so red means only Republican.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const css = siteCss();
const spec = readFileSync(join(__dirname, "..", "..", "..", "docs/spec/design-spec.md"), "utf8");

const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255) as [number, number, number];
function luminance(hex: string): number {
  const [r, g, b] = rgb(hex).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}
const ratio = (a: string, b: string) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
};
function hue(hex: string): number {
  const [r, g, b] = rgb(hex);
  const max = Math.max(r, g, b);
  const d = max - Math.min(r, g, b);
  const h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return (h * 60 + 360) % 360;
}
const gap = (a: number, b: number) => Math.min(Math.abs(a - b), 360 - Math.abs(a - b));
const light = (name: string) => css.match(new RegExp(`--${name}: (#[0-9a-f]{6});`))![1]!;

describe("the failed color is not a party color (N-02)", () => {
  it("light --bad is plum, well away from party red and blue", () => {
    const bad = light("bad");
    expect(bad).toBe("#86198f");
    for (const party of ["rep", "rep-ink", "dem", "dem-ink"]) {
      expect(gap(hue(bad), hue(light(party))), `--bad against --${party}`).toBeGreaterThanOrEqual(60);
    }
  });

  it("reads as text on every light background", () => {
    for (const bg of ["bg", "surface", "raised", "sunk"]) {
      expect(ratio(light("bad"), light(bg)), `--bad on --${bg}`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("dark --bad stays magenta, the same hue family, and the spec says so", () => {
    const dark = [...css.matchAll(/--bad: (#[0-9a-f]{6});/g)].map((m) => m[1]).slice(1);
    expect(dark.length).toBeGreaterThan(0);
    for (const d of dark) {
      expect(d).toBe("#e879f9");
      expect(gap(hue(d!), hue(light("bad")))).toBeLessThan(30);
    }
    expect(spec).toContain("| #166534 / #86198F / #9A4A06 | #4ADE80 / #E879F9 / #D6A77A |");
  });
});
