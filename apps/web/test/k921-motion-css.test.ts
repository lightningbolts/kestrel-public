// K-921: persistent-element transitions dissolve the new-activity highlight and seat-chart
// committee isolation smoothly, and both are disabled under prefers-reduced-motion: reduce.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const APP = join(WEB, "app");
const globals = readFileSync(join(APP, "globals.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const votes = readFileSync(join(APP, "styles", "votes.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

function rulesFor(text: string, selector: string): string[] {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return [...text.matchAll(new RegExp(`(?:^|\\n)\\s*${escaped}\\s*\\{([^}]*)\\}`, "g"))].map((m) => m[1] ?? "");
}

describe("the persistent highlight host", () => {
  it("puts the highlight dissolve transition on .bill-no, not only on .hl", () => {
    const billNo = rulesFor(globals, ".bill-no").join("\n");
    expect(billNo).toMatch(/transition:\s*background-color 280ms ease, box-shadow 280ms ease/);
    expect(rulesFor(globals, ".hl").join("\n")).not.toMatch(/transition:/);
  });

  it("disables the bill-number transition under reduced motion", () => {
    expect(globals).toMatch(/@media \(prefers-reduced-motion: reduce\) \{\s*\.bill-no \{ transition: none; \}\s*\}/);
    expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\) \{[^}]*transition: none/);
  });
});

describe("the seat-chart committee isolation", () => {
  it("transitions seat-circle opacity in votes.css", () => {
    expect(rulesFor(votes, ".seat-svg circle").join("\n")).toMatch(/transition:\s*opacity 180ms ease/);
  });

  it("disables the seat-circle transition under reduced motion", () => {
    expect(votes).toMatch(/@media \(prefers-reduced-motion: reduce\) \{\s*\.seat-svg circle \{ transition: none; \}\s*\}/);
  });
});

describe("K-921 review fixes", () => {
  it("gives the toast action a 44 px minimum height at 900 px and below", () => {
    expect(globals).toMatch(/@media \(max-width: 900px\) \{\s*\.toast-action \{[^}]*min-height:\s*44px;[^}]*\}\s*\}/);
  });

  it("hides script-only enhancement buttons without scripts", () => {
    expect(globals).toMatch(/@media \(scripting: none\) \{[^}]*\.js-only[^}]*display:\s*none[^}]*\}/);
    for (const selector of [".hunk-copy", ".toast-action", ".pdf-guest-toggle", ".copy-btn"]) {
      expect(globals).toMatch(/@media \(scripting: none\) \{[^}]*display:\s*none/);
      expect(globals.slice(globals.indexOf("@media (scripting: none)"), globals.indexOf("}", globals.indexOf("@media (scripting: none)")))).toContain(selector);
    }
  });
});
