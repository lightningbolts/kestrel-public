// K-434 (decision 0492): every workspace page at 375 px uses the shared gutter and has nothing wider
// than the window. Each page renders its content in .ws-area inside the one page frame, whose
// padding is the --gutter token (16 px at 375 px, 28 px at 1,280 px) as on the public pages; no
// workspace rule that applies at 375 px sets a width wider than the window's content box outside a
// box that scrolls on its own; and the picker's address and the tree's New list menu wrap instead
// of being cut off.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { declsFor, rulesAt, tokenAt } from "./k434-css";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

function pages(dir: string): string[] {
  const out: string[] = [];
  for (const f of readdirSync(join(WEB, dir))) {
    const p = join(dir, f);
    if (statSync(join(WEB, p)).isDirectory()) out.push(...pages(p));
    else if (f === "page.tsx") out.push(p);
  }
  return out;
}

// A page that renders nothing and only answers not found (the K-441 catch-all for an unknown path)
// shows the workspace's not-found.tsx, which has its own frame, so it has no content to check.
const onlyNotFound = (path: string) => /\): never \{\s*notFound\(\);\s*\}/.test(read(path));
const PAGES = ["app/w/page.tsx", ...pages("app/w/[ws]")].filter((p) => !onlyNotFound(p));
const FRAME = ".page:has(> .ws-area)";

/** The source of the nearest layout.tsx above a page that draws the page shell, if any. */
function frameLayout(page: string): string | null {
  for (let dir = page.replace(/\/page\.tsx$/, ""); dir.startsWith("app/w/[ws]/"); dir = dir.replace(/\/[^/]+$/, "")) {
    try {
      const src = read(`${dir}/layout.tsx`);
      if (/<PageShell\b/.test(src)) return src;
    } catch {
      // No layout here.
    }
  }
  return null;
}

describe("the shared gutter on every workspace page", () => {
  it("puts each page's content in .ws-area directly inside the page frame", () => {
    expect(PAGES.length).toBeGreaterThanOrEqual(22);
    for (const f of PAGES) {
      // A page inside a shared frame (the settings layout, K-627, decision 0651) renders only its
      // tab's body; the frame's layout draws the page shell and .ws-area around it.
      const src = frameLayout(f) ?? read(f);
      // PageShell renders main.page; two dashboard pages render main.page themselves.
      expect(/<PageShell\b/.test(src) || /<main id="main" className="page">/.test(src), f).toBe(true);
      expect(src, f).toMatch(/<div className="ws-area\b/);
    }
  });

  it("pads the frame with --gutter: 16 px at 375 px, 28 px at 1,280 px, the public pages' values", () => {
    for (const [width, gutter] of [
      [375, "16px"],
      [768, "16px"],
      [1280, "28px"],
    ] as const) {
      expect(declsFor(FRAME, { width }).get("padding"), String(width)).toMatch(/^24px var\(--gutter\) \d+px$/);
      expect(declsFor(FRAME, { width }).has("padding-left")).toBe(false);
      expect(tokenAt("--gutter", { width }), String(width)).toBe(gutter);
      // The bar and the public frame use the same token.
      expect(declsFor(".ws-bar", { width }).get("padding")).toBe("0 var(--gutter)");
      expect(declsFor(".page", { width }).get("padding")).toBe("24px var(--gutter) var(--section-gap)");
    }
  });
});

describe("no horizontal overflow at 375 px", () => {
  // Boxes that scroll sideways inside themselves, so a wide child never widens the page.
  const SCROLLERS = /\.gantt|\.board|\.scroll-x|\.t\b|\.vh-|\.bell-panel|\.menu \.drop|\.sel ul/;

  it("sets no width wider than the 343 px content box in a workspace rule outside a scroller", () => {
    const css = read("app/styles/workspace.css");
    const wide: string[] = [];
    for (const r of rulesAt({ width: 375 }, css)) {
      for (const prop of ["width", "min-width", "flex-basis"]) {
        const v = r.decls.get(prop);
        if (!v) continue;
        const px = [...v.matchAll(/(\d+(?:\.\d+)?)px/g)].map((m) => Number(m[1]));
        // min() and max-width-capped values cannot overflow; plain pixel widths can.
        if (/^(min|clamp)\(/.test(v)) continue;
        if (px.some((n) => n > 343) && !r.selectors.every((s) => SCROLLERS.test(s))) wide.push(`${r.selectors.join(", ")} { ${prop}: ${v} }`);
      }
    }
    expect(wide).toEqual([]);
  });

  it("keeps the frame's grid to one column, the tree out of flow, and the bar from forcing a width", () => {
    expect(declsFor(".ws", { width: 375 }).get("grid-template-columns")).toBe("1fr");
    expect(declsFor(".view", { width: 375 }).get("min-width")).toBe("0");
    // The bar wraps to two rows instead of running off the screen.
    expect(declsFor(".ws-bar", { width: 375 }).get("flex-wrap")).toBe("wrap");
  });

  it("wraps the picker's address and the tree's New list menu instead of cutting them off", () => {
    const path = declsFor(".ws-card-path", { width: 375 });
    expect(path.get("overflow-wrap")).toBe("anywhere");
    expect(path.has("text-overflow")).toBe(false);
    expect(path.get("white-space")).toBeUndefined();
    expect(declsFor(".ws-card-count", { width: 375 }).get("white-space")).toBe("nowrap");
    expect(declsFor(".ws-card-foot", { width: 375 }).get("flex-wrap")).toBe("wrap");
    expect(declsFor(".tree form .sel-sizer > span", { width: 1280 }).get("white-space")).toBe("normal");
    expect(declsFor(".tree form .sel-sizer", { width: 1280 }).get("grid-template-columns")).toBe("minmax(0, 1fr)");
  });

  it("gives the tree the spec's 228 px at 1,280 px (K-1067)", () => {
    expect(declsFor(".ws", { width: 1280 }).get("grid-template-columns")).toBe("228px minmax(0, 1fr)");
  });
});
