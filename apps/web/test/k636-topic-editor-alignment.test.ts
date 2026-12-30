import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// K-636: live on 2026-12-07 the topic editor's "Also search bill text" checkbox sat above its label
// (a block rule for field headings caught label.check), and "Jurisdictions" sat 12 px below
// "Keywords" (span.label keeps the global 12 px top margin).
const css = readFileSync(join(__dirname, "../app/styles/controls.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => [m[1]!.trim(), m[2]!] as const);

describe("topic editor fields", () => {
  it("never turns a checkbox label into a block", () => {
    for (const [sel, body] of rules) {
      if (!sel.includes(".topic-fields") || !/display:\s*block/.test(body)) continue;
      for (const one of sel.split(",").map((s) => s.trim())) {
        if (/>\s*label\b/.test(one)) expect(one).toMatch(/label:not\(\.check\)/);
      }
    }
  });

  it("starts the jurisdiction heading flush with the keyword heading", () => {
    const rule = rules.find(([sel]) => sel === ".topic-fields .field > .label");
    expect(rule?.[1]).toMatch(/margin-top:\s*0/);
  });
});
