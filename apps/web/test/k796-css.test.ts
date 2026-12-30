// K-796: the page chip is one control-height pill above the composer, on one line with an ellipsis,
// and its removal animates only opacity and transform on the site's curve. Reduced motion stops it,
// and its reserved row keeps the conversation still.
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

function rule(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?:^|\\n)\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? "";
}

describe("the page context chip's size", () => {
  it("takes its height from --control-h-sm", () => {
    expect(rule(".ask-page-context")).toMatch(/min-height:\s*var\(--control-h-sm\)/);
    expect(rule(".ask-page-chip")).toMatch(/height:\s*var\(--control-h-sm\)/);
  });

  it("keeps the row reserved while the chip is removed", () => {
    expect(rule(".ask-page-context")).toMatch(/min-height:\s*var\(--control-h-sm\)/);
  });

  it("stays on one line with an ellipsis", () => {
    expect(rule(".ask-page-chip")).toMatch(/white-space:\s*nowrap/);
    expect(rule(".ask-page-chip")).toMatch(/max-width:\s*100%/);
    expect(rule(".ask-page-title")).toMatch(/overflow:\s*hidden/);
    expect(rule(".ask-page-title")).toMatch(/text-overflow:\s*ellipsis/);
    expect(rule(".ask-page-title")).toMatch(/white-space:\s*nowrap/);
  });

  it("uses a type token for its text, never a raw pixel size", () => {
    for (const selector of [".ask-page-chip", ".ask-page-title", ".ask-page-remove"]) {
      expect(rule(selector), selector).not.toMatch(/font-size:\s*[\d.]+px/);
    }
  });
});

describe("removing the chip", () => {
  it("fades and shrinks it on --ease with opacity and transform only", () => {
    const transition = rule(".ask-page-chip");
    expect(transition).toMatch(/transition:[^;]*opacity[^;]*var\(--ease\)/);
    expect(transition).toMatch(/transition:[^;]*transform[^;]*var\(--ease\)/);
    expect(transition).not.toMatch(/transition:[^;]*(width|height|margin|padding|top|left|right|bottom)/);
    const removed = rule('.ask-page-context[data-removed] .ask-page-chip');
    expect(removed).toMatch(/opacity:\s*0/);
    expect(removed).toMatch(/transform:\s*scale/);
  });

  it("is covered by reduced motion", () => {
    const blocks = [...css.matchAll(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/g)].map((match) => match[1] ?? "");
    const reduced = blocks.find((block) => block.includes(".ask-page-chip")) ?? "";
    expect(reduced).toContain(".ask-page-chip");
    expect(reduced).toContain("transition: none");
  });
});
