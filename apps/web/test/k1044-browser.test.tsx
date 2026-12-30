// K-1044: the workspace defects from the owner's live screenshots (dark theme, wide desktop), read in
// headless Chrome with the site's own stylesheet. Item 1, the bulk bar with nothing ticked; item 2,
// table checkboxes that move; item 4, words broken mid-word and cells too narrow for their values;
// item 6, the forms that open in place.
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { BulkBar } from "@/components/BulkBar";
import { AccountBar } from "@/components/AccountBar";
import { FoldersButton, WorkspaceFrame } from "@/components/WorkspaceFrame";
import { BillTable } from "@/components/BillTable";
import { MenuSelect } from "@/components/MenuSelect";
import { Unfold } from "@/components/Unfold";
import { closesDraft, TopicAlerts } from "@/app/w/[ws]/settings/alerts/TopicAlerts";
import type { BillRow } from "@/lib/data/bills";
import { BrandMark } from "@/components/BrandMark";
import { runDir } from "./tmp-setup";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined, refresh: () => undefined, replace: () => undefined, prefetch: () => undefined }),
  usePathname: () => "/w/olive-energy/lists/l1",
  useSearchParams: () => new URLSearchParams(),
}));

let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 30_000);
afterAll(() => browser?.close());

const APP = join(__dirname, "..");
const css = [siteCss(), readFileSync(join(APP, "components/topics/topics.css"), "utf8")].join("\n");
function page(body: string): string {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>${body}</body></html>`;
}
async function show(body: string, width: number, opts: { theme?: "light" | "dark"; reduceMotion?: boolean } = {}): Promise<void> {
  const file = join(mkdtempSync(join(runDir(), "k1044-")), "page.html");
  writeFileSync(file, page(body));
  await browser.open(pathToFileURL(file).href, { width, theme: opts.theme ?? "dark", reduceMotion: opts.reduceMotion });
}
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

const opts = (labels: string[]) => labels.map((l, i) => ({ value: String(i), label: l }));
function bulkBar(): string {
  return renderToStaticMarkup(
    <BulkBar
      form="bulk-l1"
      action={async () => undefined}
      ask={async () => ({})}
      owners={opts(["Assign to me", "Unassign", "Marcus Member"])}
      grades={opts(["Support", "Oppose unless amended"])}
      holders={opts(["Olive Energy Partners", "Great Lakes Utility Coalition"])}
      lists={opts(["Storage siting"])}
    />,
  );
}
// The list page as BulkBar leaves it with scripts on: the dock floats over the rows inside the zone.
function listPage(empty: boolean): string {
  const rows = Array.from({ length: 12 }, (_, i) => `<tr><td class="col-pick"><label class="bulk-pick"><input type="checkbox" data-bulk-row form="bulk-l1" value="i${i}"></label></td><td class="col-bill">HB ${1000 + i}</td><td class="col-title">Concerning energy storage siting ${i}</td></tr>`).join("");
  const bar = bulkBar()
    .replace('class="bulk-dock"', 'class="bulk-dock" data-floating=""')
    .replace('class="bulk-bar"', `class="bulk-bar" data-floating="" data-motion=""${empty ? ' data-empty=""' : ""}`);
  return `<main class="page"><div class="ws-area"><div class="bulk-zone" style="--bulk-head: 40px; --bulk-room: 140px"><div class="box scroll-x"><table class="t bill-table" data-bulk-table="bulk-l1"><thead><tr><th class="col-pick"></th><th class="col-bill">Bill</th><th class="col-title">Title</th></tr></thead><tbody>${rows}</tbody></table></div>${bar}</div><p id="after">Under the table</p></div></main>`;
}

describe("item 1: the bulk bar with nothing ticked", () => {
  it("no rule turns visibility back on under a hidden ancestor", () => {
    // `visibility: visible` on a descendant shows it inside a hidden container (the bulk bar's
    // MenuSelect labels). `inherit` shows it only where its container shows.
    const offenders = [...css.matchAll(/(^|[;{\s])visibility:\s*visible\b/g)].map((m) => css.slice(Math.max(0, m.index! - 80), m.index! + 30));
    expect(offenders).toEqual([]);
  });

  it.each([1440, 2000, 375])("hides, unfocusable and unclickable, every part of the bar at %i px", async (width) => {
    await show(listPage(true), width);
    const m = await browser.evaluate<{ visible: string[]; focused: string[]; hit: string[]; bar: string }>(`(() => {
      const bar = document.querySelector(".bulk-bar");
      const all = [...bar.querySelectorAll("*")];
      const visible = all.filter((e) => getComputedStyle(e).visibility === "visible").map((e) => e.tagName + "." + e.className + ":" + e.textContent.slice(0, 20));
      const focused = [];
      for (const e of all) { if (typeof e.focus !== "function") continue; e.focus(); if (document.activeElement === e) focused.push(e.tagName + ":" + e.textContent.slice(0, 20)); }
      const hit = [];
      for (const e of all) { const r = e.getBoundingClientRect(); if (!r.width || !r.height) continue;
        const x = r.left + r.width / 2, y = r.top + r.height / 2; if (y < 0 || y > innerHeight) continue;
        const at = document.elementFromPoint(x, y); if (at && bar.contains(at)) hit.push(e.tagName + ":" + e.textContent.slice(0, 20)); }
      return { visible, focused, hit, bar: getComputedStyle(bar).visibility };
    })()`);
    expect(m.bar).toBe("hidden");
    expect(m.visible).toEqual([]);
    expect(m.focused).toEqual([]);
    expect(m.hit).toEqual([]);
  });

  it("ticking a bill moves nothing, and the bar fades and rises in", async () => {
    await show(listPage(true), 1440);
    const before = await browser.evaluate<string>(`JSON.stringify([...["table", "#after"].map((s) => { const r = document.querySelector(s).getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; }), (() => { const b = document.querySelector(".bulk-bar"); return [b.offsetLeft, b.offsetTop, b.offsetWidth, b.offsetHeight]; })()])`);
    const motion = await browser.evaluate<{ prop: string; dur: string; op: string; tr: string }>(`(() => { const cs = getComputedStyle(document.querySelector(".bulk-bar")); return { prop: cs.transitionProperty, dur: cs.transitionDuration, op: cs.opacity, tr: cs.translate }; })()`);
    expect(motion.op).toBe("0");
    expect(motion.tr).not.toBe("none");
    expect(motion.prop).toMatch(/opacity/);
    expect(motion.prop).toMatch(/translate/);
    expect(motion.prop).toMatch(/visibility/);
    await browser.evaluate(`document.querySelector(".bulk-bar").removeAttribute("data-empty")`);
    await wait(400);
    const after = await browser.evaluate<string>(`JSON.stringify([...["table", "#after"].map((s) => { const r = document.querySelector(s).getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; }), (() => { const b = document.querySelector(".bulk-bar"); return [b.offsetLeft, b.offsetTop, b.offsetWidth, b.offsetHeight]; })()])`);
    expect(after).toBe(before);
    const shown = await browser.evaluate<{ op: string; vis: string; tr: string }>(`(() => { const cs = getComputedStyle(document.querySelector(".bulk-bar")); return { op: cs.opacity, vis: cs.visibility, tr: cs.translate }; })()`);
    expect(shown).toEqual({ op: "1", vis: "visible", tr: "none" });
  });

  it("does not fade on the page's first paint, before BulkBar marks it ready", async () => {
    await show(listPage(true).replace(' data-motion=""', ""), 1440);
    const dur = await browser.evaluate<string>(`getComputedStyle(document.querySelector(".bulk-bar")).transitionDuration`);
    expect(dur.split(",").every((d) => parseFloat(d) === 0)).toBe(true);
  });

  it("does not move under reduced motion", async () => {
    await show(listPage(true), 1440, { reduceMotion: true });
    const m = await browser.evaluate<{ dur: string }>(`(() => ({ dur: getComputedStyle(document.querySelector(".bulk-bar")).transitionDuration }))()`);
    expect(m.dur.split(",").every((d) => parseFloat(d) === 0)).toBe(true);
  });

  it("a MenuSelect in any hidden container stays hidden (the Gantt tools before they are ready)", async () => {
    await show(`<main class="page"><div class="ws-area"><div class="gantt-tools"><span class="sel"><button type="button"><span class="sel-sizer"><span>Quarter</span><span class="sel-current">Month</span></span></button></span><label class="kbox"><input type="checkbox" checked><svg viewBox="0 0 12 12"><path d="M2 6l3 3 5-6"/></svg></label></div></div></main>`, 1440);
    const vis = await browser.evaluate<string[]>(`[...document.querySelectorAll(".gantt-tools *")].filter((e) => getComputedStyle(e).visibility === "visible").map((e) => e.tagName)`);
    expect(vis).toEqual([]);
  });
});

// The three tables with row boxes, as their components draw them: the workspace bill table's pick
// column (BillTable), the topic comparison's bills (TopicPageView), and Start by topic's suggestions.
const LONG_MI = 'A bill to amend 1939 PA 3, entitled "An act to provide for the regulation and control of public and certain private utilities and other services affected with a public interest within this state; to provide for alternative energy suppliers," by amending sections 6a and 10a (MCL 460.6a and 460.10a), as amended by 2016 PA 341.';
const pickTables: Record<string, string> = {
  bill: `<div class="box scroll-x"><table class="t bill-table"><thead><tr><th class="col-pick"></th><th class="col-bill">Bill</th><th class="col-title">Title</th></tr></thead><tbody>
    <tr><td class="col-pick"><label class="bulk-pick"><input type="checkbox" aria-label="Select HB 1000"></label></td><td class="col-bill">HB 1000</td><td class="col-title">${LONG_MI}</td></tr></tbody></table></div>`,
  topic: `<div class="box scroll-x topic-table-wrap"><table class="t k-tbl stack" data-topic-bills=""><thead><tr><th scope="col" class="col-pick"><span class="sr-only">Select</span></th><th scope="col">Bill</th><th scope="col">Title</th><th scope="col">Stage</th><th scope="col">Session</th><th scope="col">Last action</th></tr></thead><tbody>
    <tr><td data-label="Select" class="col-pick"><label class="bulk-pick"><input type="checkbox" aria-label="HB 1000, 2025-2026"></label></td><td data-label="Bill"><a class="bill-no" href="#">HB 1000</a></td><td data-label="Title"><span class="clamp-3">${LONG_MI}</span></td><td data-label="Stage">Passed committee</td><td data-label="Session">2025-2026</td><td data-label="Last action"><span class="clamp-3">Read a third time and passed.</span><span class="when">Oct 15, 2026</span></td></tr></tbody></table></div>`,
  start: `<div class="start-topic-choice"><div class="box scroll-x"><table class="t stack"><thead><tr><th scope="col">Bill</th><th scope="col">Stage</th></tr></thead><tbody>
    <tr><td data-label="Bill" class="start-bill-td"><div class="start-bill-cell"><input type="checkbox" aria-label="Choose HB 1000"><div class="start-bill-main"><a class="bill-no" href="#">HB 1000</a><span>${LONG_MI}</span></div></div></td><td data-label="Stage">Passed committee</td></tr></tbody></table></div></div>`,
};

describe("item 2: row boxes in tables", () => {
  it("the topic table uses the shared pick column, not its own drawing", () => {
    const src = readFileSync(join(APP, "components/topics/TopicPageView.tsx"), "utf8");
    expect(src).not.toContain("topic-tick");
    expect(src).toMatch(/className="col-pick"[\s\S]{0,200}className="bulk-pick"/);
    expect(css).not.toMatch(/\.topic-tick/);
  });

  for (const theme of ["light", "dark"] as const)
    it.each(Object.keys(pickTables).flatMap((k) => [375, 1440].map((w) => [k, w] as const)))(`%s table at %i px (${theme}): one place and size, ticked, focused, hovered; ring inside`, async (name, width) => {
      await show(`<main class="page"><div class="ws-area">${pickTables[name]}</div></main>`, width, { theme });
      const read = `(() => { const i = document.querySelector("tbody input[type=checkbox]"); const r = i.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map((v) => Math.round(v * 10) / 10).join(","); })()`;
      const at: Record<string, string> = {};
      at.unticked = await browser.evaluate<string>(read);
      await browser.evaluate(`document.querySelector("tbody input[type=checkbox]").click()`);
      await wait(200);
      at.ticked = await browser.evaluate<string>(read);
      const c = await browser.evaluate<{ x: number; y: number }>(`(() => { const r = document.querySelector("tbody input[type=checkbox]").getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
      await browser.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: c.x, y: c.y, pointerType: "mouse" });
      await wait(200);
      at.hovered = await browser.evaluate<string>(read);
      await browser.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 1, y: 1, pointerType: "mouse" });
      await browser.evaluate(`document.querySelector("tbody input[type=checkbox]").blur()`);
      await browser.key("Tab");
      at.focused = await browser.evaluate<string>(read);
      const ring = await browser.evaluate<{ focus: boolean; outline: string; inside: boolean; box: number }>(`(() => {
        const i = document.querySelector("tbody input[type=checkbox]"), cs = getComputedStyle(i), r = i.getBoundingClientRect();
        const pad = parseFloat(cs.outlineWidth) + parseFloat(cs.outlineOffset);
        let clip = document.documentElement.getBoundingClientRect();
        for (let e = i.parentElement; e; e = e.parentElement) { const s = getComputedStyle(e); if (s.overflowX !== "visible" || s.overflowY !== "visible") { clip = e.getBoundingClientRect(); break; } }
        return { focus: document.activeElement === i && i.matches(":focus-visible"), outline: cs.outlineStyle + " " + cs.outlineWidth,
          inside: r.left - pad >= clip.left - 0.5 && r.right + pad <= clip.right + 0.5 && r.top - pad >= clip.top - 0.5 && r.bottom + pad <= clip.bottom + 0.5, box: r.width };
      })()`);
      expect(new Set(Object.values(at)).size, JSON.stringify(at)).toBe(1);
      expect(ring.focus).toBe(true);
      expect(ring.outline).toBe("solid 2px");
      expect(ring.inside).toBe(true);
      expect(ring.box).toBe(16);
    });

  it("the topic table's box sits where the workspace bill table's does, at 1440 px", async () => {
    const inset = async (name: string) => {
      await show(`<main class="page"><div class="ws-area">${pickTables[name]}</div></main>`, 1440);
      return browser.evaluate<number[]>(`(() => { const t = document.querySelector("table").getBoundingClientRect(), i = document.querySelector("tbody input").getBoundingClientRect(), td = document.querySelector("tbody td").getBoundingClientRect(); return [i.left - t.left, td.width]; })()`);
    };
    const bill = await inset("bill");
    // 4 px of padding, then the 16 px box centred in its 36 px label: 14 px in, in a 48 px column (K-1067).
    expect(bill).toEqual([14, 48]);
    expect(await inset("topic")).toEqual(bill);
  });
});

// Item 5, the owner's decision: the workspace frame as the layout draws it (AccountBar in
// WorkspaceFrame), with a tree of long real names and counts, and the page frame in the view.
function tree(): string {
  const item = (label: string, n: number) => `<a class="item" href="#"><span>${label}</span><span class="count">${n.toLocaleString("en-US")}</span></a>`;
  return `<details class="menu"><summary><div class="ws-name">Great Lakes Energy and Environmental Policy Partners</div><div class="ws-role">Owner, Firm plan</div></summary></details>
    <div class="mt-3">${item("Ask Kestrel", 0).replace(/<span class="count">0<\/span>/, "")}${item("All tracked bills", 12480)}${item("Recently viewed", 1204)}</div>
    <div class="group">Clients</div>${item("Great Lakes Utility Coalition of Michigan and Ohio", 1032)}${item("Cascade Growers Association", 88)}
    <div class="group">Lists</div>${item("Energy priorities", 22)}${item("Storage siting and interconnection, 2025-2026", 9999)}
    <details class="new-list"><summary class="btn">New list</summary></details>
    <div class="group">Legislators</div>${item("Followed legislators", 140)}`;
}
function frame(): string {
  return renderToStaticMarkup(
    <WorkspaceFrame
      bar={
        <AccountBar user="u1" profile={{ name: "Olive Kestrel" }} workspaceName="Olive Energy Partners">
          <FoldersButton label="Workspace" />
          <a href="#home" className="ws-bar-brand"><BrandMark />Kestrel</a>
        </AccountBar>
      }
      tree={<div dangerouslySetInnerHTML={{ __html: tree() }} style={{ display: "contents" }} />}
    >
      <div className="view">
        <main className="page"><div className="head"><div><h1>Energy priorities</h1></div></div><p id="content">Bills</p></main>
        <footer className="site-foot"><div className="page site-foot-in"><p>Kestrel shows only data published by legislatures.</p></div></footer>
      </div>
    </WorkspaceFrame>,
  );
}
const MEASURE = `(() => {
  const brand = document.querySelector(".ws-bar-brand").getBoundingClientRect();
  const tree = document.querySelector(".ws > .tree"), tr = tree.getBoundingClientRect(), tcs = getComputedStyle(tree);
  const bar = document.querySelector(".ws-bar"), bcs = getComputedStyle(bar), br = bar.getBoundingClientRect();
  const inner = (e) => { const r = e.getBoundingClientRect(), cs = getComputedStyle(e); return [r.left + parseFloat(cs.paddingLeft), r.right - parseFloat(cs.paddingRight)]; };
  const cut = [...tree.querySelectorAll(".item span, .ws-name, .ws-role, .group, summary")].filter((e) => e.scrollWidth > e.clientWidth + 1 || e.getBoundingClientRect().left < -0.5 || e.getBoundingClientRect().right > tr.right + 0.5).map((e) => e.textContent);
  return { brand: brand.left, links: document.querySelector(".ws-bar-links").getBoundingClientRect().left, line: tr.right - parseFloat(tcs.borderRightWidth) / 2, border: tcs.borderRightWidth, treeW: tr.width, treeL: tr.left,
    content: inner(document.querySelector(".view > .page")), foot: inner(document.querySelector(".site-foot-in")), barRight: br.right - parseFloat(bcs.paddingRight),
    scroll: document.documentElement.scrollWidth > document.documentElement.clientWidth, cut };
})()`;
type Frame = { brand: number; links: number; line: number; border: string; treeW: number; treeL: number; content: number[]; foot: number[]; barRight: number; scroll: boolean; cut: string[] };

// K-1083 (decision 0941): the wordmark never moves, so where the sidebar reaches past it the content
// starts under the bar's first link instead.
describe("item 5: the content starts on the bar's left edge, and the sidebar's line one gutter left of it (K-1067, K-1083)", () => {
  for (const theme of ["light", "dark"] as const)
    it.each([1024, 1280, 1440, 1600, 1728, 2000, 2560])(`lines up at %i px (${theme})`, async (width) => {
      await show(frame(), width, { theme });
      const m = await browser.evaluate<Frame>(MEASURE);
      const edge = m.brand < 256 ? m.links : m.brand;
      expect(Math.abs(m.content[0]! - edge), JSON.stringify(m)).toBeLessThanOrEqual(1);
      expect(Math.abs(edge - 28 - m.line), JSON.stringify(m)).toBeLessThanOrEqual(1);
      expect(m.border).toBe("1px");
      expect(m.treeW).toBe(228);
      expect(m.treeL).toBeGreaterThanOrEqual(0);
      expect(m.scroll).toBe(false);
      expect(m.cut).toEqual([]);
      // The view ends on the bar's right edge, and the footer keeps the view's edges.
      expect(Math.abs(m.content[1]! - m.barRight)).toBeLessThanOrEqual(1);
      expect(m.foot).toEqual(m.content);
      // The bar's right edge is the public header's: the 1,240 px frame's, or the gutter's.
      const vw = await browser.evaluate<number>("document.body.getBoundingClientRect().width");
      expect(Math.abs(m.barRight - (vw - Math.max(28, (vw - 1240) / 2 + 28)))).toBeLessThanOrEqual(1);
      // The wordmark stands on the public header's side margin at every width.
      expect(Math.abs(m.brand - Math.max(28, (vw - 1240) / 2 + 28))).toBeLessThanOrEqual(1);
      expect(edge).toBeGreaterThanOrEqual(255.5);
    });

  it.each([1024, 1440, 2000])("a signed-in page without the sidebar starts on the same line at %i px", async (width) => {
    const html = renderToStaticMarkup(
      <>
        <AccountBar user="u1" profile={{ name: "Olive Kestrel" }}>
          <a href="#home" className="ws-bar-brand"><BrandMark />Kestrel</a>
        </AccountBar>
        <main className="page"><h1>Your workspaces</h1></main>
        <footer className="site-foot"><div className="page site-foot-in"><p>Footer</p></div></footer>
      </>,
    );
    await show(html, width);
    const m = await browser.evaluate<{ brand: number; main: number[]; foot: number[]; barRight: number; scroll: boolean }>(`(() => {
      const inner = (e) => { const r = e.getBoundingClientRect(), cs = getComputedStyle(e); return [r.left + parseFloat(cs.paddingLeft), r.right - parseFloat(cs.paddingRight)]; };
      const bar = document.querySelector(".ws-bar");
      return { brand: document.querySelector(".ws-bar-brand").getBoundingClientRect().left, main: inner(document.querySelector("main")), foot: inner(document.querySelector(".site-foot-in")),
        barRight: bar.getBoundingClientRect().right - parseFloat(getComputedStyle(bar).paddingRight), scroll: document.documentElement.scrollWidth > document.documentElement.clientWidth };
    })()`);
    expect(Math.abs(m.main[0]! - m.brand)).toBeLessThanOrEqual(1);
    expect(Math.abs(m.main[1]! - m.barRight)).toBeLessThanOrEqual(1);
    expect(m.foot).toEqual(m.main);
    expect(m.scroll).toBe(false);
  });

  it.each([1440, 2000])("public pages keep the 1,240 px frame at %i px", async (width) => {
    await show(`<header class="pub-header"><a class="brand" href="/">Kestrel</a></header><main class="page"><h1>Bills</h1></main>`, width);
    const r = await browser.evaluate<number[]>(`(() => { const m = document.querySelector("main"), r = m.getBoundingClientRect(), cs = getComputedStyle(m); return [r.width, r.left + parseFloat(cs.paddingLeft)]; })()`);
    const vw = await browser.evaluate<number>("document.body.getBoundingClientRect().width");
    expect(r).toEqual([1240, (vw - 1240) / 2 + 28]);
  });

  it.each([375, 768])("the phone and tablet layout keeps the sheet at %i px", async (width) => {
    await show(frame(), width);
    const m = await browser.evaluate<{ cols: number; pad: string; scroll: boolean }>(`({ cols: getComputedStyle(document.querySelector(".ws")).gridTemplateColumns.split(" ").length, pad: getComputedStyle(document.querySelector(".ws-bar")).paddingLeft, scroll: document.documentElement.scrollWidth > document.documentElement.clientWidth })`);
    expect(m.cols).toBe(1);
    expect(m.scroll).toBe(false);
    // The bar keeps the gutter (16 px at 900 px and below); nothing moves to the sidebar's line.
    expect(m.pad).toBe("16px");
  });
});

// Item 4: a word never breaks inside itself, and nothing is wider than its cell. BREAKS walks every
// visible text node in the tables, menus, buttons, and chips and reports a word drawn on two lines:
// words end at spaces and after a hyphen ("Ortiz-" then "Self"), but a number range such as
// "2025-2026" is one word, and a cell's child past its edges
// (a box that scrolls sideways on purpose, the phone's bulk bar, may hold more than it shows).
const BREAKS = `(() => {
  const out = { broken: [], wide: [] };
  const hidden = (e) => { for (let a = e; a; a = a.parentElement) { const r = a.getBoundingClientRect(); if (r.width <= 1 || r.height <= 1) return true; } return false; };
  for (const el of document.querySelectorAll("table td, table th, .sel > button, .btn, .chip, .seg a, .pos-mark, .tree .item, .bulk-bar")) {
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT); let n;
    while ((n = w.nextNode())) {
      const p = n.parentElement;
      if (!p || p.closest(".sr-only, [aria-hidden='true'], .sel-sizer > span:not(.sel-current)") || hidden(p) || getComputedStyle(p).visibility === "hidden") continue;
      const re = /\\d+(?:[-\\u2013]\\d+)+|[^\\s-]+-?/g; let m;
      while ((m = re.exec(n.data))) {
        const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
        if (new Set([...r.getClientRects()].filter((x) => x.width > 0).map((x) => Math.round(x.top))).size > 1) out.broken.push(m[0]);
      }
    }
    if (el.matches("td, th")) {
      const r = el.getBoundingClientRect();
      for (const k of el.querySelectorAll("*")) { const kr = k.getBoundingClientRect(); if (!kr.width || hidden(k) || k.closest(".sr-only")) continue; if (kr.right > r.right + 1 || kr.left < r.left - 1) out.wide.push(k.textContent.slice(0, 30)); }
    } else if (el.scrollWidth > el.clientWidth + 1 && !["auto", "scroll"].includes(getComputedStyle(el).overflowX)) out.wide.push(el.textContent.slice(0, 30));
  }
  return { broken: [...new Set(out.broken)], wide: [...new Set(out.wide)] };
})()`;

const MI = [
  'A bill to amend 1939 PA 3, entitled "An act to provide for the regulation and control of public and certain private utilities and other services affected with a public interest within this state; to provide for alternative energy suppliers; to provide for licensing; to include municipally owned utilities and other providers of energy under certain provisions of this act; to create a public service commission and to prescribe and define its powers and duties," by amending sections 6a and 10a (MCL 460.6a and 460.10a), as amended by 2016 PA 341.',
  'A bill to amend 1994 PA 451, entitled "Natural resources and environmental protection act," by amending sections 32701, 32702, 32703, 32705, 32706, 32706a, 32707, and 32708 (MCL 324.32701, 324.32702, 324.32703, 324.32705, 324.32706, 324.32706a, 324.32707, and 324.32708).',
];
const UUID = "3f0c1a52-7d4e-4b8a-9a51-2f1c6e0b9d11";
const billRow = (n: number): BillRow => ({
  itemId: `i${n}`, watchlistId: "l1", billId: `b${n}`, identifier: `HB ${4000 + n}`, title: MI[n % 2]!, jurisdictionId: "mi", abbr: "mi",
  chamberKind: "lower", chamberName: "House of Representatives", timeZone: "America/Detroit", stage: "in_second_chamber", lastLive: null,
  lastActionOn: "2026-10-15", lastAction: "Referred to Committee on Energy, Communications, and Technology", sponsor: "Alexandria Papadopoulos",
  sponsorId: UUID, sponsorParty: "Democratic", sponsorDistrict: "102", position: "oppose_unless_amended", reviewDue: true, positionSetAt: null,
  removalPositions: 0, priority: 2, clientName: "Great Lakes Utility Coalition of Michigan, Ohio and Indiana", assigneeId: UUID,
  assigneeName: "Marcus Bartholomew-Okonkwo", addedAt: new Date("2026-01-12T12:00:00Z"),
});

describe("item 4: no word breaks inside itself, nothing passes its cell", () => {
  const floor = (chambers: string[]) => {
    const ch = Math.max(6, ...chambers.map((c) => c.length));
    const rows = chambers.map((c, i) => `<tr role="row"><td class="col-date">May 14, 2026</td><td class="col-chamber">${c}</td><td class="col-bill"><a class="bill-no" href="#">H.Con.Res. 126</a></td><td class="log-main"><a href="#">Third reading, final passage</a></td><td class="col-result"><span>${i % 2 ? "Not adopted" : "Passed"}</span></td><td class="col-bar">57 to 40</td></tr>`).join("");
    return `<main class="page floor-votes-page"><div class="vote-browse"><aside class="list-filters"></aside><div class="list-panel"><table role="table" class="t floor-votes" style="--chamber-ch: ${ch}"><thead><tr><th class="col-date">Date</th><th class="col-chamber">Chamber</th><th class="col-bill">Bill</th><th>Motion</th><th class="col-result">Result</th><th class="col-bar">Aye and Nay</th></tr></thead><tbody>${rows}</tbody></table></div></div></main>`;
  };

  it("the floor votes page sizes its Chamber column from the legislature's chamber names", () => {
    const src = readFileSync(join(APP, "app/(public)/votes/page.tsx"), "utf8");
    expect(src).toMatch(/"--chamber-ch": chamberCh/);
    expect(src).toMatch(/chamberShortName\(c\.name\)\.length/);
  });

  for (const set of [["Assembly", "Senate"], ["House of Delegates", "Senate"], ["House", "Senate"], ["Legislature"]])
    it.each([375, 768, 1024, 1440, 2000])(`floor votes with ${set.join(" and ")} at %i px`, async (width) => {
      await show(floor(set), width);
      expect(await browser.evaluate(BREAKS)).toEqual({ broken: [], wide: [] });
    });

  it.each([1024, 1440, 2000])("the workspace list's Title takes the spare width and three lines at most, at %i px", async (width) => {
    const ws = { slug: "olive-energy", canEdit: true, canManage: true, role: "owner", plan: "firm" } as never;
    const table = renderToStaticMarkup(<BillTable ws={ws} rows={[billRow(1), billRow(2)]} select="bulk-l1" removeAction={async () => undefined} />);
    await show(`<main class="page"><div class="ws-area"><div class="box scroll-x">${table}</div></div></main>`, width);
    const m = await browser.evaluate<{ lines: number[]; titleW: number; tip: (string | null)[]; full: boolean; bills: (string | null)[]; clamp: string }>(`(() => {
      const spans = [...document.querySelectorAll("td.col-title > .clamp-3")];
      return { lines: spans.map((s) => Math.round(s.getBoundingClientRect().height / parseFloat(getComputedStyle(s).lineHeight))),
        titleW: document.querySelector("td.col-title").getBoundingClientRect().width, tip: spans.map((s) => s.getAttribute("title")),
        full: spans.every((s, i) => s.textContent.length >= 200 && s.scrollHeight > s.clientHeight + 1), bills: [...document.querySelectorAll("td.col-bill a.bill-no")].map((a) => a.getAttribute("title")),
        clamp: getComputedStyle(spans[0]).webkitLineClamp };
    })()`);
    expect(m.clamp).toBe("3");
    for (const l of m.lines) expect(l).toBeLessThanOrEqual(3);
    expect(m.titleW).toBeGreaterThanOrEqual(180);
    // The whole title: in the page for screen readers, and in the tooltip for the pointer and the keyboard.
    expect(m.full).toBe(true);
    expect(m.tip).toEqual([MI[1], MI[0]]);
    expect(m.bills).toEqual([MI[1], MI[0]]);
    expect(await browser.evaluate(BREAKS)).toEqual({ broken: [], wide: [] });
  });

  it.each([375, 768, 1440])("the topic table keeps 2025-2026 on one line at %i px", async (width) => {
    await show(`<main class="page"><div class="ws-area">${pickTables.topic!.replace('data-label="Session"', 'data-label="Session" class="col-session"')}</div></main>`, width);
    const src = readFileSync(join(APP, "components/topics/TopicPageView.tsx"), "utf8");
    expect(src).toContain('<td data-label="Session" className="col-session">');
    expect(await browser.evaluate(BREAKS)).toEqual({ broken: [], wide: [] });
  });

  it.each([375, 1440])("menus and the bulk bar with long real names at %i px", async (width) => {
    const long = ["Storage siting and interconnection rules, 2025-2026, for Great Lakes Utility Coalition of Michigan, Ohio and Indiana", "Energy priorities"];
    const menu = renderToStaticMarkup(<div className="field"><label>List</label><MenuSelect name="toList" label="List" options={opts(long)} defaultValue="0" /></div>);
    await show(`<main class="page"><div class="ws-area">${menu}${bulkBar()}</div></main>`, width);
    expect(await browser.evaluate(BREAKS)).toEqual({ broken: [], wide: [] });
  });
});

// Item 6: the topic alert editor, its preview's answer, and the sentence box open in place on the
// reveal's motion (components/Unfold.tsx, styles/reveal.css), and Save and Cancel fold it away.
describe("item 6: forms that open in place", () => {
  const unfold = (attrs = "", inner = '<form class="topic-editor"><div class="field"><label for="q">Keywords</label><input id="q" type="text"></div></form>') =>
    `<main class="page"><div class="ws-area"><p id="above">Topic alerts</p><div class="k-unfold${attrs}"><div class="k-unfold-in">${inner}</div></div><p id="below">Lists</p></div></main>`;

  it("unfolds: the row grows from nothing as it fades and rises, on the reveal's time and curve", async () => {
    await show(unfold('" data-moving="'), 1440);
    const m = await browser.evaluate<{ name: string; dur: string; ease: string; clip: string }>(`(() => { const e = document.querySelector(".k-unfold"), cs = getComputedStyle(e);
      return { name: cs.animationName, dur: cs.animationDuration, ease: cs.animationTimingFunction, clip: getComputedStyle(e.firstElementChild).overflow }; })()`);
    expect(m).toEqual({ name: "k-unfold", dur: "0.22s", ease: "cubic-bezier(0.32, 0.72, 0, 1)", clip: "hidden" });
    // Part way, the content under it has moved only part of the way: it slides, never jumps.
    const below = await browser.evaluate<number[]>(`new Promise((r) => { const e = document.querySelector(".k-unfold"); e.style.animation = "none"; e.offsetHeight; e.style.animation = ""; const y = [];
      const t0 = performance.now(); const tick = () => { y.push(Math.round(document.querySelector("#below").getBoundingClientRect().top)); if (performance.now() - t0 < 320) requestAnimationFrame(tick); else r(y); }; tick(); })`);
    expect(new Set(below).size).toBeGreaterThan(3);
    expect(below.at(-1)).toBeGreaterThan(below[0]!);
  });

  it("clips nothing once settled, so a focus ring or a menu inside shows whole", async () => {
    await show(unfold(), 1440);
    await wait(300);
    const m = await browser.evaluate<{ clip: string; rows: string }>(`(() => { const e = document.querySelector(".k-unfold"); return { clip: getComputedStyle(e.firstElementChild).overflow, rows: getComputedStyle(e).gridTemplateRows }; })()`);
    expect(m.clip).toBe("visible");
    expect(m.rows).not.toBe("0px");
  });

  it("folds away backward on Save or Cancel", async () => {
    await show(unfold(' k-folding" data-moving="'), 1440);
    const m = await browser.evaluate<{ name: string; fill: string; pe: string }>(`(() => { const cs = getComputedStyle(document.querySelector(".k-unfold")); return { name: cs.animationName, fill: cs.animationFillMode, pe: cs.pointerEvents }; })()`);
    expect(m).toEqual({ name: "k-fold", fill: "forwards", pe: "none" });
  });

  it("does not move on page load (a draft the page opened with), nor under reduced motion", async () => {
    await show(unfold(" k-unfold-still"), 1440);
    expect(await browser.evaluate<string>(`getComputedStyle(document.querySelector(".k-unfold")).animationName`)).toBe("none");
    for (const cls of ["", " k-folding"]) {
      await show(unfold(cls), 1440, { reduceMotion: true });
      expect(await browser.evaluate<string>(`getComputedStyle(document.querySelector(".k-unfold")).animationName`)).toBe("none");
    }
  });

  it("the topic alerts wire it up: open, preview, save, cancel, focus, and a smooth page", () => {
    const src = readFileSync(join(APP, "app/w/[ws]/settings/alerts/TopicAlerts.tsx"), "utf8");
    // The editor unfolds, and Save and Cancel fold it before it is removed and focus settles.
    expect(src).toMatch(/<Unfold\s+key=\{draft\.id\}[\s\S]{0,200}closing=\{closesDraft\(closing, draft\)\}[\s\S]{0,120}onClosed=\{\(\) => closing && closesDraft\(closing, draft\) && finish\(closing\)\}/);
    expect(src).toContain("onDone={(result) => done(draft, result)}");
    // The preview's examples unfold as they arrive; the sentence box grows back while the editor
    // folds, in the same move (K-1048, decision 0915, replacing the second unfold after the fold).
    expect(src).toMatch(/<Unfold key=\{state\.preview\.examples/);
    expect(src).toMatch(/<Grow show=\{!editing && !full\} appear=\{ready\}>\s+<form className="topic-say"/);
    // Focus: the first field on open, the saved row or the sentence box on close, with a smooth
    // scroll that is instant under reduced motion.
    expect(src).toMatch(/getElementById\(`\$\{uid\}-q`\)\?\.focus\(\{ preventScroll: true \}\)/);
    expect(src).toMatch(/behavior: reducedMotion\(\) \? "auto" : "smooth"/);
    expect(src).toMatch(/if \(reducedMotion\(\)\) target\.scrollIntoView\(\{ block: "nearest" \}\);\s+else target\.scrollIntoView\(\{ block: "nearest", behavior: "smooth" \}\);/);
    // A saved or returning row grows in as it fades, on the reveal's time and curve (K-1048: at the
    // same time as the editor folds, where it used to fade in after).
    expect(src).toMatch(/<Grow as="li" show=\{show\} appear=\{appear\}/);
    expect(css).toMatch(/\.k-grow \{ overflow: hidden; animation: k-grow 220ms cubic-bezier\(0\.32, 0\.72, 0, 1\) backwards; \}/);
    expect(css).toMatch(/@keyframes k-grow \{\s+from \{[^}]*opacity: 0;/);
    const unfoldSrc = readFileSync(join(APP, "components/Unfold.tsx"), "utf8");
    expect(unfoldSrc).toContain("REVEAL_MS");
    expect(unfoldSrc).toMatch(/if \(reducedMotion\(\)\) \{\s+closed\.current\?\.\(\);/);
  });
});

// Codex findings 2, 3 and 7: the topic alert editor while it folds away.
describe("review B: the topic alert editor as it closes", () => {
  const src = () => readFileSync(join(APP, "app/w/[ws]/settings/alerts/TopicAlerts.tsx"), "utf8");

  it("folding away, the editor takes no keys, clicks, or focus (finding 2)", () => {
    const open = renderToStaticMarkup(<Unfold><form><input /></form></Unfold>);
    const closing = renderToStaticMarkup(<Unfold closing><form><input /></form></Unfold>);
    expect(open).not.toContain("inert");
    expect(closing).toMatch(/<div class="k-unfold k-folding"[^>]* inert=""/);
  });

  it("a save that worked keeps the form busy, and a second submit is ignored (finding 2)", () => {
    const s = src();
    expect(s).toMatch(/if \(sending\.current\) return;\s+sending\.current = true;/);
    // Only a refusal makes the form ready again; success leaves `pending` set until it has gone.
    expect(s).toMatch(/if \(!result\.ok\) \{\s+sending\.current = false;\s+setPending\(false\);\s+setError\(result\.message\);\s+\} else onDone\(result\);/);
  });

  it("a close never folds an editor opened after it (finding 3)", () => {
    expect(closesDraft({ id: 2, key: null }, { id: 2 })).toBe(true);
    expect(closesDraft({ id: 2, key: null }, { id: 3 })).toBe(false);
    expect(closesDraft(null, { id: 3 })).toBe(false);
    expect(closesDraft({ id: 2, key: null }, null)).toBe(false);
    // While one folds away, Edit on another row waits; a save's effects do not wait for the fold.
    expect(src()).toMatch(/disabled=\{busy \|\| locked\} onClick=\{onEdit\}/);
    expect(src()).toMatch(/locked=\{closing !== null\}/);
    expect(src()).toMatch(/function done\(d: Draft, result: TopicResult \| null\) \{\s+if \(result\) \{\s+setSaid\(""\);\s+changed\(result\);/);
  });

  it("only the page's own draft stays still and leaves focus alone (finding 7)", () => {
    const s = src();
    // Read and Edit open through one helper that is never the page's draft.
    expect(s).toContain("const open = (key: string | null, d: TopicDraft) => setDraft({ id: ++ids.current, key, d, fromPage: false });");
    expect(s).toMatch(/initialDraft \? \{ id: 1, key: null, d: initialDraft, fromPage: true \} : null/);
    expect(s).toContain('className={draft.fromPage ? "k-unfold-still" : undefined}');
    expect(s).toContain("focusOnOpen={!draft.fromPage}");
    expect(s).not.toMatch(/draft\.n === 1/);
    const none = async () => ({ ok: false as const, message: "" });
    const actions = { preview: none, save: none, setOn: none, remove: none } as never;
    const fromLink = renderToStaticMarkup(<TopicAlerts alerts={[]} freePlan={false} actions={actions} initialDraft={{ said: "", q: "energy storage", text: false, places: ["mi"], types: ["bill.introduced"], channels: ["in_app"] } as never} />);
    expect(fromLink).toContain("k-unfold k-unfold-still");
  });
});

// Review A: the owner's list with every optional column (pick, Position, Owner, Remove) fits the
// workspace view from 1280 px with the 256 px sidebar: no sideways scroll, no cell's content cut, and
// a long owner name whole or ending in an ellipsis with the full name in its tooltip.
const LONG_OWNER = "Marcus Bartholomew-Okonkwo Featherstonehaugh";
function listFrame(): string {
  const ws = { slug: "olive-energy", canEdit: true, canManage: true, role: "owner", plan: "firm" } as never;
  const rows = [1, 2, 3, 4].map((n) => ({
    ...billRow(n),
    clientName: null,
    assigneeName: n === 2 ? LONG_OWNER : n === 3 ? null : "Marcus k1044",
    assigneeId: n === 3 ? null : UUID,
    position: n === 1 ? "support_if_amended" : "oppose_unless_amended",
  }));
  const table = renderToStaticMarkup(<BillTable ws={ws} rows={rows as never} select="bulk-l1" removeAction={async () => undefined} />);
  const bar = bulkBar()
    .replace('class="bulk-dock"', 'class="bulk-dock" data-floating=""')
    .replace('class="bulk-bar"', 'class="bulk-bar" data-floating="" data-motion="" data-empty=""');
  return frame().replace(
    '<p id="content">Bills</p>',
    // As the list page draws it: main.page > .ws-area > .bulk-zone (app/w/[ws]/lists/[id]/page.tsx).
    `<div class="ws-area"><div class="bulk-zone" style="--bulk-head: 40px; --bulk-room: 142px">${table}${bar}</div><p class="source" id="after-table">Source: Michigan Legislature.</p></div>`,
  );
}

describe("review A: the full list fits from 1280 px", () => {
  for (const theme of ["light", "dark"] as const)
    it.each([1280, 1440, 2000])(`no sideways scroll and nothing cut at %i px (${theme})`, async (width) => {
      await show(listFrame(), width, { theme });
      const m = await browser.evaluate<{ box: number[]; cut: string[]; owner: { text: string; full: boolean; ellipsis: boolean; title: string | null }[]; titleW: number }>(`(() => {
        const t = document.querySelector("table.bill-table"), box = t.closest(".scroll-x");
        const cut = [];
        for (const td of t.querySelectorAll("td, th")) {
          const r = td.getBoundingClientRect();
          for (const k of td.querySelectorAll("*")) { const kr = k.getBoundingClientRect(); if (!kr.width || k.closest(".sr-only")) continue;
            if (kr.right > r.right + 1 || kr.left < r.left - 1) cut.push(td.className + ": " + k.textContent.slice(0, 30)); }
        }
        const owner = [...t.querySelectorAll("td.col-owner")].map((td) => { const s = td.querySelector(".owner-name") || td; const cs = getComputedStyle(s);
          return { text: td.textContent, full: s.scrollWidth <= s.clientWidth + 1, ellipsis: cs.textOverflow === "ellipsis" && cs.overflowX === "hidden" && cs.whiteSpace === "nowrap", title: s.getAttribute("title") }; });
        return { box: [box.scrollWidth, box.clientWidth], cut, owner, titleW: t.querySelector("th.col-title").getBoundingClientRect().width };
      })()`);
      expect(m.box[0], JSON.stringify(m.box)).toBeLessThanOrEqual(m.box[1]! + 1);
      expect(m.cut).toEqual([]);
      expect(m.titleW).toBeGreaterThanOrEqual(180);
      for (const o of m.owner.filter((x) => x.text)) {
        expect(o.full || o.ellipsis, JSON.stringify(o)).toBe(true);
        if (!o.full) expect(o.title).toBe(o.text);
      }
      // The long name does not fit, so it ends in an ellipsis with the whole name in its tooltip.
      expect(m.owner[1]).toMatchObject({ text: LONG_OWNER, full: false, ellipsis: true, title: LONG_OWNER });
      expect(await browser.evaluate(BREAKS)).toEqual({ broken: [], wide: [] });
    });

  it("shows the sponsor under the title instead of in its own column", async () => {
    await show(listFrame(), 1280);
    const m = await browser.evaluate<{ sponsor: string; header: string[] }>(`({ sponsor: document.querySelector("td.col-title .bill-sponsor")?.textContent ?? "", header: [...document.querySelectorAll("table.bill-table thead th")].map((th) => th.className) })`);
    expect(m.sponsor).toContain("Alexandria Papadopoulos");
    expect(m.header).not.toContain("col-sponsor");
  });

  it("prints every title and owner whole (Codex finding 6)", async () => {
    await show(listFrame(), 1280);
    await browser.send("Emulation.setEmulatedMedia", { media: "print", features: [{ name: "prefers-color-scheme", value: "light" }] });
    const m = await browser.evaluate<{ clamp: string; overflow: string; whole: boolean; owner: boolean }>(`(() => {
      const s = document.querySelector("td.col-title .clamp-3"), cs = getComputedStyle(s), o = document.querySelectorAll("td.col-owner .owner-name")[1];
      return { clamp: cs.webkitLineClamp, overflow: cs.overflowY, whole: s.scrollHeight <= s.clientHeight + 1, owner: o.scrollWidth <= o.clientWidth + 1 };
    })()`);
    await browser.send("Emulation.setEmulatedMedia", { media: "", features: [] });
    expect(m.clamp === "none" || m.clamp === "").toBe(true);
    expect(m.overflow).toBe("visible");
    expect(m.whole).toBe(true);
    expect(m.owner).toBe(true);
  });

  it("below 1280 px the table may scroll inside its box, never the page", async () => {
    await show(listFrame(), 1024);
    expect(await browser.evaluate<boolean>("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")).toBe(false);
  });

  it.each([1280, 1440])("reserves no blank room under the table with nothing ticked, and ticking moves nothing, at %i px", async (width) => {
    await show(listFrame(), width);
    // The bar's room as BulkBar measures it: the bar's height and 32 px.
    await browser.evaluate(`(() => { const z = document.querySelector(".bulk-zone"); z.style.setProperty("--bulk-room", (document.querySelector(".bulk-bar").offsetHeight + 32) + "px"); return true; })()`);
    const gap = await browser.evaluate<number>(`(() => { const rows = document.querySelectorAll("table.bill-table tbody tr"); return Math.round(document.querySelector("#after-table").getBoundingClientRect().top - rows[rows.length - 1].getBoundingClientRect().bottom); })()`);
    expect(gap).toBeLessThanOrEqual(40);
    const where = `JSON.stringify([...document.querySelectorAll("table.bill-table tbody tr"), document.querySelector("#after-table")].map((e) => Math.round(e.getBoundingClientRect().top)))`;
    const before = await browser.evaluate<string>(where);
    await browser.evaluate(`document.querySelector(".bulk-bar").removeAttribute("data-empty")`);
    await wait(300);
    expect(await browser.evaluate<string>(where)).toBe(before);
    // Scrolled to the end, the floating bar rests below the table: it covers no row.
    await browser.evaluate(`scrollTo(0, document.documentElement.scrollHeight)`);
    await wait(100);
    const cover = await browser.evaluate<{ bar: number; last: number }>(`(() => { const rows = document.querySelectorAll("table.bill-table tbody tr"); return { bar: document.querySelector(".bulk-bar").getBoundingClientRect().top, last: rows[rows.length - 1].getBoundingClientRect().bottom }; })()`);
    expect(cover.bar).toBeGreaterThanOrEqual(cover.last);
  });
});
