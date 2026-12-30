// K-766 motion: the new outcome and download lines reuse the drawer's ask-rise, and the download
// bar moves only by transform: scaleX() from its left edge on --ease, never width. Reduced motion
// turns both off.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const CSS = readFileSync(join(__dirname, "..", "app/styles/controls.css"), "utf8");
const CLEAN = CSS.replace(/\/\*[\s\S]*?\*\//g, "");

function rule(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const found = new RegExp(`${escaped}[^{}]*\\{([^}]*)\\}`).exec(CLEAN);
  return found?.[1] ?? "";
}

describe("the on-device lines use the site's motion", () => {
  it("gives the outcome and download lines the existing ask-rise", () => {
    expect(CLEAN).toMatch(
      /\.ask-steps li,\s*\.ask-answer,\s*\.ask-download,\s*\.ask-outcome\s*\{\s*animation: ask-rise 160ms var\(--ease\);\s*\}/,
    );
  });

  it("moves the progress bar only by scaleX from the left, on --ease", () => {
    const bar = rule(".ask-download-bar");
    expect(bar).toContain("transform-origin: left");
    expect(bar).toContain("transform: scaleX(0)");
    expect(bar).toMatch(/transition:\s*transform\s+160ms\s+var\(--ease\)/);
    expect(bar).not.toMatch(/transition:[^;]*\b(width|height|top|left)\b/);
  });

  it("draws the bar with no reserved party, position, or support colour", () => {
    const bar = rule(".ask-download-bar");
    expect(bar).not.toMatch(/--(?:navy|amber|dem|rep|red|blue)[a-z0-9-]*\b/);
    expect(bar).toContain("var(--ink-2)");
  });

  it("stops both under reduced motion", () => {
    const blocks = [...CLEAN.matchAll(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/g)].map(
      (match) => match[1] ?? "",
    );
    const reduced = blocks.find((block) => block.includes(".ask-download-bar")) ?? "";
    expect(reduced).toContain(".ask-download");
    expect(reduced).toContain(".ask-outcome");
    expect(reduced).toContain(".ask-download-bar");
    expect(reduced).toMatch(/\.ask-download-bar\s*\{\s*transition: none;\s*\}/);
    expect(reduced).toContain("animation: none");
  });
});
