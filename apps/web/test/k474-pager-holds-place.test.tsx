// K-474 (decision 0526): a reader can click Next, Previous, a page number, First, or Last as fast as
// they like, and neither the page nor any control moves. No pager link scrolls; the row of links
// goes back to where it was clicked once the next page renders; the page keeps its height when the
// next page is shorter; the page numbers fill a fixed count of slots of one width; on a phone the
// links share the width in equal parts and "Page 2 of 9" keeps one width.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  useLinkStatus: () => ({ pending: false }),
  default: ({ href, scroll, prefetch: _p, replace: _r, onClick: _c, children, ...rest }: { href: string; scroll?: boolean; prefetch?: unknown; replace?: unknown; onClick?: unknown; children: ReactNode }) => (
    <a href={href} data-scroll={String(scroll)} {...rest}>
      {children}
    </a>
  ),
}));

const { Pager, pageWindow } = await import("@/components/Pager");
const hold = await import("@/lib/pagerHold");

const root = join(__dirname, "..");
const controls = readFileSync(join(root, "app/styles/controls.css"), "utf8");
const css = controls.slice(controls.indexOf("/* The pager (design spec")).replace(/\/\*[\s\S]*?\*\//g, "");
const phone = css.slice(css.indexOf("@media (max-width: 640px)"));
const source = readFileSync(join(root, "lib/pagerHold.ts"), "utf8");
const globals = readFileSync(join(root, "app/globals.css"), "utf8");

function sources(): { path: string; text: string }[] {
  const out: { path: string; text: string }[] = [];
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const p = join(dir, name);
      if (statSync(p).isDirectory()) walk(p);
      else if (p.endsWith(".tsx")) out.push({ path: relative(root, p), text: readFileSync(p, "utf8") });
    }
  };
  walk(join(root, "app"));
  walk(join(root, "components"));
  return out;
}

describe("no pager link scrolls", () => {
  it("draws every link with scroll={false}, whatever the caller", () => {
    const html = renderToStaticMarkup(
      <Pager summary="Bills 1 to 50 of 900." firstHref="/b" prevHref="/b?p=1" nextHref="/b?p=3" lastHref="/b?p=18" />,
    );
    expect(html.match(/data-scroll="false"/g)).toHaveLength(4);
    expect(html).not.toMatch(/data-scroll="true"/);
    const numbered = renderToStaticMarkup(<Pager pages={{ current: 5, total: 40, href: (n) => `/l?page=${n}` }} />);
    expect(numbered).not.toMatch(/data-scroll="true"/);
  });

  it("has no scroll choice to pass, and no caller passes one or jumps to an anchor", () => {
    const pager = readFileSync(join(root, "components/Pager.tsx"), "utf8");
    expect(pager).not.toMatch(/scroll\??:/);
    const link = readFileSync(join(root, "components/PagerLink.tsx"), "utf8");
    expect(link).toMatch(/scroll=\{false\}/);
    expect(link).toMatch(/onClick=\{\(e\) => holdPager\(e\.currentTarget, e\)\}/);
    const bad: string[] = [];
    for (const { path, text } of sources()) {
      for (const m of text.matchAll(/<Pager\b[\s\S]*?\/>/g)) {
        if (/\bscroll=/.test(m[0]) || /Href=\{[^}]*"#[a-z]/.test(m[0])) bad.push(path);
      }
    }
    expect(bad).toEqual([]);
  });
});

describe("the page numbers never change count", () => {
  it("lists every page up to 7, and always 7 slots past that", () => {
    for (let total = 1; total <= 7; total++) {
      for (let c = 1; c <= total; c++) expect(pageWindow(c, total)).toEqual(Array.from({ length: total }, (_, i) => i + 1));
    }
    for (const total of [8, 9, 12, 40, 1234]) {
      for (let c = 1; c <= total; c++) {
        const w = pageWindow(c, total);
        expect(w).toHaveLength(7);
        expect(w[0]).toBe(1);
        expect(w[6]).toBe(total);
        expect(w).toContain(c);
      }
    }
  });

  it("sizes every slot from the last page's number, so the slots are one width on every page", () => {
    const href = (n: number) => `/l?page=${n}`;
    const a = renderToStaticMarkup(<Pager pages={{ current: 1, total: 1234, href }} />);
    const b = renderToStaticMarkup(<Pager pages={{ current: 600, total: 1234, href }} />);
    const digits = (h: string) => /class="pager-nums" style="--pager-digits:(\d+)"/.exec(h)?.[1];
    expect(digits(a)).toBe("5");
    expect(digits(b)).toBe("5");
    const count = (h: string) => /class="pager-count" style="--pager-count:(\d+)"/.exec(h)?.[1];
    expect(count(a)).toBe(count(b));
    expect(css).toMatch(/\.pager-nums > li \{[^}]*flex: none;[^}]*width: max\(var\(--control-h-sm\), calc\(var\(--pager-digits, 1\) \* 1ch \+ 18px\)\)/);
    expect(css).toMatch(/\.pager-count \{[^}]*min-width: calc\(var\(--pager-count, 0\) \* 1ch\)/);
  });
});

describe("the pager's layout cannot reflow", () => {
  it("keeps the links in one row in their own column, top-aligned, beside a summary that wraps in place", () => {
    expect(css).toMatch(/\.pager \{[^}]*display: grid; grid-template-columns: minmax\(0, 1fr\) auto; align-items: start;/);
    expect(css).toMatch(/\.pager-links \{[^}]*flex-wrap: nowrap;/);
  });

  it("gives a phone's links equal shares of the width", () => {
    expect(phone).toMatch(/\.pager \.pager-links \.btn \{ flex: 1 1 0; min-width: 0;/);
  });
});

// A small stand-in for the page: one pager whose row of links sits at `rowTop` on screen.
function fakePage(rowTop: { value: number }, scrollHeight: { value: number }) {
  const row = { getBoundingClientRect: () => ({ top: rowTop.value }), closest: () => nav } as unknown as Element;
  const nav = {
    getAttribute: () => "Pages",
    querySelector: () => row,
  } as unknown as Element;
  const link = { closest: () => nav } as unknown as Element;
  const vars = new Map<string, string>();
  const rootStyle = {
    setProperty: (k: string, v: string) => vars.set(k, v),
    removeProperty: (k: string) => vars.delete(k),
  };
  const win = {
    scrollY: 3000,
    innerHeight: 800,
    scrollBy: vi.fn((o: { top: number }) => {
      rowTop.value -= o.top;
      win.scrollY += o.top;
    }),
    listeners: new Map<string, () => void>(),
    addEventListener: (k: string, f: () => void) => win.listeners.set(k, f),
    removeEventListener: (k: string) => win.listeners.delete(k),
  };
  // The added room sits under the footer's content, so it counts in the page's height.
  vi.stubGlobal("document", {
    querySelectorAll: () => [nav],
    scrollingElement: { get scrollHeight() { return scrollHeight.value + parseFloat(vars.get("--pager-hold") ?? "0"); } },
    documentElement: { style: rootStyle },
  });
  vi.stubGlobal("window", win);
  return { row, link, vars, win, scrollBy: win.scrollBy };
}

describe("the row of links goes back where it was clicked", () => {
  afterEach(() => {
    hold.releasePager();
    vi.unstubAllGlobals();
  });

  it("scrolls by however far the next page moved the row, before paint", () => {
    const top = { value: 640 };
    const page = fakePage(top, { value: 4000 });
    hold.holdPager(page.link);
    top.value = 910; // the next page's rows are taller
    hold.restorePager(page.row);
    expect(page.scrollBy).toHaveBeenCalledWith({ left: 0, top: 270, behavior: "instant" });
    expect(top.value).toBe(640);
  });

  it("does nothing when the row did not move, and nothing without a click", () => {
    const top = { value: 640 };
    const page = fakePage(top, { value: 4000 });
    hold.restorePager(page.row);
    hold.holdPager(page.link);
    hold.restorePager(page.row);
    expect(page.scrollBy).not.toHaveBeenCalled();
  });

  it("adds only the room a shorter page lacks, under the footer, so the footer keeps its place (K-608)", () => {
    const top = { value: 640 };
    const height = { value: 4000 };
    const page = fakePage(top, height);
    hold.holdPager(page.link);
    // The next page is 600 px shorter and its row rendered 400 px higher: the window must scroll
    // up 400 px to 2600, and the page's 3400 px reach 2600 + 800 with room to spare.
    height.value = 3400;
    top.value = 240;
    hold.restorePager(page.row);
    expect(page.vars.has("--pager-hold")).toBe(false);
    expect(top.value).toBe(640);
  });

  it("when the row cannot go back, adds exactly the missing room and gives it back on the way up", () => {
    const top = { value: 640 };
    const height = { value: 4000 };
    const page = fakePage(top, height);
    hold.holdPager(page.link);
    // A 3500 px page whose row stayed put: the window at 3000 needs 3800 px, so 300 px are added.
    height.value = 3500;
    hold.restorePager(page.row);
    expect(page.vars.get("--pager-hold")).toBe("300px");
    // Scrolling up 100 px gives back 100 px, never past the window's bottom.
    page.win.scrollY = 2900;
    page.win.listeners.get("scroll")?.();
    expect(page.vars.get("--pager-hold")).toBe("200px");
    hold.releasePager();
    expect(page.vars.has("--pager-hold")).toBe(false);
  });

  it("never holds the body's height, which pushed the footer down (K-608)", () => {
    expect(source).not.toContain("body.style.minHeight");
    expect(globals).toContain(".site-foot-in { padding-top: 36px; padding-bottom: calc(44px + var(--pager-hold, 0px)); }");
  });

  it("puts PagerHold in the row, stamped with the page's links", () => {
    const html = renderToStaticMarkup(<Pager nextHref="/b?p=2" />);
    expect(html).toMatch(/<div class="pager-links">.*<span hidden=""><\/span><\/div>/);
  });
});
