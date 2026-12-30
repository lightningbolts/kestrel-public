// K-448: a dialog that is in the page but not shown does not take the keyboard. The public site
// menu (SiteMenu) keeps its panel, role="dialog" aria-modal="true", inside a closed <details>, so
// before K-448 every public page read as having a modal open and ignored /, ?, J, K and G
// (seen in production 2026-12-04 on /bills).
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { MODAL_SELECTOR, modalOpen } from "@/lib/keys";

type Fake = { shown: boolean };
function root(matches: Fake[]) {
  return {
    querySelectorAll(selector: string) {
      expect(selector).toBe(MODAL_SELECTOR);
      return matches.map((m) => ({ getClientRects: () => (m.shown ? [{}] : []) }));
    },
  };
}

describe("modalOpen", () => {
  it("ignores a modal that is in the page but hidden, as the closed site menu is", () => {
    expect(modalOpen(root([{ shown: false }]))).toBe(false);
  });

  it("counts a shown dialog or modal", () => {
    expect(modalOpen(root([{ shown: false }, { shown: true }]))).toBe(true);
  });

  it("is false with nothing matching", () => {
    expect(modalOpen(root([]))).toBe(false);
  });

  it("is what both key listeners ask, not a bare querySelector", () => {
    for (const f of ["components/Keyboard.tsx", "components/DiffView.tsx"]) {
      const src = readFileSync(new URL(`../${f}`, import.meta.url), "utf8");
      expect(src).toContain("modalOpen(document)");
      expect(src).not.toMatch(/document\.querySelector\(MODAL_OPEN\)/);
    }
  });
});
