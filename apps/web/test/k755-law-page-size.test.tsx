// K-755: a code with thousands of parts stays one small page. The tree map draws one page of
// blocks, the "List every" table and the outline send one page of rows with a keyset link to the
// next, and the responsive default sends the table a desktop needs beside the drawing and the
// paged outline a phone needs, so neither is a full copy of the code. The pages are rendered whole
// with the law reads replaced by fixtures; no database is needed.
import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ChildNode, StatuteNode } from "@/lib/data/statutes";
import { LAW_LIST_ROWS, LAW_TREEMAP_BLOCKS } from "@/lib/statutes/views";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  permanentRedirect: () => {
    throw new Error("redirect");
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => null,
}));

vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => undefined }),
}));

vi.mock("@/lib/auth", () => ({ currentUserId: async () => null }));

vi.mock("@/lib/cache", () => {
  type Read = (client: { query: (sql: string) => Promise<{ rows: never[] }> }) => Promise<unknown>;
  const run = async (read: Read) => read({ query: async () => ({ rows: [] }) });
  return {
    sharedRead: async (_key: unknown, read: Read) => run(read),
    publicConnection: () => ({ use: run, close: async () => {} }),
  };
});

vi.mock("@/lib/data/statuteCodes", () => ({ loadCodes: async () => ({}) }));

vi.mock("@/lib/data/statuteOverlay", () => ({
  lawWorkspace: async () => null,
  lawOverlay: async () => null,
}));

const fixture = vi.hoisted(() => ({
  children: [] as unknown[],
  path: [] as unknown[],
  cite: "",
}));

vi.mock("@/lib/data/statutes", async (orig) => {
  const real = await orig<typeof import("@/lib/data/statutes")>();
  return {
    ...real,
    codeFor: (abbr: string) => (abbr === "wa" ? real.BUILTIN_CODES.wa : null),
    codeRead: async () => ({ adapter: "wa-rcw", asOf: null }),
    statuteSessions: async () => [],
    statuteActivityAsOf: async () => null,
    statuteChildren: async () => fixture.children,
    statuteSubtree: async () => ({ rows: [], capped: false }),
    statuteBills: async () => ({ rows: [], total: 0 }),
    statuteReferenceEdges: async () => [],
    statuteNode: async () => fixture.path,
    resolveCite: async () => fixture.cite,
    statuteText: async () => ({ current: null, earlier: [] }),
    statuteCites: async () => [],
    statuteCitedBy: async () => ({ rows: [], total: 0 }),
  };
});

import LawPage from "@/app/(public)/law/[state]/page";
import StatutePage from "@/app/(public)/law/[state]/[cite]/page";
import { statutePath } from "@/lib/data/statutes";

const KiB = 1024;
const SIZE_LIMIT = 600 * KiB;

function part(i: number, parentCite: string | null = null, level: ChildNode["level"] = "chapter"): ChildNode {
  const n = String(i + 1).padStart(4, "0");
  return {
    cite: `RCW 9.${n}`,
    level,
    parentCite,
    heading: `Part ${n}`,
    officialUrl: `https://example.test/${n}`,
    removed: false,
    depth: parentCite ? 1 : 0,
    // Equal sizes make the tree map's "largest" page the same first page the list shows, so a
    // part in the map, the desktop table, and the phone outline is the hardest case for the
    // "at most three times" check.
    sectionCount: 10,
    children: 0,
    bills: 0,
    activityAt: null,
  };
}

function title(): StatuteNode {
  return {
    cite: "RCW 9",
    level: "title",
    parentCite: null,
    heading: "GENERAL PROVISIONS",
    officialUrl: "https://example.test/9",
    removed: false,
    depth: 0,
    sectionCount: 2000,
  };
}

async function render(
  Page: unknown,
  params: Record<string, string>,
  query: Record<string, string> = {},
): Promise<string> {
  const element = await (Page as (p: unknown) => Promise<ReactElement>)({
    params: Promise.resolve(params),
    searchParams: Promise.resolve(query),
  });
  return renderToStaticMarkup(element);
}

function bytes(html: string): number {
  return Buffer.byteLength(html, "utf8");
}

/** How many times `needle` appears in the page. */
function occurrences(html: string, needle: string): number {
  return html.split(needle).length - 1;
}

/**
 * How many times the page names the part by linking its own page. A row names the part once even
 * when more than one of its cells opens the same page: an outline row's bill count opens the bills
 * inside that same part (`#bills`), and a table row's cite and heading both open the part. Neither
 * is a second copy of the part or a third drawing, so the bound counts the page once.
 */
function pageLinks(html: string, address: string): number {
  return (
    occurrences(html, address) -
    occurrences(html, `${address}#bills`) -
    occurrences(html, `data-label="Heading"><a href="${address}"`)
  );
}

/** Every block with `className`, matched to its own closing tag, joined in page order. */
function blocks(html: string, className: string): string[] {
  const open = `<div class="${className}">`;
  const out: string[] = [];
  for (let at = html.indexOf(open); at >= 0; at = html.indexOf(open, at + open.length)) {
    const tag = /<div\b[^>]*>|<\/div>/g;
    tag.lastIndex = at;
    let depth = 0;
    for (let m = tag.exec(html); m; m = tag.exec(html)) {
      depth += m[0] === "</div>" ? -1 : 1;
      if (depth === 0) {
        out.push(html.slice(at, tag.lastIndex));
        at = tag.lastIndex;
        break;
      }
    }
  }
  return out;
}

/**
 * The markup inside the responsive page's wide drawing and its phone outline. Each is its own
 * direct child of the band stack (K-609), so the desktop table in its "List every" band and the
 * phone outline in the map's band are collected by class across the whole page.
 */
function wideAndPhone(html: string): { wide: string; phone: string } {
  return {
    wide: blocks(html, "law-wide-only").join(""),
    phone: blocks(html, "law-phone-only").join(""),
  };
}

/** The href of the pager link whose text starts with `label`; a disabled control has none. */
function pagerHref(html: string, label: string): string | null {
  const escaped = label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`<a\\b[^>]*href="([^"]+)"[^>]*>${escaped}`).exec(html);
  return match ? match[1]!.replaceAll("&amp;", "&") : null;
}

describe("a code root with 3,000 parts", () => {
  const parts = Array.from({ length: 3000 }, (_, i) => part(i));

  beforeEach(() => {
    fixture.children = parts;
    fixture.path = [];
    fixture.cite = "";
  });

  it("defaults to one small searchable outline and keeps the treemap bounded on request", async () => {
    const initial = await render(LawPage, { state: "wa" });
    expect(bytes(initial)).toBeLessThan(SIZE_LIMIT);
    expect(initial).toContain("data-law-outline");
    expect(initial).toContain('name="q"');
    expect(initial).not.toContain("law-treemap-svg");
    const html = await render(LawPage, { state: "wa" }, { view: "treemap" });
    expect(bytes(html)).toBeLessThan(SIZE_LIMIT);
    expect(occurrences(html, `>${formatCount(3000 - LAW_TREEMAP_BLOCKS)} more parts<`)).toBeGreaterThan(0);
    expect(html).toContain('<details class="more law-every">');
    const address = statutePath("wa", parts[0]!.cite);
    expect(pageLinks(html, address)).toBeGreaterThan(0);
    expect(pageLinks(html, address)).toBeLessThanOrEqual(3);
    expect(occurrences(html, parts[0]!.cite)).toBeLessThanOrEqual(3);
  });

  it("links the first list page to the next and reaches the last part through the pages", async () => {
    let html = await render(LawPage, { state: "wa" });
    const lastAddress = statutePath("wa", parts[parts.length - 1]!.cite);
    let href = pagerHref(html, `Next ${formatCount(LAW_LIST_ROWS)} parts`);
    expect(href).not.toBeNull();
    let pages = 0;
    while (href && pages < 100) {
      const url = new URL(href, "https://kestrel.test");
      const query = Object.fromEntries(url.searchParams);
      html = await render(LawPage, { state: "wa" }, query);
      pages += 1;
      if (html.includes(lastAddress)) break;
      href = pagerHref(html, `Next ${formatCount(LAW_LIST_ROWS)} parts`);
    }
    expect(pages).toBeGreaterThan(1);
    expect(html).toContain(lastAddress);
    // The last page says so and offers no next link.
    expect(pagerHref(html, `Next ${formatCount(LAW_LIST_ROWS)} parts`)).toBeNull();
  });

  it("pages the Outline view the same way, without the wide view's rows", async () => {
    const html = await render(LawPage, { state: "wa" }, { view: "outline" });
    expect(bytes(html)).toBeLessThan(SIZE_LIMIT);
    const address = statutePath("wa", parts[0]!.cite);
    // The row's own link and its bills link both name the part; no wide view is also sent.
    expect(occurrences(html, address)).toBe(2);
    expect(html).not.toContain("law-treemap-svg");
    const href = pagerHref(html, `Next ${formatCount(LAW_LIST_ROWS)} parts`);
    expect(href).not.toBeNull();
    const next = await render(LawPage, { state: "wa" }, Object.fromEntries(new URL(href!, "https://kestrel.test").searchParams));
    expect(next).toContain(statutePath("wa", parts[LAW_LIST_ROWS]!.cite));
  });
});

describe("a title with 2,000 children", () => {
  const children = Array.from({ length: 2000 }, (_, i) => part(i, "RCW 9"));

  beforeEach(() => {
    fixture.path = [title()];
    fixture.children = children;
    fixture.cite = "RCW 9";
  });

  it("sends one small page: the largest tree-map blocks and the phone outline", async () => {
    const html = await render(StatutePage, { state: "wa", cite: "RCW-9" });
    expect(bytes(html)).toBeLessThan(SIZE_LIMIT);
    // The responsive default keeps the under-20 table beside the wide drawing and the paged
    // outline on a phone: a desktop whose chart has fewer than 20 bills still gets its table
    // (AGENTS.md section 8; K-755, decision 0719).
    const { wide, phone } = wideAndPhone(html);
    expect(wide).toContain("data-law-table");
    expect(phone).toContain("data-law-outline");
    expect(phone).not.toContain("data-law-table");
    expect(occurrences(html, `>${formatCount(2000 - LAW_TREEMAP_BLOCKS)} more parts<`)).toBeGreaterThan(0);
    const address = statutePath("wa", children[0]!.cite);
    expect(pageLinks(html, address)).toBeGreaterThan(0);
    expect(pageLinks(html, address)).toBeLessThanOrEqual(3);
  });

  it("keeps the under-20 table when the reader chooses the treemap", async () => {
    const html = await render(StatutePage, { state: "wa", cite: "RCW-9" }, { view: "treemap" });
    expect(bytes(html)).toBeLessThan(SIZE_LIMIT);
    expect(occurrences(html, "data-law-table")).toBe(1);
    // An explicit view sends one drawing, so the page is even smaller.
    const address = statutePath("wa", children[0]!.cite);
    expect(pageLinks(html, address)).toBeLessThanOrEqual(2);
  });
});

/** The site's count format, without importing a module the mocks replace. */
function formatCount(n: number): string {
  return n.toLocaleString("en-US");
}
