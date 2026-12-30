// K-75 (decision 0081): text meets 4.5 to 1 in both themes, and a click does not move the page.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { skeletonFor } from "@/lib/page-loading";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const css = siteCss();

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}
const ratio = (a: string, b: string) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
};
/** The first value of a token in the light :root block. */
const light = (name: string) => css.match(new RegExp(`--${name}: (#[0-9a-f]{6});`))![1]!;

describe("text contrast", () => {
  it("gives party and oppose text 4.5 to 1 on the light sunk and page colors", () => {
    for (const t of ["dem-ink", "rep-ink", "ind-ink", "amber-ink", "muted"]) {
      for (const bg of ["sunk", "bg", "surface"]) expect(ratio(light(t), light(bg)), `${t} on ${bg}`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("draws party and oppose text with the ink tokens", () => {
    expect(css).toContain(".dem { color: var(--dem-ink); }");
    expect(css).toContain(".rep { color: var(--rep-ink); }");
    expect(css).toContain(".ind { color: var(--ind-ink); }");
    expect(css).toContain(".pos-oppose { color: var(--amber-ink);");
  });

  it("never colors text with --faint", () => {
    expect(css).not.toMatch(/[^-]color: var\(--faint\)/);
    expect(read("components/Timeline.tsx")).not.toContain('fill="var(--faint)"');
  });
});

describe("controls that keep the page still", () => {
  it("keeps the scroll position on a view switch unless a caller asks", () => {
    expect(read("components/Segmented.tsx")).toContain("scroll = false,");
  });

  it("gives the reading-width pages' skeletons the same width (decision 0201)", () => {
    expect(skeletonFor("/reps")?.width).toBe("reading");
    // /find is now a 308 to /reps with no page of its own (K-598).
    expect(skeletonFor("/find")).toBeFalsy();
    expect(read("app/(public)/reps/(index)/page.tsx")).toContain('width={PAGE_WIDTHS["/reps"]}');
    expect(read("app/(public)/reps/(index)/page.tsx")).toContain('id="how-it-works"');
  });

  it("sizes the position menu and the address button to their longest label", () => {
    expect(read("components/PositionSelect.tsx")).toContain('<span className="sel-sizer">');
    expect(read("components/AddressForm.tsx")).toContain('<span className="label-swap">');
  });

  it("puts nothing under Follow: its alert is in its menu (K-1225)", () => {
    expect(css).not.toContain(".follow-alert-note");
  });
});

describe("summary coverage", () => {
  it("never reports a summary that missed the end of the text as 100%", async () => {
    const { coveredPercent } = await import("@/lib/format");
    expect(coveredPercent(48_000, 48_100)).toBe(99);
    expect(coveredPercent(24_000, 48_000)).toBe(50);
    expect(coveredPercent(1, 0)).toBe(0);
  });
});
