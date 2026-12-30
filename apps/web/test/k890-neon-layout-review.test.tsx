// K-890 (decision 0791): the pre-launch review of the Neon layout and footer changes. The footer
// groups are native <details> disclosures that work with scripts off, keep a plain four-column
// desktop grid, and stop animating under reduced motion; the full-frame pages keep their
// PAGE_WIDTHS entries, every public page matches its entry, and list/detail pairs share one width.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { FooterGroup, syncFooterGroup } from "@/components/FooterGroup";
import { PageShell } from "@/components/PageShell";
import { SiteFooter } from "@/components/SiteFooter";
import { PAGE_WIDTHS, pageWidth, type PageWidth } from "@/lib/page-widths";
import { isPublicPath } from "@/lib/route";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

const APP = join(WEB, "app");
/** Every page in the app as a route in Next.js's spelling, with its file. */
const allPages = new Map<string, string>(
  walk(APP)
    .filter((f) => /[/\\]page\.tsx$/.test(f))
    .map((f) => {
      const parts = relative(APP, join(f, "..")).split(sep).filter((p) => p && !/^\(.*\)$/.test(p));
      return [`/${parts.join("/")}`, f];
    }),
);

const FOOTER_CSS = read("app/globals.css");
/** The footer block of the stylesheet, from its rule to the segmented control rules after it. */
const footerStart = FOOTER_CSS.indexOf(".site-foot {");
const footerCss = FOOTER_CSS.slice(footerStart, FOOTER_CSS.indexOf("\n.seg button {", footerStart));

describe("K-890 footer groups", () => {
  const html = renderToStaticMarkup(
    <FooterGroup
      heading="Legislatures"
      links={[
        ["/bills", "Bills"],
        ["/law", "Law"],
      ]}
    />,
  );

  it("renders as a native <details> disclosure with a <summary>, so it works with scripts off", () => {
    expect(html).toMatch(/^<details\b[^>]*\bclass="foot-group"/);
    expect(html).toMatch(/\bopen(?:="")?(?=[\s>])/);
    expect(html).toContain('<summary class="foot-group-head">');
    expect(html).toContain("<h2>Legislatures</h2>");
    expect(html).toContain('<a href="/bills">Bills</a>');
    expect(html).toContain('<a href="/law">Law</a>');
    expect(html).not.toContain("<button");
    expect(html).not.toContain("foot-group-panel");
    expect(html).not.toContain("aria-expanded");
  });

  it("puts all four columns in <details> groups, with no animated panel", () => {
    const footer = renderToStaticMarkup(<SiteFooter />);
    expect(footer.match(/<details\b/g)).toHaveLength(4);
    expect(footer.match(/<summary\b/g)).toHaveLength(4);
    expect(footer).not.toContain("foot-group-panel");
    expect(footerCss).not.toContain("grid-template-rows");
    expect(footerCss).not.toContain("translateY(-4px)");
  });

  it("keeps the desktop footer a plain four-column grid and the phone an accordion", () => {
    expect(footerCss).toContain(".foot-cols { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 24px; }");
    expect(footerCss).toMatch(/@media \(max-width: 640px\) \{[\s\S]*\.foot-cols \{ grid-template-columns: minmax\(0, 1fr\); gap: 0; \}/);
    expect(footerCss).toContain(".foot-chevron { display: none;");
    expect(footerCss).toContain(".foot-group[open] .foot-chevron { transform: rotate(180deg); }");
    expect(footerCss).toContain(".foot-group-head::-webkit-details-marker { display: none; }");
  });

  it("reopens a group collapsed on a phone when the window widens to desktop", () => {
    // No ::details-content rule (decision 0525, test/k473): the media-query sync reopens it instead.
    const summary = { tabIndex: 0 };
    const el = { open: false, querySelector: () => summary } as unknown as HTMLDetailsElement;
    syncFooterGroup(el, false);
    expect(el.open).toBe(true);
    expect(footerCss).not.toContain("::details-content");
  });

  it("removes the desktop summary from the keyboard tab order", () => {
    const summary = { tabIndex: 0 };
    const el = { open: true, querySelector: () => summary } as unknown as HTMLDetailsElement;
    syncFooterGroup(el, false);
    expect(el.open).toBe(true);
    expect(summary.tabIndex).toBe(-1);
    syncFooterGroup(el, true);
    expect(el.open).toBe(false);
    expect(summary.tabIndex).toBe(0);
  });

  it("stops the chevron animation under prefers-reduced-motion", () => {
    expect(footerCss).toMatch(
      /@media \(prefers-reduced-motion: reduce\) \{\s*\.foot-chevron \{ transition: none; \}\s*\}/,
    );
    // The site-wide reduced-motion rule also stops every transition and animation.
    expect(FOOTER_CSS).toContain(
      "@media (prefers-reduced-motion: reduce) { *, ::before, ::after { transition: none !important; animation: none !important; } }",
    );
  });
});

describe("K-890 page widths", () => {
  it("gives every route in PAGE_WIDTHS a real page", () => {
    for (const route of Object.keys(PAGE_WIDTHS)) expect(allPages.has(route), route).toBe(true);
  });

  it("keeps the account, assistant, bot and legal pages at the full site frame (owner, 2026-12-18)", () => {
    for (const route of ["/account", "/account/ai", "/assistant", "/bot", "/privacy", "/terms"]) {
      expect(pageWidth(route), route).toBe("wide");
    }
    expect(pageWidth("/reps")).toBe("reading");
  });

  it("renders each width as its frame class", () => {
    const cls = (width: PageWidth) =>
      renderToStaticMarkup(
        <PageShell width={width} title="Title">
          body
        </PageShell>,
      ).match(/<main[^>]*class="([^"]*)"/)?.[1];
    expect(cls("wide")).toBe("page");
    expect(cls("reading")).toBe("page page-reading");
    expect(cls("form")).toBe("page page-form");
  });

  it("has every public page declare the width its PAGE_WIDTHS entry gives it", () => {
    const named = Object.keys(PAGE_WIDTHS);
    for (const [route, file] of allPages) {
      if (!isPublicPath(route)) continue;
      const source = readFileSync(file, "utf8");
      // Every explicit table reference must be the page's own entry, never another route's.
      const keys = [...source.matchAll(/width=\{PAGE_WIDTHS\["([^"]+)"\]\}/g)].map((m) => m[1]!);
      for (const key of keys) expect(key, `${route} uses ${key}`).toBe(route);
      if (named.includes(route)) expect(keys, route).toContain(route);
      // Resolve what the page actually declares: the table entry or a literal width. A page that
      // declares none renders at the frame's default (wide), which the table must agree with.
      const declared: PageWidth[] = [
        ...keys.map((key) => pageWidth(key)),
        ...[...source.matchAll(/\bwidth="(wide|reading|form)"/g)].map((m) => m[1] as PageWidth),
      ];
      if (declared.length) {
        for (const width of declared) expect(width, route).toBe(pageWidth(route));
      } else {
        expect(pageWidth(route), route).toBe("wide");
      }
    }
  });

  it("never jumps width between a list and a detail page in the same section", () => {
    const sections = [
      ["/bills", "/bills/[state]/[session]/[id]", "/bills/[state]/[session]/[id]/text"],
      ["/law", "/law/[state]", "/law/[state]/[cite]"],
      ["/people", "/people/[id]"],
      ["/dashboards", "/dashboards/[scope]", "/dashboards/districts/[map]", "/dashboards/figures/[id]", "/dashboards/range/[abbr]"],
      ["/executive-orders", "/executive-orders/[state]/[number]"],
      ["/votes", "/votes/[id]"],
      // The Connections explorer is one page with no list/detail split; /connect is a WebSocket
      // endpoint (lib/live/hub.ts), not a page, so it stays out of this comparison.
      ["/connections"],
    ];
    for (const group of sections) {
      // Each route compared must be a real page, or the shared width proves nothing.
      for (const route of group) expect(allPages.has(route), route).toBe(true);
      const widths = new Set(group.map((route) => pageWidth(route)));
      expect(widths.size, group.join(" / ")).toBe(1);
    }
  });
});

describe("K-890 kept alignment and label rules", () => {
  it("keeps the three plan CTAs aligned on one baseline", () => {
    const css = read("app/(public)/landing.css");
    const rule = /\.plan-cols>div \{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(rule).toMatch(/grid-template-rows: subgrid|flex-direction: column/);
  });
});
