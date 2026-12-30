// K-829: the first-open shell opens at the saved drawer size, so the loaded drawer replaces it in
// place. On 2026-12-13 the shell painted 958x641 and the drawer then jumped to the saved 835x536.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import { DrawerShell } from "@/components/assistant/DrawerShell";

const g = globalThis as { window?: unknown };

describe("the first-open shell", () => {
  afterEach(() => { delete g.window; });

  it("takes the saved size on its first paint", () => {
    // K-1027: above 768 px the shell is docked and takes the docked dialog's saved size.
    const store = new Map([["kestrel.assistant.dock-size", JSON.stringify({ width: 835, height: 536 })]]);
    g.window = {
      innerWidth: 1456,
      innerHeight: 747,
      matchMedia: (q: string) => ({ matches: q.includes("min-width"), media: q, addEventListener() {}, removeEventListener() {} }),
      localStorage: { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) },
    };
    const html = renderToStaticMarkup(<DrawerShell id="t" onClose={() => {}} />);
    expect(html).toMatch(/style="[^"]*width:835px;height:536px/);
  });

  it("keeps the default size on a phone", () => {
    g.window = {
      innerWidth: 390, innerHeight: 800,
      matchMedia: (q: string) => ({ matches: !q.includes("min-width"), media: q, addEventListener() {}, removeEventListener() {} }),
      localStorage: { getItem: () => JSON.stringify({ width: 835, height: 536 }), setItem() {} },
    };
    expect(renderToStaticMarkup(<DrawerShell id="t" onClose={() => {}} />)).not.toContain("width:835px");
  });
});
