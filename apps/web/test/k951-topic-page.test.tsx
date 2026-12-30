// K-951 part 2: the public topic comparison page. Renders the page through a streaming server
// renderer with mocked shared reads, so both the streamed panels and their loading boundaries are
// checked. Every address link is parsed back through lib/topics/address.ts.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { Writable } from "node:stream";
import type { ReactElement } from "react";
import { renderToPipeableStream, renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/dashboards/topics",
  useSearchParams: () => new URLSearchParams(),
}));

type Handler = (key: readonly unknown[]) => unknown;
const mock = vi.hoisted(() => ({
  calls: [] as unknown[][],
  handler: null as Handler | null,
}));

vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: readonly unknown[], read: (client: unknown) => unknown) => {
    mock.calls.push([...key]);
    const handler = mock.handler;
    if (!handler) throw new Error("no topic handler");
    const out = handler(key);
    if (out instanceof Error) throw out;
    if (out === undefined) return read({});
    return out;
  },
}));

import TopicsPage, { generateMetadata } from "@/app/(public)/dashboards/topics/page";
import { TopicBox } from "@/components/topics/TopicBox";
import { SourcesLoading, TopicLoading, TopicResultsLoading } from "@/components/topics/TopicLoading";
import { TopicMap } from "@/components/topics/TopicMap";
import { COPY, fill } from "@/lib/topics/copy";
import {
  parseTopicAddress,
  termsInWords,
  topicHref,
} from "@/lib/topics/address";
import { billsQuery, interpretTopic, widerTopics } from "@/lib/topics/interpret";
import { isPublic, PUBLIC_ROUTES } from "@/lib/route";
import type {
  CubeCell,
  LoadedLegislature,
  TopicBillRow,
  TopicCube,
  TopicHeadings,
  TopicSectionRow,
} from "@/lib/data/topicCompare";

const loaded: LoadedLegislature[] = [
  { abbr: "us", name: "United States", kind: "federal", timeZone: "America/New_York" },
  { abbr: "wa", name: "Washington", kind: "state", timeZone: "America/Los_Angeles" },
  { abbr: "tx", name: "Texas", kind: "state", timeZone: "America/Chicago" },
  { abbr: "md", name: "Maryland", kind: "state", timeZone: "America/New_York" },
  { abbr: "ca", name: "California", kind: "state", timeZone: "America/Los_Angeles" },
  { abbr: "or", name: "Oregon", kind: "state", timeZone: "America/Los_Angeles" },
];

const cells: CubeCell[] = [
  { abbr: "wa", window: "2025-2026", chamber: "lower", group: "enacted", bills: 5, latest: "2026-03-01" },
  { abbr: "wa", window: "2025-2026", chamber: "upper", group: "open", bills: 3, latest: "2026-04-01" },
  { abbr: "wa", window: "2023-2024", chamber: "lower", group: "ended", bills: 2, latest: "2024-05-01" },
  { abbr: "tx", window: "2025-2026", chamber: "lower", group: "enacted", bills: 25, latest: "2026-05-01" },
  { abbr: "tx", window: "2025-2026", chamber: "lower", group: "open", bills: 1, latest: "2026-02-01" },
  { abbr: "us", window: "2025-2026", chamber: "upper", group: "enacted", bills: 1, latest: "2026-01-01" },
  { abbr: "md", window: "2025-2026", chamber: "lower", group: "open", bills: 2, latest: "2026-02-02" },
  { abbr: "ca", window: "2025-2026", chamber: "lower", group: "ended", bills: 1, latest: "2026-01-15" },
];

const baseCube: TopicCube = { cells, windows: ["2025-2026", "2023-2024"], loaded };

const baseHeadings: TopicHeadings = {
  counts: [
    { abbr: "wa", headings: 4 },
    { abbr: "tx", headings: 2 },
  ],
  codes: [
    { abbr: "wa", sections: 100, headed: true },
    { abbr: "tx", sections: 50, headed: true },
    { abbr: "us", sections: 200, headed: true },
    { abbr: "md", sections: 37372, headed: false },
  ],
  missing: [
    { abbr: "ca", name: "California" },
    { abbr: "or", name: "Oregon" },
  ],
};

const emptyCube: TopicCube = { cells: [], windows: [], loaded };
const emptyHeadings: TopicHeadings = { counts: [], codes: [], missing: [] };

const billRows: TopicBillRow[] = [
  {
    id: "b1",
    identifier: "HB 1000",
    title: "An act about artificial intelligence",
    stage: "enacted",
    group: "enacted",
    session: "2025-2026",
    href: "/bills/wa/2025-2026/hb-1000",
    lastActionOn: "2026-03-01",
    lastAction: "Signed by Governor",
  },
  {
    id: "b2",
    identifier: "SB 2000",
    title: "Another bill about artificial intelligence",
    stage: "in_committee",
    group: "open",
    session: "2025-2026",
    href: "/bills/wa/2025-2026/sb-2000",
    lastActionOn: "2026-04-01",
    lastAction: "Referred to committee",
  },
];

const sectionRows: TopicSectionRow[] = Array.from({ length: 10 }, (_, i) => ({
  id: `s${i}`,
  cite: `RCW 1.1.${i + 1}`,
  heading: `Heading ${i + 1}`,
  kind: "section",
  href: `/law/wa/RCW-1.1.${i + 1}`,
}));

/** The entry a wider part's count is read from: the cube of that part's own page (K-1052). */
function partCube(q: string, key: readonly unknown[], counts: { key: string; bills: number }[]): TopicCube | null {
  if (key[0] !== "topic-cube") return null;
  const part = widerTopics(interpretTopic(q).parts).find((p) => billsQuery([p]) === key[1]);
  if (!part) return null;
  const bills = counts.find((c) => c.key === part.key)!.bills;
  return {
    cells: bills ? [{ abbr: "wa", window: "2025-2026", chamber: "upper", group: "open", bills, latest: null }] : [],
    windows: ["2025-2026"],
    loaded,
  };
}

function baseHandler(key: readonly unknown[]): unknown {
  switch (key[0]) {
    case "topic-cube":
      return baseCube;
    case "topic-headings":
      return baseHeadings;
    case "topic-sources":
      return [{ adapter: "wa-wslws", asOf: "2026-12-22T12:00:00Z" }];
    case "topic-bills": {
      const page = Number(key[6] ?? 1);
      return {
        rows:
          page === 1
            ? billRows
            : [
                { ...billRows[0]!, id: "b3", identifier: "HB 1001" },
                { ...billRows[1]!, id: "b4", identifier: "SB 2001" },
              ],
        total: 30,
      };
    }
    case "topic-sections": {
      const page = Number(key[3] ?? 1);
      return { rows: page === 1 ? sectionRows : sectionRows.slice(0, 2), total: 30 };
    }
    case "topic-state-source":
      return {
        reads: [{ adapter: "wa-wslws", asOf: "2026-12-22T12:00:00Z" }],
        timeZone: "America/Los_Angeles",
      };
    case "topic-fulltext":
      return { hits: [], total: 0, more: false, page: 1, pageSize: 10 };
    default:
      return [];
  }
}

function renderStream(el: ReactElement): Promise<string> {
  return new Promise((resolve, reject) => {
    let html = "";
    const out = new Writable({
      write(chunk, _enc, cb) {
        html += String(chunk);
        cb();
      },
    });
    out.on("finish", () => resolve(html));
    out.on("error", reject);
    const stream = renderToPipeableStream(el, {
      onAllReady() {
        stream.pipe(out);
      },
      onShellError(error) {
        reject(error);
      },
      onError(error) {
        reject(error);
      },
    });
  });
}

type SP = Record<string, string | string[] | undefined>;

async function renderPage(sp: SP = {}, handler: Handler = baseHandler): Promise<string> {
  mock.calls.length = 0;
  mock.handler = handler;
  const tree = await TopicsPage({ searchParams: Promise.resolve(sp) });
  return renderStream(tree as ReactElement);
}

/**
 * Where a part stands on the page. Past 12,800 bytes React sends a finished Suspense block at the end
 * of the stream, and the browser moves it to its placeholder; such a part stands where that is.
 */
function placeOf(html: string, needle: string): number {
  const at = html.indexOf(needle);
  const block = [...html.slice(0, Math.max(at, 0)).matchAll(/<div hidden id="S:(\w+)">/g)].at(-1)?.[1];
  return block === undefined ? at : html.indexOf(`<template id="B:${block}">`);
}

const text = (html: string) =>
  html
    .replace(/<[^>]+>/g, " ")
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, "&")
    .replace(/&quot;/g, '"')
    .replace(/\s+/g, " ")
    .trim();

function row(html: string, abbr: string): string {
  const re = new RegExp(`<tr[^>]*data-abbr="${abbr}"[^>]*>([\\s\\S]*?)</tr>`);
  return re.exec(html)?.[1] ?? "";
}

function hrefs(html: string, prefix = "/dashboards/topics"): string[] {
  return [...html.matchAll(/href="([^"]+)"/g)]
    .map((m) => m[1]!.replace(/&amp;/g, "&"))
    .filter((h) => h.startsWith(prefix));
}

describe.sequential("the topic comparison page (K-951)", () => {
  it("is a public route and reads nothing without q", async () => {
    expect(PUBLIC_ROUTES as readonly string[]).toContain("/dashboards/topics");
    expect(isPublic(TopicsPage)).toBe(true);
    const html = await renderPage({});
    expect(mock.calls).toEqual([]);
    expect(text(html)).toContain(COPY.empty_prompt);
    expect(html).toContain('maxLength="200"');
    expect(html).toContain('action="/dashboards/topics"');
    expect(html).toContain("abortion");
    expect(html).toContain("ice cream shop zoning");
  });

  it("sets the tab title and noindex with q", async () => {
    mock.handler = baseHandler;
    const meta = await generateMetadata({ searchParams: Promise.resolve({ q: "AI" }) });
    expect(meta.title).toBe("AI: topics across legislatures");
    expect(meta.robots).toEqual({ index: false });
    const plain = await generateMetadata({ searchParams: Promise.resolve({}) });
    expect(plain.title).toBe(COPY.page_title);
  });

  it("shows the searched terms and starts both reads from the interpreted query", async () => {
    const html = await renderPage({ q: "How do different states handle AI?" });
    expect(text(html)).toContain(
      fill(COPY.searched_for, { terms: '"artificial intelligence" or "automated decision"' }),
    );
    const heads = mock.calls.map((k) => k[0]);
    expect(heads).toContain("topic-cube");
    expect(heads).toContain("topic-headings");
    const q = interpretTopic("How do different states handle AI?").bills;
    const cubeCall = mock.calls.find((k) => k[0] === "topic-cube")!;
    const headingsCall = mock.calls.find((k) => k[0] === "topic-headings")!;
    expect(cubeCall[1]).toBe(q);
    expect(headingsCall[1]).toBe(interpretTopic("How do different states handle AI?").headings);
    // The raw sentence never names a cache key.
    expect(JSON.stringify(mock.calls)).not.toContain("How do different states handle AI?");
    const billsQueryString = new URLSearchParams({ q }).toString();
    expect(html).toContain(`/bills?${billsQueryString}`);
  });

  it("links every positive count to its state panel and never shows missing or unheaded codes as 0", async () => {
    const html = await renderPage({ q: "AI" });
    const wa = row(html, "wa");
    expect(wa).toMatch(/href="\/dashboards\/topics\?[^"]*group=enacted[^"]*state=wa[^"]*#state"[^>]*>5<\/a>/);
    expect(wa).toMatch(/href="\/dashboards\/topics\?[^"]*group=open[^"]*state=wa[^"]*#state"[^>]*>3<\/a>/);
    expect(wa).toMatch(/href="\/dashboards\/topics\?[^"]*state=wa[^"]*show=sections[^"]*#state"[^>]*>4<\/a>/);

    const us = row(html, "us");
    expect(us).toMatch(/href="[^"]*group=enacted[^"]*state=us[^"]*#state"[^>]*>1<\/a>/);
    expect(us).toContain("<span>0</span>");
    expect(us).not.toMatch(/state=us[^"]*#state"[^>]*>0<\/a>/);

    const md = row(html, "md");
    expect(md).toContain("No headings");
    expect(md).not.toMatch(/data-label="Code sections">\s*<span>0<\/span>/);

    const ca = row(html, "ca");
    expect(ca).toContain("Not loaded");
    expect(text(html)).toContain(
      fill(COPY.codes_missing, { states: "California and Oregon" }),
    );
    expect(text(html)).toContain(fill(COPY.codes_unheaded, { states: "Maryland" }));

    // A legislature with no matching bills is folded behind the others_none line.
    expect(html).toMatch(/<details class="topic-others"><summary>1 legislatures with no matching bills/);
    const mainTable = html.slice(html.indexOf('data-topic-table=""'), html.indexOf("</table>"));
    expect(mainTable).not.toContain('data-abbr="or"');
    expect(html.slice(html.indexOf("topic-others"))).toContain('data-abbr="or"');
  });

  it("keeps every filter and drops page when one changes", async () => {
    const html = await renderPage({
      q: "AI",
      years: "2025-2026",
      chamber: "upper",
      status: "open",
      sort: "enacted",
      page: "2",
    });
    const links = hrefs(html);
    const house = links.find((h) => /chamber=lower/.test(h))!;
    const houseAddr = parseTopicAddress(Object.fromEntries(new URL(house, "https://k.test").searchParams));
    expect(houseAddr).toMatchObject({
      years: "2025-2026",
      chamber: "lower",
      status: "open",
      sort: "enacted",
      page: 1,
    });
    expect(house).not.toContain("page=");
    const total = /href="([^"]+)"[^>]*>Bills<\/a>/.exec(html)![1]!.replace(/&amp;/g, "&");
    const totalAddr = parseTopicAddress(Object.fromEntries(new URL(total, "https://k.test").searchParams));
    expect(totalAddr).toMatchObject({
      years: "2025-2026",
      chamber: "upper",
      status: "open",
      sort: "total",
      page: 1,
    });
    expect(total).not.toContain("page=");
    expect(html).toContain("data-hold-nav");
  });

  it("shows no map and few_bills under 20 bills", async () => {
    const html = await renderPage({ q: "AI", status: "open" });
    expect(text(html)).toContain(COPY.few_bills);
    expect(html).not.toContain('class="tilegrid"');
    expect(html).toContain('data-topic-table=""');
  });

  it("lets a count or tile open its panel: no hold-my-place mark, no browser tooltip or stock control", async () => {
    const html = await renderPage({ q: "abortion" });
    // Walk the tags, keeping the open ones, so each link is checked with everything it sits in.
    const open: string[] = [];
    let opens = 0;
    for (const [tag, close, name] of html.replace(/<(script|style)[\s\S]*?<\/\1>/g, "").matchAll(/<(\/?)([a-z][a-z0-9]*)\b[^>]*>/g)) {
      if (close) {
        while (open.length > 0 && !open.pop()!.startsWith(`<${name}`));
        continue;
      }
      if (name === "a" && /href="[^"]*#state"/.test(tag)) {
        opens += 1;
        expect([...open, tag].filter((t) => /data-(hold-nav|keep-scroll|toggle)=/.test(t))).toEqual([]);
      }
      if (!/^(br|hr|img|input|link|meta|path|circle|rect|line)$/.test(name!) && !tag.endsWith("/>")) open.push(tag);
    }
    expect(opens).toBeGreaterThan(0);
    expect(html).not.toMatch(/<a[^>]* title="/);
    expect(html).toContain("dash dash-bands topic-page");
    // A hidden tooltip on the right-hand tiles widened the page to 429 px on a 375 px phone.
    const css = readFileSync(join(process.cwd(), "components/topics/topics.css"), "utf8");
    expect(css).toContain(".topic-map [data-tip]::after { display: none; }");
    expect(html).not.toMatch(/<(select|input type="date")/);
  });

  it("draws the tile map, Congress link, accessible names, and tile links", async () => {
    const html = await renderPage({ q: "AI" });
    expect(html).toContain('class="tilegrid"');
    expect(html).toContain('aria-label="Washington: 10 bills"');
    expect(html).toContain('aria-label="Texas: 26 bills"');
    expect(html).toContain('href="/dashboards/topics?q=AI&amp;state=us#state"');
    const tx = hrefs(html).find((h) => h.includes("state=tx#state") && h.includes("q=AI"))!;
    expect(tx).toBeTruthy();
    const mapPanel = html.slice(
      html.indexOf('id="topic-answer-title"'),
      html.indexOf('id="topic-table-title"'),
    );
    expect(text(mapPanel)).toContain("Congress: 1 bill");
    expect(text(mapPanel)).toContain("Dec 22, 2026");
    const waName = /<td data-label=""><a[^>]*href="([^"]+)"[^>]*>Washington<\/a>/.exec(row(html, "wa"))?.[1]?.replace(/&amp;/g, "&");
    expect(waName).toBeTruthy();
    expect(parseTopicAddress(Object.fromEntries(new URL(waName!, "https://k.test").searchParams))).toMatchObject({
      q: "AI",
      state: "wa",
    });
  });

  it("opens a state panel with paged bills, sections, close link, and source line", async () => {
    const html = await renderPage({ q: "AI", state: "wa" });
    expect(html).toContain('id="state"');
    expect(text(html)).toContain("Matching bills: Washington");
    expect(text(html)).toContain("Matching code sections: Washington");
    expect(text(html)).toContain("Bills 1 to 2 of 30.");
    expect(text(html)).toContain("RCW 1.1.1");
    expect(html).toContain("Next page");
    expect(html).toContain("All sections");
    expect(text(html)).toContain(COPY.close_state);
    expect(text(html)).toContain("As of Dec 22, 2026");
    expect(html).toContain("HB 1000");
    expect(html).toContain("/bills/wa/2025-2026/hb-1000");
    // The page's page=2 goes to the bills pager and keeps the state panel.
    const p2 = await renderPage({ q: "AI", state: "wa", page: "2" });
    expect(text(p2)).toContain("Bills 26 to 27 of 30.");
    expect(p2).toContain("HB 1001");
    // show=sections pages the sections list; the bills list stays on page 1 and its pager
    // offers show=bills.
    const sec = await renderPage({ q: "AI", state: "wa", show: "sections", page: "2" });
    expect(text(sec)).toContain("Sections 26 to 27 of 30.");
    expect(sec).toContain("/law/wa/RCW-1.1.1");
    expect(text(sec)).toContain("Bills 1 to 2 of 30.");
    expect(sec).toContain("HB 1000");
    const secBlock = /data-topic-bills=""[\s\S]*?<\/table>([\s\S]*?)<\/nav>/.exec(sec)?.[1] ?? "";
    const nextBills = /<a[^>]*href="([^"]+)"[^>]*>Next page[\s\S]*?<\/a>/.exec(secBlock)?.[1]?.replace(/&amp;/g, "&");
    expect(nextBills).toBeTruthy();
    const nextBillsAddr = parseTopicAddress(
      Object.fromEntries(new URL(nextBills!, "https://k.test").searchParams),
    );
    expect(nextBillsAddr).toMatchObject({ show: "bills", page: 2, state: "wa" });
  });

  it("opens one place named in the sentence and limits several places with a link", async () => {
    const one = await renderPage({ q: "immigration in Texas" });
    expect(one).toContain('id="state"');
    expect(text(one)).toContain("Matching bills: Texas");
    expect(one).toContain("state=all");
    const several = await renderPage({ q: "immigration in Texas and Ohio" });
    expect(several).not.toContain('id="state"');
    const table = several.slice(several.indexOf('data-topic-table=""'), several.indexOf("</table>"));
    expect(table).toContain('data-abbr="tx"');
    expect(table).not.toContain('data-abbr="wa"');
    expect(text(several)).toContain("Ohio and Texas");
    expect(several).toContain("All legislatures");
    // state=all suppresses the place filter and opens no panel.
    const all = await renderPage({ q: "immigration in Texas and Ohio", state: "all" });
    expect(all).not.toContain('id="state"');
    expect(all).toContain('data-abbr="wa"');
  });

  it("shows no match and wider links with their own counts when a topic has no bills", async () => {
    const counts = [
      { key: "ice-cream", bills: 12 },
      { key: "zoning", bills: 1 },
      { key: "dairy", bills: 0 },
      { key: "food-service", bills: 7 },
    ];
    const html = await renderPage(
      {
        q: "ice cream shop zoning laws",
        years: "2025-2026",
        chamber: "upper",
        status: "open",
        sort: "enacted",
        state: "wa",
        page: "2",
      },
      (key) => {
        if (key[0] === "topic-cube") return partCube("ice cream shop zoning laws", key, counts) ?? emptyCube;
        if (key[0] === "topic-headings") return emptyHeadings;
        if (key[0] === "topic-sources") return [];
        if (key[0] === "topic-fulltext") return baseHandler(key);
        return baseHandler(key);
      },
    );
    const words = text(html);
    expect(words).toContain(COPY.no_match_title);
    expect(words).toContain(COPY.no_match_body);
    expect(words).toContain(COPY.wider_title);
    expect(words).toContain(COPY.wider_help);
    expect(html).not.toContain('class="tilegrid"');
    expect(html).not.toContain('data-topic-table=""');
    expect(html.indexOf(COPY.no_match_title)).toBeLessThan(html.indexOf(COPY.wider_title));

    const block = /data-wider-topics=""[\s\S]*?<\/section>/.exec(html)?.[0] ?? "";
    expect(block).not.toBe("");
    const links = [...block.matchAll(/<a[^>]*href="([^"]+)"[^>]*>([\s\S]*?)<\/a>/g)].map((m) => ({
      href: m[1]!.replace(/&amp;/g, "&"),
      label: text(m[2]!),
    }));
    expect(links.map((l) => l.label)).toEqual([
      "ice cream",
      "zoning",
      "dairy",
      "food service and food safety",
    ]);
    for (const link of links) {
      const u = new URL(link.href, "https://k.test");
      const sp = Object.fromEntries(u.searchParams);
      expect(u.pathname).toBe("/dashboards/topics");
      expect(sp.q).toBe(link.label);
      expect(sp.years).toBe("2025-2026");
      expect(sp.chamber).toBe("upper");
      expect(sp.status).toBe("open");
      expect(sp.sort).toBe("enacted");
      expect(sp.state).toBeUndefined();
      expect(sp.page).toBeUndefined();
    }
    const blockText = text(block);
    expect(blockText).toContain(fill(COPY.wider_count_many, { count: "12" }));
    expect(blockText).toContain(fill(COPY.wider_count_one, { count: "1" }));
    expect(blockText).toContain(COPY.wider_none);
    expect(blockText).toContain(fill(COPY.wider_count_many, { count: "7" }));
  });

  it("puts the wider block after the table when 1 to 19 bills match", async () => {
    const smallCube: TopicCube = {
      cells: [
        { abbr: "tx", window: "2025-2026", chamber: "lower", group: "open", bills: 3, latest: "2026-04-01" },
      ],
      windows: ["2025-2026"],
      loaded: [loaded[2]!],
    };
    const html = await renderPage({ q: "ice cream shop zoning laws" }, (key) => {
      if (key[0] === "topic-cube") {
        const counts = [
          { key: "ice-cream", bills: 1 },
          { key: "zoning", bills: 2 },
          { key: "dairy", bills: 0 },
          { key: "food-service", bills: 3 },
        ];
        return partCube("ice cream shop zoning laws", key, counts) ?? smallCube;
      }
      if (key[0] === "topic-headings") return emptyHeadings;
      return baseHandler(key);
    });
    expect(html).toContain('data-topic-table=""');
    expect(html).toContain("data-wider-topics");
    expect(placeOf(html, "data-topic-table")).toBeGreaterThan(-1);
    expect(placeOf(html, "data-wider-topics")).toBeGreaterThan(placeOf(html, "data-topic-table"));
    expect(text(html)).toContain(COPY.wider_title);
  });

  it("shows no wider block when 20 or more bills match", async () => {
    const html = await renderPage({ q: "ice cream shop zoning laws" });
    expect(text(html)).not.toContain(COPY.wider_title);
    expect(html).not.toContain("data-wider-topics");
    // One cube, the topic's own: no part is counted.
    expect(new Set(mock.calls.filter((k) => k[0] === "topic-cube").map((k) => k[1])).size).toBe(1);
  });

  it("keeps wider links and shows no count when the count read fails", async () => {
    const html = await renderPage({ q: "ice cream shop zoning laws" }, (key) => {
      if (key[0] === "topic-cube") {
        const isPart = widerTopics(interpretTopic("ice cream shop zoning laws").parts).some((p) => billsQuery([p]) === key[1]);
        return isPart ? new Error("count read failed") : emptyCube;
      }
      if (key[0] === "topic-headings") return emptyHeadings;
      if (key[0] === "topic-sources") return [];
      if (key[0] === "topic-fulltext") return baseHandler(key);
      return baseHandler(key);
    });
    const block = /data-wider-topics=""[\s\S]*?<\/section>/.exec(html)?.[0] ?? "";
    expect(block).not.toBe("");
    const blockText = text(block);
    expect(blockText).toContain(COPY.wider_title);
    for (const label of ["ice cream", "zoning", "dairy", "food service and food safety"]) {
      expect(blockText).toContain(label);
    }
    expect(blockText).not.toMatch(/\d/);
    expect(blockText).not.toContain(COPY.wider_none);
  });

  it("shows the timeout text in place, never an error page", async () => {
    const timeout = Object.assign(new Error("canceling statement due to statement timeout"), { code: "57014" });
    const html = await renderPage({ q: "AI" }, (key) => {
      if (key[0] === "topic-cube") return timeout;
      return baseHandler(key);
    });
    expect(text(html)).toContain(COPY.timeout);
    expect(html).not.toContain('data-topic-table=""');
    // A full-text timeout leaves the full-text panel out, without the timeout text.
    const full = await renderPage({ q: "AI", status: "open" }, (key) => {
      if (key[0] === "topic-fulltext") return timeout;
      return baseHandler(key);
    });
    expect(text(full)).not.toContain(COPY.fulltext_title);
    expect(text(full)).not.toContain(COPY.timeout);
  });

  it("shows no_match_title and no_match_body when a topic has nothing", async () => {
    const empty: Handler = (key) => {
      if (key[0] === "topic-cube") return emptyCube;
      if (key[0] === "topic-headings") return emptyHeadings;
      if (key[0] === "topic-sources") return [];
      return baseHandler(key);
    };
    const html = await renderPage({ q: "AI" }, empty);
    expect(text(html)).toContain(COPY.no_match_title);
    expect(text(html)).toContain(COPY.no_match_body);
    expect(html).not.toContain('class="tilegrid"');
    expect(html).not.toContain('data-topic-table=""');
  });

  it("has no part field in the address", () => {
    const addr = parseTopicAddress({ q: "ice cream shop zoning laws", part: "zoning" });
    expect(Object.hasOwn(addr, "part")).toBe(false);
    expect(addr.active.parts.map((p) => p.key)).toEqual(["ice-cream", "zoning"]);
    expect(topicHref(addr)).not.toContain("part=");
  });

  it("shows the timeout text when the code headings time out", async () => {
    const timeout = Object.assign(new Error("canceling statement due to statement timeout"), { code: "57014" });
    const html = await renderPage({ q: "AI" }, (key) => {
      if (key[0] === "topic-headings") return timeout;
      return baseHandler(key);
    });
    expect(text(html)).toContain(COPY.timeout);
  });

  it("shows the full text panel when it has hits", async () => {
    const handler: Handler = (key) => {
      if (key[0] === "topic-fulltext") {
        return {
          hits: [
            {
              billId: "b9",
              identifier: "HB 900",
              title: "A bill whose text mentions it",
              stage: "introduced",
              abbr: "wa",
              stateName: "Washington",
              session: "2025-2026",
              path: "/bills/wa/2025-2026/hb-900",
              versionId: "v1",
              versionLabel: "Original",
              versionDate: "2026-01-01",
              latest: true,
              charStart: 0,
              charEnd: 10,
              rank: 1,
            },
          ],
          total: 1,
          more: false,
          page: 1,
          pageSize: 10,
        };
      }
      return baseHandler(key);
    };
    const html = await renderPage({ q: "AI", status: "open" }, handler);
    expect(text(html)).toContain(COPY.fulltext_title);
    expect(text(html)).toContain(COPY.fulltext_help);
    expect(html).toContain("/bills/wa/2025-2026/hb-900");
  });

  it("ignores unknown values and keeps every link round-tripping through address.ts", async () => {
    const html = await renderPage({
      q: "AI",
      chamber: "middle",
      status: "nope",
      sort: "evil",
      years: "banana",
      state: "zz",
      show: "wat",
      page: "abc",
    });
    for (const junk of ["middle", "nope", "evil", "banana", "zz", "wat", "abc"]) {
      expect(JSON.stringify(mock.calls), junk).not.toContain(junk);
    }
    const addr = parseTopicAddress({ q: "AI", sort: "evil", chamber: "middle", state: "zz" });
    expect(addr).toMatchObject({
      sort: "total",
      chamber: null,
      state: null,
      show: "bills",
      page: 1,
    });
    expect(Object.hasOwn(addr, "part")).toBe(false);

    for (const href of hrefs(html)) {
      const u = new URL(href, "https://k.test");
      const sp = Object.fromEntries(u.searchParams);
      const parsed = parseTopicAddress(sp);
      const rebuilt = topicHref(parsed);
      const again = new URL(rebuilt, "https://k.test");
      expect(again.pathname + again.search, href).toBe(u.pathname + u.search);
    }
  });

  it("keeps the whole heading query in cache keys when two topics share 200 characters", async () => {
    const first = interpretTopic("governance and zoning");
    const second = interpretTopic("governance and parking");
    expect(first.parts).toHaveLength(2);
    expect(second.parts).toHaveLength(2);
    expect(first.headings.length).toBeGreaterThan(200);
    expect(first.headings.slice(0, 200)).toBe(second.headings.slice(0, 200));
    expect(second.headings).not.toBe(first.headings);
    await renderPage({ q: "governance and zoning" });
    const firstKey = mock.calls.find((k) => k[0] === "topic-headings")![1];
    await renderPage({ q: "governance and parking" });
    const secondKey = mock.calls.find((k) => k[0] === "topic-headings")![1];
    expect(firstKey).toBe(first.headings);
    expect(secondKey).toBe(second.headings);
    expect(secondKey).not.toBe(firstKey);
  });

  it("uses others_filtered under filters and others_none only without one", async () => {
    const plain = await renderPage({ q: "AI" });
    expect(text(plain)).toContain(fill(COPY.others_none, { count: "1" }));
    const filtered = await renderPage({ q: "AI", status: "open" });
    expect(text(filtered)).toContain(fill(COPY.others_filtered, { count: "3" }));
    expect(text(filtered)).not.toContain(fill(COPY.others_none, { count: "3" }));
  });

  it("uses none_in_state_filtered in the state panel only under filters", async () => {
    const emptyState: Handler = (key) => {
      if (key[0] === "topic-bills" || key[0] === "topic-sections") return { rows: [], total: 0 };
      return baseHandler(key);
    };
    const plain = await renderPage({ q: "AI", state: "wa" }, emptyState);
    expect(text(plain)).toContain(COPY.none_in_state);
    expect(text(plain)).not.toContain(COPY.none_in_state_filtered);
    const filtered = await renderPage({ q: "AI", state: "wa", status: "open" }, emptyState);
    expect(text(filtered)).toContain(COPY.none_in_state_filtered);
  });

  it("shows no_match_filtered with a clear filters link and keeps filters visible", async () => {
    const html = await renderPage({
      q: "AI",
      chamber: "upper",
      status: "ended",
      sort: "name",
    });
    const words = text(html);
    expect(words).toContain(COPY.no_match_filtered);
    expect(words).toContain(COPY.clear_filters);
    expect(html).toContain('class="topic-filters"');
    expect(html).not.toContain('class="tilegrid"');
    expect(html).not.toContain('data-topic-table=""');
    const clear = /<a[^>]*href="([^"]+)"[^>]*>Clear filters<\/a>/.exec(html)?.[1]?.replace(/&amp;/g, "&");
    expect(clear).toBeTruthy();
    const addr = parseTopicAddress(Object.fromEntries(new URL(clear!, "https://k.test").searchParams));
    expect(addr).toMatchObject({
      q: "AI",
      years: null,
      chamber: null,
      status: null,
      group: null,
      sort: "name",
    });
  });

  it("filters the state panel bills by group else status, and filterWords leaves out the sort", async () => {
    const html = await renderPage({
      q: "AI",
      state: "wa",
      chamber: "upper",
      status: "open",
      group: "enacted",
      sort: "name",
    });
    const billsCall = mock.calls.find((k) => k[0] === "topic-bills")!;
    expect(billsCall[5]).toBe("enacted");
    const filterText = text(
      /<p class="topic-state-filters">([\s\S]*?)<\/p>/.exec(html)?.[1] ?? "",
    );
    expect(filterText).toContain(COPY.group_enacted);
    expect(filterText).not.toContain(COPY.group_open);
    expect(filterText).not.toContain("Name");
    const plain = await renderPage({ q: "AI", state: "wa" });
    expect(text(/<p class="topic-state-filters">([\s\S]*?)<\/p>/.exec(plain)?.[1] ?? "")).toBe("All years");
    await renderPage({ q: "AI", state: "wa", status: "open" });
    const statusCall = mock.calls.find((k) => k[0] === "topic-bills")!;
    expect(statusCall[5]).toBe("open");
    const addr = parseTopicAddress({ q: "AI", group: "enacted" });
    expect(addr.group).toBe("enacted");
    expect(parseTopicAddress({ q: "AI", group: "nope" }).group).toBeNull();
  });

  it("clears group on a map tile, a legislature name, and closing the panel", async () => {
    const html = await renderPage({ q: "AI", state: "wa", group: "enacted" });
    const txTile = hrefs(html).find((h) => h.includes("state=tx#state"))!;
    expect(new URL(txTile, "https://k.test").searchParams.get("group")).toBeNull();
    const nameHref = /<td data-label=""><a[^>]*href="([^"]+)"/.exec(row(html, "wa"))?.[1]?.replace(/&amp;/g, "&");
    expect(nameHref).toBeTruthy();
    expect(
      parseTopicAddress(Object.fromEntries(new URL(nameHref!, "https://k.test").searchParams)),
    ).toMatchObject({ state: "wa", group: null });
    const close = /<a[^>]*href="([^"]+)"[^>]*>Close panel[\s\S]*?<\/a>/.exec(html)?.[1]?.replace(/&amp;/g, "&");
    expect(close).toBeTruthy();
    expect(new URL(close!, "https://k.test").searchParams.get("group")).toBeNull();
  });

  it("names combined terms in searched for when several parts are searched", async () => {
    const topic = interpretTopic("zoning and parking");
    expect(topic.parts).toHaveLength(2);
    expect(termsInWords(topic.parts)).toBe('"zoning" or "land use", and "parking"');
    expect(termsInWords(interpretTopic("zoning").parts)).toContain('"zoning ordinance"');
    const html = await renderPage({ q: "zoning and parking" });
    expect(text(html)).toContain(
      fill(COPY.searched_for, { terms: '"zoning" or "land use", and "parking"' }),
    );
  });

  it("shows the full text panel when no bills match, and none when it has no hits", async () => {
    const hit = {
      billId: "b9",
      identifier: "HB 900",
      title: "A bill whose text mentions it",
      stage: "introduced",
      abbr: "wa",
      stateName: "Washington",
      session: "2025-2026",
      path: "/bills/wa/2025-2026/hb-900",
      versionId: "v1",
      versionLabel: "Original",
      versionDate: "2026-01-01",
      latest: true,
      charStart: 0,
      charEnd: 10,
      rank: 1,
    };
    const withHits = await renderPage({ q: "AI" }, (key) => {
      if (key[0] === "topic-cube") return emptyCube;
      if (key[0] === "topic-headings") return emptyHeadings;
      if (key[0] === "topic-sources") return [];
      if (key[0] === "topic-fulltext") {
        return { hits: [hit], total: 1, more: false, page: 1, pageSize: 10 };
      }
      return baseHandler(key);
    });
    expect(text(withHits)).toContain(COPY.fulltext_title);
    expect(text(withHits)).toContain(COPY.fulltext_help);
    expect(withHits).toContain("/bills/wa/2025-2026/hb-900");
    const noHits = await renderPage({ q: "AI" }, (key) => {
      if (key[0] === "topic-cube") return emptyCube;
      if (key[0] === "topic-headings") return emptyHeadings;
      if (key[0] === "topic-sources") return [];
      if (key[0] === "topic-fulltext") {
        return { hits: [], total: 0, more: false, page: 1, pageSize: 10 };
      }
      return baseHandler(key);
    });
    expect(text(noHits)).not.toContain(COPY.fulltext_title);
  });

  it("shows local note, code notes, and sources on the no-match page", async () => {
    const headings: TopicHeadings = {
      counts: [],
      codes: [
        { abbr: "wa", sections: 100, headed: true },
        { abbr: "md", sections: 37372, headed: false },
      ],
      missing: [{ abbr: "ca", name: "California" }],
    };
    const html = await renderPage({ q: "ice cream shop zoning laws" }, (key) => {
      if (key[0] === "topic-cube") return emptyCube;
      if (key[0] === "topic-headings") return headings;
      if (key[0] === "topic-sources") {
        return [{ adapter: "wa-wslws", asOf: "2026-12-22T12:00:00Z" }];
      }
      if (key[0] === "topic-fulltext") {
        return { hits: [], total: 0, more: false, page: 1, pageSize: 10 };
      }
      return baseHandler(key);
    });
    const words = text(html);
    expect(words).toContain(COPY.no_match_body);
    expect(words).toContain(COPY.local_note);
    expect(words).toContain(fill(COPY.codes_missing, { states: "California" }));
    expect(words).toContain(fill(COPY.codes_unheaded, { states: "Maryland" }));
    expect(words).toContain("Dec 22, 2026");
  });

  it("uses no support or oppose wording", async () => {
    const html = await renderPage({ q: "AI" });
    const words = text(html);
    expect(words).not.toMatch(/\bsupports?\b/i);
    expect(words).not.toMatch(/\bopposes?\b/i);
    expect(words).not.toMatch(/\bno law\b/i);
  });

  it("puts the topic box on a dashboard with the state hidden field", () => {
    const html = renderToStaticMarkup(<TopicBox state="wa" />);
    expect(text(html)).toContain(COPY.dash_title);
    expect(text(html)).toContain(COPY.dash_lede);
    expect(html).toContain('type="hidden" name="state" value="wa"');
    expect(html).toContain('action="/dashboards/topics"');
  });

  it("leaves a legislature with no matching bills unshaded and out of the lowest step", () => {
    const row = (abbr: string, name: string, total: number) => ({ abbr, name, kind: "state", total });
    const html = renderToStaticMarkup(
      <TopicMap
        rows={[row("wa", "Washington", 0), row("or", "Oregon", 12), row("ca", "California", 40)]}
        totalBills={52}
        addr={parseTopicAddress({ q: "abortion" })}
      />,
    );
    const tile = (abbr: string) => new RegExp(`data-abbr="${abbr}"[^>]*>(<a [^>]*>)`).exec(html)![1]!;
    expect(tile("wa")).not.toContain("tile-s");
    expect(tile("or")).toContain("tile-s");
    expect(text(html)).toContain("0");
    expect(text(html)).not.toMatch(/\b0 to \d/);
  });

  it("puts an opened legislature's panel between the map and the table", async () => {
    const html = await renderPage({ q: "abortion", state: "wa" });
    const at = (needle: string) => html.indexOf(needle);
    // The panel streams in after the table, so its place is where its placeholder stands.
    const parts = [...html.slice(0, html.lastIndexOf('id="state"')).matchAll(/<div hidden id="S:(\w+)">/g)];
    const place = at(`<template id="B:${parts.at(-1)![1]}">`);
    expect(at('id="topic-answer-title"')).toBeGreaterThan(-1);
    expect(place).toBeGreaterThan(at('id="topic-answer-title"'));
    expect(at('id="topic-table-title"')).toBeGreaterThan(place);
    // Its skeleton stands there under the same id (K-1231), so the page can glide to it at once.
    const skeleton = at('id="state"');
    expect(skeleton).toBeGreaterThan(place);
    expect(at('id="topic-table-title"')).toBeGreaterThan(skeleton);
  });

  // K-1064 (decision 0928): the page answers before it maps.
  it("leads with how many bills, where, and what became of them, each outcome a filter", async () => {
    const html = await renderPage({ q: "AI" });
    const answer = html.slice(html.indexOf('id="topic-answer-title"'), html.indexOf('class="tilegrid"'));
    const words = text(answer);
    const bills = cells.reduce((n, c) => n + c.bills, 0);
    expect(words).toContain(`${bills} bills in `);
    const sum = (g: string) => cells.filter((c) => c.group === g).reduce((n, c) => n + c.bills, 0);
    for (const g of ["enacted", "open", "ended"]) {
      expect(answer).toMatch(new RegExp(`href="[^"]*status=${g}"[^>]*><strong>${sum(g)}</strong>`));
    }
    expect(words).toContain("Most are in Texas 26");
    // The outcomes stay whole while one is chosen, so the reader can move between them.
    const open = await renderPage({ q: "AI", status: "open" });
    expect(open).toMatch(new RegExp(`status=enacted"[^>]*><strong>${sum("enacted")}</strong>`));
    expect(open).toMatch(/status=open" [^>]*aria-current="true"|aria-current="true"[^>]*status=open"/);
    expect(text(open)).toContain(`${sum("open")} bills in `);
  });

  it("puts each legislature's number on its tile and in the table's Bills column", async () => {
    const html = await renderPage({ q: "AI" });
    expect(html).toMatch(/TX<small>26<\/small>/);
    expect(row(html, "tx")).toMatch(/data-label="Bills"><a[^>]*>26<\/a>/);
  });

  it("holds the place of every part still loading with the shared in-page skeleton", () => {
    const page = readFileSync(join(__dirname, "../components/topics/TopicPageView.tsx"), "utf8");
    const fallbacks = [...page.matchAll(/<Suspense\b[^]*?fallback=\{([^}]*)\}/g)].map((m) => m[1]!);
    expect(fallbacks.length).toBeGreaterThan(4);
    for (const f of fallbacks) expect(f).toMatch(/^<(TopicLoading|TopicResultsLoading|SourcesLoading)\b/);
    for (const el of [<TopicLoading key="a" />, <TopicLoading key="b" panel />, <TopicResultsLoading key="d" q="AI" />, <SourcesLoading key="c" />]) {
      expect(renderToStaticMarkup(el)).toContain('aria-busy="true" data-skeleton=""');
    }
  });
});
