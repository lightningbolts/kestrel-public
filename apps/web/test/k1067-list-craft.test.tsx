// K-1067 (decision 0931), in headless Chrome with the site's own stylesheet: a row's highlight is the
// row and its parts share one line; the workspace's content starts where the wordmark starts; a button
// that opens a card stays put; and a choice that reloads the page keeps the reader's place. The
// confirm dialog is measured in test/k1051-no-swaps.test.tsx.
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { cleanUp, openScene, pageScript } from "./k1051-page";
import { runDir } from "./tmp-setup";
import { AccountBar } from "@/components/AccountBar";
import { ActivityFeed } from "@/components/ActivityFeed";
import { BillTable } from "@/components/BillTable";
import { FoldersButton, WorkspaceFrame } from "@/components/WorkspaceFrame";
import type { BillRow } from "@/lib/data/bills";
import { BrandMark } from "@/components/BrandMark";

vi.mock("@/lib/actions/workspace", () => ({ setPositionAction: async () => undefined, removalImpactAction: async () => ({}) }));
vi.mock("@/lib/actions/savedViews", () => ({ changeViewAction: async () => undefined }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined, refresh: () => undefined, replace: () => undefined, prefetch: () => undefined }),
  usePathname: () => "/w/olive-energy/lists/l1",
  useSearchParams: () => new URLSearchParams(),
}));
vi.setConfig({ testTimeout: 30_000 });

let browser: Browser;
let script = "";
beforeAll(async () => {
  script = await pageScript();
  browser = await launch();
}, 60_000);
afterAll(() => {
  browser?.close();
  cleanUp();
});
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const css = siteCss();

const GRADES = ["strong_oppose", "support_if_amended", "monitor", "oppose_unless_amended"];
const row = (n: number): BillRow =>
  ({
    itemId: `i${n}`, watchlistId: "l1", billId: `b${n}`, identifier: `HB ${4000 + n}`,
    title: n % 2 ? "Vehicles: title; requirements for transfer of title by a dealer; provide for. Amends 14, 41a, 78, 217 and 217c of 1949 PA 300." : "Renewable energy",
    jurisdictionId: n % 2 ? "mi" : "oh", abbr: n % 2 ? "mi" : "oh", chamberKind: "lower", chamberName: "House of Representatives", timeZone: "America/Detroit",
    stage: n % 2 ? "in_committee" : "enacted", lastLive: null, lastActionOn: "2026-10-15", lastAction: "Referred to Committee on Energy", sponsor: "Ana Ruiz",
    sponsorId: null, sponsorParty: "Democratic", sponsorDistrict: "12", position: GRADES[n % 4], reviewDue: n % 2 === 1, positionSetAt: null, removalPositions: 0,
    priority: 2, clientName: null, clientId: null, assigneeId: null, assigneeName: null, addedAt: new Date("2026-01-12T12:00:00Z"),
  }) as unknown as BillRow;

async function list(width: number): Promise<void> {
  const ws = { slug: "olive-energy", canEdit: true, canManage: true, role: "owner", plan: "firm" } as never;
  const table = renderToStaticMarkup(<BillTable ws={ws} rows={[1, 2, 3, 4].map(row)} select="bulk-l1" removeAction={async () => undefined} />);
  const page = renderToStaticMarkup(
    <WorkspaceFrame
      bar={
        <AccountBar user="u1" profile={{ name: "Olive Kestrel" }} workspaceName="Olive Energy">
          <FoldersButton label="Workspace" />
          <a href="#home" className="ws-bar-brand"><BrandMark />Kestrel</a>
        </AccountBar>
      }
      tree={<div className="item">Energy priorities</div>}
    >
      <div className="view"><main className="page"><div className="head"><div><h1>Energy priorities</h1></div></div><div id="content" /></main></div>
    </WorkspaceFrame>,
  ).replace('<div id="content"></div>', `<div class="ws-area">${table}</div>`);
  const file = join(mkdtempSync(join(runDir(), "k1067-")), "page.html");
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>${page}</body></html>`);
  await browser.open(pathToFileURL(file).href, { width, theme: "light" });
}

describe("a list's rows", () => {
  it.each([1440, 1024, 375])("put every part of a row on one line at %i px", async (width) => {
    await list(width);
    const rows = await browser.evaluate<Record<string, number>[]>(`[...document.querySelectorAll(".bill-table tbody tr")].map((t) => {
      const mid = (e) => { const r = e.getBoundingClientRect(); return r.top + r.height / 2; };
      const line = (e) => { const g = document.createRange(); g.selectNodeContents(e); const r = [...g.getClientRects()].find((x) => x.width > 0); return r ? r.top + r.height / 2 : -1; };
      const q = (s) => t.querySelector(s);
      return { box: mid(q(".col-pick input")), bill: line(q(".col-bill a")), title: line(q(".col-title .clamp-3")), stage: mid(q(".pips")), date: line(q(".col-action .note")), position: line(q(".col-position .sel-current")), remove: mid(q(".col-remove button")) };
    })`);
    expect(rows).toHaveLength(4);
    // Half a pixel of room over the site's 1 px, for the fallback fonts this page is drawn in.
    for (const r of rows) for (const [part, y] of Object.entries(r)) expect(Math.abs(y - r.bill!), `${part} at ${width}`).toBeLessThanOrEqual(1.5);
  });

  it("are shaded edge to edge, with every word and control inside the shade", async () => {
    const sheet = css.replace(/\/\*[^]*?\*\//g, "");
    expect(sheet).toMatch(/\.row-glide::before\s*\{[^}]*translate\(var\(--glide-x, 0px\), var\(--glide-y, 0px\)\)/);
    await list(1440);
    const out = await browser.evaluate<string[]>(`[...document.querySelectorAll(".bill-table tbody tr")].flatMap((t) => { const b = t.getBoundingClientRect();
      return [...t.querySelectorAll("a, input, button, .clamp-3, .sel-current")].filter((e) => { const r = e.getBoundingClientRect(); return r.width && (r.left < b.left + 8 || r.right > b.right - 8 || r.top < b.top + 6 || r.bottom > b.bottom - 6); }).map((e) => e.className + " " + e.textContent); })`);
    expect(out).toEqual([]);
  });
});

describe("a stacked row on a phone", () => {
  it("starts every line, and the day above it, on the page's own edge", async () => {
    const e = { eventId: "1", billId: "b1", identifier: "HB 4001", title: "Renewable energy", type: "action.added", text: "Passed Senate", detectedAt: "2026-10-15T12:00:00Z", occurredOn: "2026-10-14", position: "monitor", abbr: "mi", timeZone: "America/Detroit", clientName: null };
    const feed = renderToStaticMarkup(<ActivityFeed events={[e, { ...e, eventId: "2", billId: "b2" }] as never} slug="olive-energy" paged={false} news={new Map()} />);
    const file = join(mkdtempSync(join(runDir(), "k1067-")), "page.html");
    writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body><main class="page"><div class="ws-area">${feed}</div></main></body></html>`);
    await browser.open(pathToFileURL(file).href, { width: 375, theme: "light" });
    const lefts = await browser.evaluate<number[]>(`(() => { const edge = document.querySelector(".ws-area").getBoundingClientRect().left;
      return [...document.querySelectorAll(".ws-area tbody :is(th, td)")].filter((c) => c.textContent.trim()).map((c) => Math.round(c.getBoundingClientRect().left + parseFloat(getComputedStyle(c).paddingLeft) - edge)); })()`);
    expect(lefts.length).toBeGreaterThan(8);
    expect([...new Set(lefts)]).toEqual([0]);
  });
});

describe("the workspace's left edge", () => {
  // K-1083 (decision 0941): the wordmark stands where the public site's does, so where the sidebar
  // reaches past it a page starts under the bar's first link instead, and under the wordmark elsewhere.
  it.each([1024, 1280, 1440, 1920])("is one of the bar's own left edges, with the rule one gutter to its left, at %i px", async (width) => {
    await list(width);
    const at = await browser.evaluate<{ brand: number; links: number; title: number; table: number; rule: number; wide: number }>(`(() => { const x = (s) => document.querySelector(s).getBoundingClientRect();
      return { brand: x(".ws-bar-brand").left, links: x(".ws-bar-links").left, title: x("main h1").left, table: x(".bill-table").left, rule: x(".tree").right, wide: document.documentElement.scrollWidth }; })()`);
    const edge = at.brand > 228 ? at.brand : at.links;
    expect(at.title).toBeCloseTo(edge, 0);
    expect(at.table).toBeCloseTo(edge, 0);
    expect(edge - at.rule).toBeCloseTo(28, 0);
    expect(at.wide).toBeLessThanOrEqual(width);
  });
});

describe("a button that opens a card", () => {
  it.each([1440, 375])("stays put, and so does the page under it, at %i px", async (width) => {
    await openScene(browser, script, "card", { width, css: readFileSync(join(__dirname, "../components/topics/topics.css"), "utf8") });
    const spots = () => browser.evaluate<string>(`JSON.stringify([".topic-filter-card > summary", "#below"].map((s) => { const r = document.querySelector(s).getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; }))`);
    const before = await spots();
    await browser.evaluate(`document.querySelector(".topic-filter-card > summary").click()`);
    await wait(200);
    expect(await spots()).toBe(before);
    const card = await browser.evaluate<{ left: number; right: number }>(`(() => { const r = document.querySelector(".topic-filter-row").getBoundingClientRect(); return { left: r.left, right: r.right }; })()`);
    expect(card.left).toBeGreaterThanOrEqual(0);
    expect(card.right).toBeLessThanOrEqual(width);
    await browser.evaluate(`document.querySelector("#below").dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }))`);
    expect(await browser.evaluate<boolean>(`document.querySelector(".topic-filter-card").open`)).toBe(false);
  });
});

describe("a choice that loads the page again", () => {
  const state = `({ y: scrollY, text: document.querySelector("#results").textContent, opacity: Number(getComputedStyle(document.querySelector("#results")).opacity), spinner: !!document.querySelector(".list-searching") })`;
  type State = { y: number; text: string; opacity: number; spinner: boolean };
  it("keeps the place and the old content, dimmed, until the new content is here", async () => {
    await openScene(browser, script, "reload", { width: 1440 });
    await browser.evaluate(`scrollTo(0, 60)`);
    await browser.evaluate(`document.querySelector("#choice").click()`);
    await wait(420);
    const during = await browser.evaluate<State>(state);
    expect(during).toMatchObject({ y: 60, text: "All legislators" });
    expect(during.opacity).toBeLessThan(0.7);
    await browser.until(`document.querySelector("#results").textContent.includes("person=2")`);
    await wait(350);
    expect(await browser.evaluate<State>(state)).toMatchObject({ y: 60, opacity: 1, spinner: false });
    expect(await browser.evaluate<unknown>(`window.k1051.answer`)).toMatchObject({ scroll: false });
  });
  it("starts an older page of a list at its top, and leaves a link to a part of the page alone", async () => {
    await openScene(browser, script, "reload", { width: 1440 });
    await browser.evaluate(`document.querySelector("#older").click()`);
    expect(await browser.evaluate<unknown>(`window.k1051.answer`)).toMatchObject({ scroll: true });
    await browser.evaluate(`window.k1051.answer = null; document.querySelector("#jump").click()`);
    expect(await browser.evaluate<unknown>(`window.k1051.answer`)).toBeNull();
  });
  it("is on the Dashboard, both topic pages, and Followed legislators, with no loading words of their own", () => {
    for (const f of ["app/w/[ws]/insights/page.tsx", "app/w/[ws]/people/page.tsx", "components/topics/TopicPageView.tsx"]) {
      const src = readFileSync(join(__dirname, "..", f), "utf8");
      // The topic pages name what a long count is reading, through the shared part only (K-1130, decision 0950).
      expect(src).toMatch(f.includes("/topics/") ? /<InPlace thinking=\{THINKING\} \/>/ : /<InPlace( part="[^"]+")? \/>/);
      expect(src).toMatch(/data-in-place=""|<InPlace part=/);
      expect(src).not.toMatch(/Counting new activity|COPY\.loading\b/);
    }
  });
});
