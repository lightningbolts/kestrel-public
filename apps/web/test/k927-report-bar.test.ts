// K-927: with the longer "What client guests can see" toggle, the report bar's buttons wrap instead
// of pushing a phone's page sideways.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

describe("the report bar's buttons", () => {
  it("wrap onto a second line", () => {
    const css = readFileSync(join(__dirname, "..", "app", "styles", "controls.css"), "utf8");
    expect(css).toMatch(/\.pdf-bar \.row-forms \{[^}]*flex-wrap: wrap;/);
  });
});
