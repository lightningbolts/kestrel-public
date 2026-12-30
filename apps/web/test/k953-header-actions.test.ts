// K-953: opening something in a bill or vote header never squeezes the title, and every button in the
// header has one height. The "Citation" disclosure once took the whole row and left the title 0 px.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const read = (...p: string[]) => readFileSync(join(__dirname, "..", ...p), "utf8");
const css = read("app", "styles", "bills.css");

describe("bill and vote header actions", () => {
  it("caps the actions column, so the title always keeps at least 40% of the head", () => {
    const head = css.split("\n").find((l) => l.startsWith("main:has(.bill-page, .text-page) .head { margin-top"));
    expect(head).toContain("grid-template-columns: minmax(0, 1fr) fit-content(60%)");
  });
  it("shows one citation control when scripts run, and the text on its own line when it is open", () => {
    expect(css).toMatch(
      /@media \(scripting: enabled\) \{\s*\.head > \.actions > \.citation-fallback:not\(\[open\]\) \{ display: none; \}/,
    );
    expect(css).toMatch(/\.citation-fallback\[open\] \{ order: 1; flex: 1 1 100%; \}/);
  });
  it("opens the text when the browser refuses the clipboard", () => {
    const src = read("components", "CopyCitationButton.tsx");
    expect(src).toContain("setRefused(!copied)");
    expect(src).toContain('className="citation-fallback" open={refused}');
  });
  it("uses no small button in the bill, vote or saved-bill header controls", () => {
    for (const f of ["CopyCitationButton.tsx", "LocalShortlist.tsx"]) {
      expect(read("components", f)).not.toContain("btn small");
    }
  });
});
