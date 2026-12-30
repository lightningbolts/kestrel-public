// K-452 (decision 0508): one pager for every long list. It keeps each control in its place (a
// link with nowhere to go is drawn disabled, not dropped), names itself for screen readers, marks
// the current page, fetches the next page ahead, and lays out at phone, tablet, and desktop widths.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  useLinkStatus: () => ({ pending: false }),
  default: ({ href, prefetch, scroll, replace, children, ...rest }: { href: string; prefetch?: boolean | null; scroll?: boolean; replace?: boolean; children: ReactNode }) => (
    <a href={href} data-prefetch={String(prefetch)} data-scroll={String(scroll)} data-replace={String(!!replace)} {...rest}>
      {children}
    </a>
  ),
}));

const { Pager, pageWindow } = await import("@/components/Pager");

const root = join(__dirname, "..");
const controls = readFileSync(join(root, "app/styles/controls.css"), "utf8");
const css = controls.slice(controls.indexOf("/* The pager (design spec"));

describe("the pager's controls", () => {
  it("draws a link that exists, disables one that does not, and leaves out one the list never uses", () => {
    const html = renderToStaticMarkup(<Pager summary="Bills 1 to 50 of 212." firstHref={null} nextHref="/bills?after=x&n=51" nextLabel="Next 50 bills" />);
    expect(html).toMatch(/^<nav class="pager" aria-label="Pages"><p class="pager-summary">Bills 1 to 50 of 212\.<\/p><div class="pager-links">/);
    expect(html).toContain('<span class="btn small" aria-disabled="true">First page</span>');
    expect(html).not.toContain("Previous page");
    expect(html).toMatch(/<a href="\/bills\?after=x&amp;n=51" data-prefetch="true"[^>]*rel="next"[^>]*class="btn small"[^>]*>Next 50 bills<span class="link-pending"/);
  });

  it("shows only the summary when the list has one page", () => {
    const html = renderToStaticMarkup(<Pager summary="Bills 1 to 12 of 12." firstHref={null} prevHref={null} nextHref={null} />);
    expect(html).toBe('<nav class="pager" aria-label="Pages"><p class="pager-summary">Bills 1 to 12 of 12.</p></nav>');
    expect(renderToStaticMarkup(<Pager />)).toBe("");
  });

  it("fetches only the next page ahead; the others on pointer or focus", () => {
    const html = renderToStaticMarkup(<Pager firstHref="/x" prevHref="/x?page=1" nextHref="/x?page=3" />);
    expect(html.match(/data-prefetch="true"/g)).toHaveLength(1);
    expect(html.match(/data-prefetch="false"/g)).toHaveLength(2);
  });

  it("numbers a workspace table's pages, marks the current one, and keeps Previous in place on page 1", () => {
    const href = (n: number) => `/w/acme/lists/l1?page=${n}`;
    const first = renderToStaticMarkup(<Pager summary="Bills 1 to 100 of 812." pages={{ current: 1, total: 9, href }} />);
    expect(first).toContain('<span class="btn small" aria-disabled="true">Previous page</span>');
    expect(first).toContain('<span class="btn small pager-num" aria-current="page" aria-label="Page 1, current">1</span>');
    expect(first).toMatch(/<a href="\/w\/acme\/lists\/l1\?page=2"[^>]*aria-label="Page 2"/);
    // K-474: the count carries its fixed width (the longest "Page N of 9" it can read).
    expect(first).toContain('<span class="pager-count" style="--pager-count:11">Page 1 of 9</span>');
    expect(first).toMatch(/rel="next"[^>]*>Next page/);
    const last = renderToStaticMarkup(<Pager pages={{ current: 9, total: 9, href }} />);
    expect(last).toContain('<span class="btn small" aria-disabled="true">Next page</span>');
    expect(renderToStaticMarkup(<Pager summary="Bills 1 to 40 of 40." pages={{ current: 1, total: 1, href }} />)).not.toContain("pager-links");
  });

  it("shows the first, the last, and the pages beside the current one, with gaps between", () => {
    // K-474 (decision 0526): past 7 pages the window is always 7 slots, so no control slides.
    expect(pageWindow(1, 1)).toEqual([1]);
    expect(pageWindow(1, 9)).toEqual([1, 2, 3, 4, 5, 0, 9]);
    expect(pageWindow(5, 9)).toEqual([1, 0, 4, 5, 6, 0, 9]);
    expect(pageWindow(4, 9)).toEqual([1, 2, 3, 4, 5, 0, 9]);
    expect(pageWindow(9, 9)).toEqual([1, 0, 5, 6, 7, 8, 9]);
    expect(pageWindow(3, 5)).toEqual([1, 2, 3, 4, 5]);
  });

  it("names its landmark, replaces history for steps, and never scrolls (K-474)", () => {
    const html = renderToStaticMarkup(
      <Pager label="Steps between versions" className="step-nav" summary="Step 2 of 3" prevHref="/a#diff" nextHref={null} replace />,
    );
    expect(html).toMatch(/^<nav class="pager step-nav" aria-label="Steps between versions">/);
    expect(html).toMatch(/data-scroll="false" data-replace="true"[^>]*rel="prev"/);
  });
});

describe("the pager's layout", () => {
  it("draws small plain pills, 36 px and 44 px at 900 px and below", () => {
    expect(css).toMatch(/\.pager \.pager-links \.btn \{[^}]*height: var\(--control-h-sm\)/);
    expect(css).toMatch(/@media \(max-width: 900px\) \{\s*\.pager \.pager-links \.btn \{ height: var\(--control-h\); \}/);
    expect(css).toMatch(/\[aria-current="page"\] \{[^}]*background: var\(--navy\)/);
    // A disabled link takes the shared disabled look; the pager adds no opacity rule of its own.
    expect(css.slice(0, css.indexOf("@media"))).not.toMatch(/opacity/);
  });

  it("stacks on a phone, the links sharing the width and the page count in place of the numbers", () => {
    const phone = css.slice(css.indexOf("@media (max-width: 640px)"));
    expect(phone).toMatch(/\.pager \{ grid-template-columns: minmax\(0, 1fr\);/);
    expect(phone).toMatch(/\.pager-nums \{ display: none; \}/);
    expect(phone).toMatch(/\.pager-count \{ display: block;/);
  });

  it("is the only pager: no page draws its own", () => {
    const files: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p);
        else if (p.endsWith(".tsx")) files.push(p);
      }
    };
    walk(join(root, "app"));
    walk(join(root, "components"));
    const own = files.filter((f) => !f.endsWith("components/Pager.tsx") && /className="pager/.test(readFileSync(f, "utf8")));
    expect(own.map((f) => relative(root, f))).toEqual([]);
  });
});
