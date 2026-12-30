// K-377 (decision 0447): the redesign's type scale, page frame, header, controls, and motion, as the
// stylesheet sets them.
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const css = siteCss();
const rule = (selector: string) => {
  const at = css.indexOf(`\n${selector} {`);
  return at < 0 ? "" : css.slice(at, css.indexOf("}", at));
};
const NARROW = css.match(/@media \(max-width: 900px\) \{\s*:root \{[^}]*\}/)?.[0] ?? "";

describe("K-377 type scale", () => {
  it("sets the wide sizes", () => {
    for (const [t, v] of [["title", 56], ["section", 36], ["sub", 22], ["display", 44], ["lede", 18], ["body", 15], ["row", 14.5], ["small", 13.5]])
      expect(css).toMatch(new RegExp(`--text-${t}: ${v}px;`));
  });

  it("steps titles, sections, figures, and ledes down at 900 px and below", () => {
    for (const [t, v] of [["title", 36], ["section", 28], ["display", 36], ["lede", 17]]) expect(NARROW).toContain(`--text-${t}: ${v}px;`);
  });

  it("sets the title's line height and spacing, the lede in the second ink, and tabular figures", () => {
    expect(rule("h1")).toContain("line-height: 1.06; letter-spacing: -0.02em");
    expect(rule(".k-lede")).toContain("color: var(--ink-2)");
    expect(rule(".lede")).toContain("color: var(--ink-2)");
    expect(css).toMatch(/body \{[^}]*font-variant-numeric: tabular-nums/);
  });
});

describe("K-377 page frame", () => {
  it("uses 28 px gutters and 80 px bands, 16 and 48 when narrow", () => {
    expect(css).toContain("--gutter: 28px;");
    expect(css).toContain("--section-gap: 80px;");
    expect(NARROW).toContain("--gutter: 16px;");
    expect(NARROW).toContain("--section-gap: 48px;");
    expect(rule(".page")).toContain("max-width: 1240px");
    expect(css).toMatch(/\.band, \.k-band \{ background: var\(--raised\); \}/);
  });

  it("keeps the header sticky, translucent, blurred, and 56 px tall", () => {
    const head = rule(".pub-nav");
    expect(head).toContain("position: sticky; top: 0;");
    expect(head).toContain("border-bottom: 1px solid var(--header-line)");
    // The fill and blur sit on a layer behind the header's contents (K-433, decision 0491): on the
    // header itself, Safari drew the open Menu card as see-through.
    const layer = rule(".pub-nav::before");
    expect(layer).toContain("background: var(--header-bg)");
    expect(layer).toContain("backdrop-filter: saturate(1.4) blur(14px)");
    expect(head).not.toContain("backdrop-filter");
    expect(rule(".pub-nav nav")).toContain("min-height: 56px");
    expect(rule(".brand-mark")).toContain("var(--navy)"); // the mark is the brand (K-1171)
  });

  it("hides the search key hint below 1,024 px, as the workspace bar does (K-1083)", () => {
    expect(css).toMatch(/@media \(max-width: 1023px\) \{\s*\.pub-nav \.search-btn kbd \{ display: none; \}/);
  });

  it("puts a section's heading and source on one baseline row that wraps", () => {
    expect(css).toMatch(/\.section-head, \.k-head \{ display: flex; flex-wrap: wrap; align-items: baseline;/);
  });
});

describe("K-377 controls", () => {
  it("makes controls 44 px pills, small ones 44 px at touch widths", () => {
    expect(css).toContain("--control-h: 44px;");
    expect(NARROW).toContain("--control-h-sm: 44px;");
    expect(rule(".btn")).toContain("border-radius: 999px");
    expect(css).toMatch(/\.seg \{[^}]*background: var\(--track\);[^}]*border-radius: 22px;/);
    expect(css).toMatch(/@media \(max-width: 900px\) \{ \.seg a, \.seg button \{ min-height: 44px; \} \}/);
  });

  it("draws the themed chevron on native selects and keeps a visible focus ring", () => {
    expect(css).toMatch(/select:not\(\[multiple\], \.sel-native\) \{[^}]*var\(--caret\)/);
    expect(css).toMatch(/\n:focus-visible \{ outline: 2px solid var\(--navy\); outline-offset: 2px; \}/);
    expect(css).not.toMatch(/:focus-visible \{[^}]*outline: (0|none)/);
  });

  it("raises the selected segment instead of inverting it", () => {
    expect(rule('.seg a[aria-current="page"]')).toContain("background: var(--raised); color: var(--ink); box-shadow: var(--shadow-raise)");
    expect(rule('.seg button[aria-pressed="true"]')).toContain("background: var(--raised)");
  });
});

describe("K-377 motion", () => {
  it("animates only where scroll timelines work, and never under reduced motion", () => {
    expect(css).toMatch(/@supports \(animation-timeline: view\(\)\) \{\s*\.k-rise \{[^}]*animation-timeline: view\(\);/);
    // Reduced motion stops every animation, this one included.
    // K-473: the rule names ::before and ::after too, which * does not reach (the sliding highlights).
    expect(css).toContain("@media (prefers-reduced-motion: reduce) { *, ::before, ::after { transition: none !important; animation: none !important; } }");
    expect(css.indexOf("@supports (animation-timeline: view())")).toBeGreaterThan(-1);
    expect(css.match(/animation-timeline: view\(\);/g)?.length).toBe(1);
  });
});

describe("K-377 segmented control", () => {
  // The owner, 2026-12-02: a segmented control never wraps into rows. Its segments share one row
  // at equal widths, and a long label may take two lines inside its segment.
  it("keeps every segment on one row at equal widths", () => {
    expect(css).toMatch(/\n\.seg \{ display: inline-grid; grid-auto-flow: column; grid-auto-columns: minmax\(0, 1fr\); max-width: 100%/);
    expect(rule(".k-seg")).toMatch(/grid-auto-flow: column; grid-auto-columns: 1fr/);
    expect(css).not.toMatch(/\.seg[^{]*\{[^}]*flex-wrap: wrap/);
  });

  it("lets a long label take a second line inside its segment", () => {
    expect(rule(".seg > a, .seg > button")).toMatch(/min-width: 0;[^}]*white-space: normal; text-wrap: balance/);
  });
});
