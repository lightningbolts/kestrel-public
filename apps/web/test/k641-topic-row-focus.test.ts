// K-641: checking K-638 live on 2026-12-07, a saved row came back into view flush under the sticky
// header (the scroll margin sat on the row, but the headline is what scrolls into view), and Remove
// left focus on the page.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(join(__dirname, "../app/styles/controls.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const src = readFileSync(join(__dirname, "../app/w/[ws]/settings/alerts/TopicAlerts.tsx"), "utf8");

describe("topic alert focus", () => {
  it("puts the scroll margin on the element brought into view", () => {
    expect(src).toMatch(/\.topic-said`\)/);
    const margin = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find((m) => m[1]!.split(",").map((s) => s.trim()).includes(".topic-said") && /scroll-margin:/.test(m[2]!));
    expect(margin?.[2]).toMatch(/scroll-margin:\s*96px/);
  });

  it("moves focus to the next row, or the sentence box, after a removal", () => {
    expect(src).toMatch(/const next = list\[i \+ 1\] \?\? list\[i - 1\];/);
    expect(src).toMatch(/setSettle\(\(x\) => \(\{ key: next\?\.key \?\? null/);
  });
});
