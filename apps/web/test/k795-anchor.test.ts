// K-795: the dialog grows from the Ask button. Its top is 8 px below the button's bottom and its
// right edge lines up with the button's right edge, at least 16 px from either side of the screen;
// every resize while it is open places it again.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ASK_ANCHOR_EDGE, ASK_ANCHOR_GAP, anchorStyle, defaultSidebarOpen } from "@/lib/assistant/client/anchor";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

describe("the anchor under the Ask button", () => {
  it("puts the top 8 px below the button and the right edge on the button's", () => {
    const style = anchorStyle({ right: 900, bottom: 64 }, 1000);
    expect(ASK_ANCHOR_GAP).toBe(8);
    expect(style).toEqual({ "--ask-anchor-top": "72px", "--ask-anchor-right": "100px" });
  });

  it("keeps 16 px from either side when the button sits on an edge", () => {
    expect(anchorStyle({ right: 999, bottom: 60 }, 1000)["--ask-anchor-right"]).toBe("16px");
    expect(anchorStyle({ right: 0, bottom: 60 }, 1000)["--ask-anchor-right"]).toBe("984px");
    expect(ASK_ANCHOR_EDGE).toBe(16);
  });

  it("never puts the top above the viewport", () => {
    expect(anchorStyle({ right: 900, bottom: 0 }, 1000)["--ask-anchor-top"]).toBe("8px");
  });
});

describe("the sidebar's default", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("opens only where two columns fit (768 px and above)", () => {
    vi.stubGlobal("window", { matchMedia: (query: string) => ({ matches: query.includes("min-width: 768px") }) });
    expect(defaultSidebarOpen()).toBe(true);
    vi.stubGlobal("window", { matchMedia: () => ({ matches: false }) });
    expect(defaultSidebarOpen()).toBe(false);
  });
});

describe("the hook", () => {
  it("places on open and on every resize while open", () => {
    const helper = read("lib/assistant/client/anchor.ts");
    expect(helper).toContain("getBoundingClientRect()");
    expect(helper).toContain('addEventListener("resize", place)');
    expect(helper).toContain('removeEventListener("resize", place)');
  });

  it("is used by the loaded dialog and the first-open shell", () => {
    for (const path of ["components/assistant/Drawer.tsx", "components/assistant/DrawerShell.tsx"]) {
      expect(read(path), path).toContain("useAskAnchor(");
      expect(read(path), path).toContain("style={anchorStyle}");
    }
  });
});
