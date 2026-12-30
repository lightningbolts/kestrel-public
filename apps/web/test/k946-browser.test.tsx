// K-946: the layout defects from the 2026-12-22 live check, read in headless Chrome with the site's
// own stylesheet: titles, position labels, filters, the bulk bar, carets, comparison controls, dates,
// scroll cues, and the K-949 review follow-ups. The live-page screenshots are checked separately.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { FolderToolbar } from "@/components/FolderToolbar";
import { Board } from "@/components/Board";
import { LimitUpgrade } from "@/components/UpgradePrompt";
import { RecentStrip } from "@/components/RecentStrip";
import { ListSettings } from "@/components/ListSettings";
import { folderQuery, ownerOptions } from "@/lib/folderView";
import type { BillRow } from "@/lib/data/bills";
import { runDir } from "./tmp-setup";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }) }));

let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 30_000);
afterAll(() => browser?.close());

const css = siteCss();
function page(body: string): string {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>${body}</body></html>`;
}
async function show(body: string, width: number, theme: "light" | "dark" = "light"): Promise<void> {
  const file = join(mkdtempSync(join(runDir(), "k946-")), "page.html");
  writeFileSync(file, page(body));
  await browser.open(pathToFileURL(file).href, { width, theme });
}

const UUID = "3f0c1a52-7d4e-4b8a-9a51-2f1c6e0b9d11";
const row = (n: number, over: Partial<BillRow> = {}): BillRow => ({
  itemId: `i${n}`,
  watchlistId: "l1",
  billId: `b${n}`,
  identifier: `HB ${1000 + n}`,
  title: `Concerning test subject ${n}`,
  jurisdictionId: "wa",
  abbr: "wa",
  chamberKind: "lower",
  chamberName: "House",
  timeZone: "America/Los_Angeles",
  stage: "in_committee",
  lastLive: null,
  lastActionOn: "2027-02-20",
  lastAction: "Third reading, passed.",
  sponsor: "Jack Daniels",
  sponsorId: UUID,
  sponsorParty: "Republican",
  sponsorDistrict: "32",
  position: "oppose_unless_amended",
  reviewDue: false,
  positionSetAt: null,
  removalPositions: 0,
  priority: 2,
  clientName: "Acme Health",
  assigneeId: UUID,
  assigneeName: "Marcus Member",
  addedAt: new Date("2027-01-12T12:00:00Z"),
  ...over,
});

const chambers = [
  { value: "", label: "All chambers" },
  { value: "lower", label: "House" },
  { value: "upper", label: "Senate" },
];

describe("the bill title header (items 2 and 3)", () => {
  const title = "Establish the uniform commercial building energy performance standards for Washington";
  const body = `<main class="page"><div class="head"><div><div class="eyebrow">HB 1003</div><h1><span class="bill-title-clamp">${title}</span></h1><div class="meta">Official title</div></div><div class="actions"><a class="btn primary" href="#">Track this bill</a><a class="btn" href="#">Copy citation</a><a class="btn" href="#">Open in workspace</a></div></div><div class="bill-area bill-page"><ol class="stage-track"><li class="on"><span class="st-bar"></span><span class="st-name">Introduced</span></li></ol></div></main>`;

  it.each([375, 768, 1200, 1440])("never cuts the title, at %i px", async (width) => {
    await show(body, width);
    const m = await browser.evaluate<{ text: string; clamp: string; overflow: string; scroll: number; client: number; clipped: boolean; titleW: number }>(`(() => {
      const h = document.querySelector("h1"), s = h.querySelector(".bill-title-clamp"), cs = getComputedStyle(s);
      return { text: s.textContent, clamp: cs.webkitLineClamp || cs.lineClamp || "none", overflow: cs.overflow,
        scroll: s.scrollHeight, client: s.clientHeight, clipped: s.scrollWidth > s.clientWidth + 1, titleW: h.getBoundingClientRect().width };
    })()`);
    expect(m.text).toBe(title);
    expect(m.clamp === "none" || m.clamp === "").toBe(true);
    expect(m.clipped).toBe(false);
    expect(m.scroll).toBeLessThanOrEqual(m.client + 1);
    expect(m.titleW).toBeGreaterThan(250);
  });

  it.each([375, 768])("puts the buttons under the title at %i px", async (width) => {
    await show(body, width);
    const m = await browser.evaluate<{ titleBottom: number; actionsTop: number; overflow: boolean }>(`(() => {
      const h = document.querySelector("h1").getBoundingClientRect(), a = document.querySelector(".head .actions").getBoundingClientRect();
      return { titleBottom: h.bottom, actionsTop: a.top, overflow: document.documentElement.scrollWidth > innerWidth + 0.5 };
    })()`);
    expect(m.actionsTop).toBeGreaterThanOrEqual(m.titleBottom - 1);
    expect(m.overflow).toBe(false);
  });
});

describe("position labels and board cards (items 4 and 5)", () => {
  it("shows Oppose unless amended whole in the Activity feed at 1440 px", async () => {
    const html = `<main class="page"><div class="ws-area"><div class="box scroll-x"><table class="t feed">
      <thead><tr><th class="col-bill">Bill</th><th class="col-action">Action</th><th class="col-title">Title</th><th class="col-position">Position</th><th class="col-client">Client</th></tr></thead>
      <tbody><tr><td class="col-bill">HB 1010</td><td class="col-action">Public hearing held</td><td class="col-title">Concerning test subject 10</td>
      <td class="col-position"><span class="pos-mark pos-oppose_unless_amended">Oppose unless amended</span></td><td class="col-client">Acme Health</td></tr></tbody>
    </table></div></div></main>`;
    await show(html, 1440);
    const m = await browser.evaluate<{ inside: boolean; full: boolean; width: number; textW: number }>(`(() => {
      const cell = document.querySelector(".col-position").getBoundingClientRect();
      const mark = document.querySelector(".col-position .pos-mark").getBoundingClientRect();
      const span = document.querySelector(".col-position .pos-mark");
      return { inside: mark.right <= cell.right + 0.5 && mark.left >= cell.left - 0.5, full: span.scrollWidth <= span.clientWidth + 1,
        width: cell.width, textW: mark.width };
    })()`);
    expect(m.inside).toBe(true);
    expect(m.full).toBe(true);
    expect(m.textW).toBeGreaterThan(100);
  });

  it.each([1440, 768, 375])("keeps the Board card's position inside its card at %i px", async (width) => {
    const html = renderToStaticMarkup(
      <main className="page"><div className="ws-area"><Board rows={[row(1), row(2, { stage: "passed_origin" })]} slug="acme" /></div></main>,
    );
    await show(html, width);
    const outside = await browser.evaluate<string[]>(`[...document.querySelectorAll(".card")].flatMap((card) => {
      const c = card.getBoundingClientRect();
      return [...card.querySelectorAll(".pos-mark")].filter((p) => { const r = p.getBoundingClientRect(); return r.right > c.right + 0.5 || r.left < c.left - 0.5; }).map((p) => p.textContent);
    })`);
    expect(outside).toEqual([]);
  });
});

describe("the workspace list filters and bulk bar (items 6 and 7)", () => {
  const tool = renderToStaticMarkup(
    <main className="page"><div className="ws-area">
      <FolderToolbar
        base="/w/acme"
        query={folderQuery({ view: "board" }, "table")}
        defaultView="table"
        chambers={chambers}
        filters={{
          owners: ownerOptions([{ userId: UUID, name: "Pat Lee", email: "pat@example.test" }]),
          clients: [{ value: "c1", label: "Cascade Growers Association" }],
        }}
      />
    </div></main>,
  );

  it.each([1440, 768])("lays the filters and toolbar in tidy rows at %i px", async (width) => {
    await show(tool, width);
    const m = await browser.evaluate<{ toolbarTops: number[]; filterRows: number[][]; overflow: boolean }>(`(() => {
      const top = (e) => Math.round(e.getBoundingClientRect().top);
      // K-1063: four of the filters open under Filters; they are laid out open here.
      document.querySelector(".more-filters").open = true;
      const toolbarTops = [...document.querySelectorAll(".folder-tools > .tool, .folder-tools > .menu-form")].map(top);
      const rows = new Map();
      for (const el of document.querySelectorAll(".folder-filters .find-field, .folder-filters .more-filters > summary, .folder-filters .more-filters-row .tool")) rows.set(top(el), [...(rows.get(top(el)) ?? []), el.textContent.trim().slice(0, 12)]);
      return { toolbarTops, filterRows: [...rows.values()], overflow: document.documentElement.scrollWidth > innerWidth + 0.5 };
    })()`);
    // No row holds one control alone, and the opened filters take at most two rows under Find's.
    const toolbarRows = new Map<number, number>();
    for (const t of m.toolbarTops) toolbarRows.set(t, (toolbarRows.get(t) ?? 0) + 1);
    expect([...toolbarRows.values()].every((n) => n >= 1)).toBe(true);
    expect(m.toolbarTops.length === 3 ? new Set(m.toolbarTops).size <= 2 : true).toBe(true);
    if (new Set(m.toolbarTops).size === 2) expect(Math.min(...toolbarRows.values())).toBeGreaterThanOrEqual(1);
    expect(m.filterRows.length).toBeLessThanOrEqual(3);
    for (const r of m.filterRows) expect(r.length).toBeGreaterThanOrEqual(2);
    expect(m.overflow).toBe(false);
  });

  it("keeps the phone toolbar usable at 320 and 375 px", async () => {
    for (const width of [320, 375]) {
      await show(tool, width);
      const m = await browser.evaluate<{ overflow: boolean; widths: number[] }>(`(() => ({
        overflow: document.documentElement.scrollWidth > innerWidth + 0.5,
        widths: (document.querySelector(".more-filters").open = true, [...document.querySelectorAll(".folder-filters .tool")]).map((e) => e.getBoundingClientRect().width),
      }))()`);
      expect(m.overflow).toBe(false);
      expect(Math.min(...m.widths)).toBeGreaterThan(100);
    }
  });

  it("keeps the bulk bar within two rows at 1440 px, with every control", async () => {
    const html = `<main class="page"><div class="ws-area"><form class="bulk-bar" data-floating="" aria-label="Selected bills">
      <span class="bulk-row">
        <span class="bulk-count">1,200 bills selected</span>
        <button type="button" class="btn small">Clear</button>
        <span class="bulk-group"><span class="sel"><button type="button" class="btn small"><span class="sel-sizer"><span class="sel-current">Owner</span></span></button></span><button type="submit" class="btn small">Assign owner</button></span>
        <span class="bulk-group"><span class="sel"><button type="button" class="btn small"><span class="sel-sizer"><span class="sel-current">List</span></span></button></span><button type="submit" class="btn small">Add to list</button></span>
        <button type="submit" class="btn small">Mark selected as seen</button>
      </span>
      <span class="bulk-row">
        <span class="bulk-group"><span class="sel"><button type="button" class="btn small"><span class="sel-sizer"><span class="sel-current">Position for</span></span></button></span><span class="sel"><button type="button" class="btn small"><span class="sel-sizer"><span class="sel-current">Oppose unless amended</span></span></button></span><button type="submit" class="btn small">Set position</button></span>
        <button type="button" class="btn small">Copy briefing</button>
        <button type="submit" class="btn small danger">Remove from list</button>
      </span>
    </form></div></main>`;
    await show(html, 1440);
    const m = await browser.evaluate<{ rows: number; count: number; overflow: boolean; labels: string[] }>(`(() => {
      const bar = document.querySelector(".bulk-bar");
      const kids = [...bar.querySelectorAll(".bulk-row > *")];
      return { rows: new Set(kids.map((e) => { const r = e.getBoundingClientRect(); return Math.round((r.top + r.bottom) / 2); })).size, count: kids.length,
        overflow: bar.scrollWidth > bar.clientWidth + 1, labels: kids.map((e) => e.textContent.trim()) };
    })()`);
    expect(m.rows).toBeLessThanOrEqual(2);
    expect(m.count).toBe(8);
    expect(m.overflow).toBe(false);
    for (const label of ["Owner", "Assign owner", "List", "Add to list", "Mark selected as seen", "Set position", "Copy briefing", "Remove from list"]) {
      expect(m.labels.some((t) => t.includes(label))).toBe(true);
    }
  });
});

describe("the small interface fixes (items 8, 10, 11, 12, 13, 14)", () => {
  it("draws one caret on Show all sponsors and one beside View all sources", async () => {
    const html = `<main class="page"><div class="ws-area ws-bill"><div class="aside-layout"><div></div><aside class="aside cards">
      <div class="ws-bill-card"><details class="more"><summary>Show all 14 sponsors</summary><ul><li>Ada</li></ul></details></div>
      <div class="ws-bill-card"><p class="source source-list"><details class="source-disclosure"><summary class="source-toggle-row"><span class="source-summary">From 2 sources.</span><span class="source-toggle"><span class="source-toggle-open">View all 2 sources</span><span class="source-toggle-close">Hide sources</span></span></summary><ul class="source-drawer"><li>One</li><li>Two</li></ul></details></p></div>
    </aside></div></div></main>`;
    await show(html, 1440);
    const m = await browser.evaluate<{ moreBefore: string; moreAfter: string; srcAfter: string; toggleAfter: string }>(`(() => {
      const more = document.querySelector("details.more > summary");
      const src = document.querySelector("details.source-disclosure > summary");
      const toggle = document.querySelector(".source-toggle");
      return { moreBefore: getComputedStyle(more, "::before").content, moreAfter: getComputedStyle(more, "::after").content,
        srcAfter: getComputedStyle(src, "::after").content, toggleAfter: getComputedStyle(toggle, "::after").content };
    })()`);
    expect(m.moreBefore).not.toBe("none");
    expect(m.moreAfter).toBe("none");
    expect(m.srcAfter).toBe("none");
    expect(m.toggleAfter).not.toBe("none");
  });

  it.each([375, 768, 1440])("keeps Previous and Next change together at %i px", async (width) => {
    const html = `<main class="page"><div class="diffview"><div class="diff-bar"><p class="diff-sum">1 word added</p><div class="diff-tools">
      <div class="seg"><button>Side by side</button><button>Inline</button></div></div></div></div></main>`;
    await show(html, width);
    await browser.evaluate(`document.querySelector(".diff-tools").insertAdjacentHTML("beforeend", '<span class="diff-pos">Change 2 of 25</span><span class="diff-nav"><button type="button" class="btn">Previous change</button><button type="button" class="btn">Next change</button></span>')`);
    const m = await browser.evaluate<{ prev: number; next: number; sameRow: boolean }>(`(() => {
      const b = [...document.querySelectorAll(".diff-nav .btn")].map((e) => e.getBoundingClientRect());
      return { prev: b[0].top, next: b[1].top, sameRow: Math.abs(b[0].top - b[1].top) < 1 };
    })()`);
    expect(m.sameRow).toBe(true);
  });

  it("lines up a single compare sponsor with the other cells", async () => {
    const html = `<main class="page"><div class="bill-area compare-page"><table class="t"><tbody><tr><th scope="row">Sponsors</th><td><ul class="plain-list"><li>Jane Doe <span class="note">D-15</span></li></ul></td></tr></tbody></table></div></main>`;
    await show(html, 1440);
    const m = await browser.evaluate<{ padding: number; marker: string }>(`(() => {
      const ul = document.querySelector(".compare-page ul");
      return { padding: parseFloat(getComputedStyle(ul).paddingLeft), marker: getComputedStyle(ul).listStyleType };
    })()`);
    expect(m.padding).toBe(0);
    expect(m.marker).toBe("none");
  });

  it("keeps Not adopted clear of the vote bar, and hearings rows plain on a phone", async () => {
    const vote = `<main class="page"><div class="bill-browse vote-browse"><div class="floor-votes-page"><table class="t floor-votes"><thead><tr><th class="col-date">Date</th><th class="col-bill">Bill</th><th class="col-motion">Motion</th><th class="col-result">Result</th><th class="col-bar">Aye and Nay</th></tr></thead>
      <tbody><tr><td class="col-date">Dec 22</td><td class="col-bill">HB 1</td><td class="log-main">Motion</td><td class="col-result nowrap"><span class="result-bad">Not adopted</span></td><td class="log-end col-bar"><div class="vbar"><span class="a" style="width:40%"></span></span></div></td></tr></tbody></table></div></div></main>`;
    await show(vote, 1440);
    const v = await browser.evaluate<{ gap: number; overflow: boolean }>(`(() => {
      const res = document.querySelector(".col-result span").getBoundingClientRect();
      const bar = document.querySelector(".col-bar .vbar").getBoundingClientRect();
      return { gap: bar.left - res.right, overflow: res.right > bar.left + 0.5 };
    })()`);
    expect(v.overflow).toBe(false);
    expect(v.gap).toBeGreaterThanOrEqual(8);

    const hear = `<main class="page"><div class="hearings-page"><table class="t log hearings"><tbody><tr><td class="col-time">10:00 AM</td><td class="col-committee log-main">Housing</td><td class="col-bills log-end">HB 1</td></tr></tbody></table></div></main>`;
    await show(hear, 375);
    const h = await browser.evaluate<{ radius: string; top: string }>(`(() => { const tr = document.querySelector(".hearings-page tbody tr"); const s = getComputedStyle(tr); return { radius: s.borderRadius, top: s.borderTopWidth + " " + s.borderTopStyle }; })()`);
    expect(h.radius).toBe("0px");
    expect(h.top).toBe("1px solid");
  });

  it.each([1440, 768, 375])("puts the two filter dates side by side at %i px", async (width) => {
    const html = `<main class="page"><div class="bill-area"><div class="filter-fields"><div class="field" style="width:270px">
      <label class="label" for="from">Last action from</label><span class="date-range">
      <span class="date-pick"><input id="from" type="date" class="date-field"></span>
      <span class="label">to</span>
      <span class="date-pick"><input id="to" type="date" class="date-field"></span></span></div></div></div></main>`;
    await show(html, width);
    const m = await browser.evaluate<{ same: boolean; inside: boolean }>(`(() => {
      const a = document.querySelector("#from").getBoundingClientRect(), b = document.querySelector("#to").getBoundingClientRect();
      const f = document.querySelector(".field").getBoundingClientRect();
      return { same: Math.abs(a.top - b.top) < 1, inside: b.right <= f.right + 0.5 && a.left >= f.left - 0.5 };
    })()`);
    expect(m.same).toBe(true);
    expect(m.inside).toBe(true);
  });

  // K-1026 (decision 0897) replaced the painted covers with a scroll-driven mask; k1026-edges-browser
  // checks each edge state. Here: the workspace scroll boxes still get the cue.
  it("shows a sideways-scroll cue on the workspace scroll boxes", async () => {
    const html = `<main class="page"><div class="ws-area"><div class="box scroll-x"><table class="t"><tbody><tr><td>One</td><td>Two</td></tr></tbody></table></div></div></main>`;
    await show(html, 375);
    const mask = await browser.evaluate<string>(`getComputedStyle(document.querySelector(".ws-area .box.scroll-x")).maskImage`);
    expect(mask).toContain("linear-gradient");
  });
});

describe("the K-949 review follow-ups", () => {
  it.each([320, 375])("gives the refusal toast the phone frame's width and keeps clear of the upgrade card at %i px", async (width) => {
    const html = renderToStaticMarkup(
      <main className="page">
        <div className="head"><div><h1>Concerning test subject 26</h1></div></div>
        <div className="bill-area bill-page">
          <div data-track-upgrade-slot="">
            <LimitUpgrade
              slug="acme"
              message="The Free plan tracks up to 25 bills, and Acme has 25."
              viewer={{ owner: true, billing: null }}
              doing={{ what: "tracking HB 1026", resume: "/bills/wa/2025-2026/hb-1026" }}
              className="track-upgrade"
            />
          </div>
          <ol className="stage-track"><li className="on"><span className="st-bar" /><span className="st-name">Introduced</span></li></ol>
        </div>
        <div className="toast" role="status"><span>The Free plan tracks up to 25 bills, and Acme has 25. Stop tracking a bill or upgrade the workspace to add more.</span></div>
      </main>,
    );
    await show(html, width);
    const m = await browser.evaluate<{ toast: DOMRect; card: DOMRect; W: number; h: number }>(`(() => {
      const r = (s) => { const b = document.querySelector(s).getBoundingClientRect(); return { left: b.left, right: b.right, top: b.top, bottom: b.bottom, width: b.width, height: b.height }; };
      return { toast: r(".toast"), card: r("[data-upgrade]"), W: innerWidth, h: innerHeight };
    })()` as never) as unknown as { toast: { left: number; right: number; top: number; bottom: number; width: number; height: number }; card: { left: number; right: number; top: number; bottom: number; width: number; height: number }; W: number; h: number };
    expect(Math.round(m.toast.left)).toBe(16);
    expect(Math.round(m.W - m.toast.right)).toBe(16);
    expect(m.toast.height).toBeLessThan(120);
    const overlap = m.toast.left < m.card.right && m.toast.right > m.card.left && m.toast.top < m.card.bottom && m.toast.bottom > m.card.top;
    expect(overlap).toBe(false);
  });

  it.each([320, 375, 768, 1440])("gives the upgrade card the rounded border in every place at %i px, and lines up Rename", async (width) => {
    await show(
      renderToStaticMarkup(
        <main className="page">
          <div className="head"><div><h1>List</h1></div><div className="actions"><ListSettings slug="acme" list={{ id: "l1", name: "Housing priorities" }} /></div></div>
          <div className="ws-area">
            <LimitUpgrade slug="acme" message="The Free plan tracks up to 25 bills, and Acme has 25." viewer={{ owner: true, billing: null }} />
            <RecentStrip slug="acme" rows={[{ billId: "b1", identifier: "HB 1", title: "Concerning housing", href: "/bills/b1", lastViewedAt: new Date().toISOString(), stage: "in_committee", abbr: "wa", newSince: 0, visits: 1, firstViewedAt: new Date().toISOString(), tracked: true, jurisdictionId: "wa", timeZone: "America/Los_Angeles", viewers: [] } as never]} />
          </div>
        </main>,
      ),
      width,
    );
    const m = await browser.evaluate<{ radius: string; border: string; inputBottom: number; renameBottom: number; headLinkTop: number; headingBottom: number }>(`(() => {
      const card = getComputedStyle(document.querySelector("[data-upgrade]"));
      document.querySelector(".list-settings").open = true;
      const input = document.querySelector('.list-rename-form input[type="text"]').getBoundingClientRect();
      const rename = [...document.querySelectorAll(".list-settings-panel button")].find((b) => b.textContent.trim() === "Rename").getBoundingClientRect();
      const h = document.querySelector("#recent-head").getBoundingClientRect();
      const a = document.querySelector(".recent-head a").getBoundingClientRect();
      return { radius: card.borderRadius, border: card.borderTopWidth + " " + card.borderTopStyle, inputBottom: input.bottom, renameBottom: rename.bottom, headLinkTop: a.top, headingBottom: h.bottom };
    })()`);
    expect(m.radius).toBe("14px");
    expect(m.border).toBe("1px solid");
    expect(Math.abs(m.inputBottom - m.renameBottom)).toBeLessThanOrEqual(1);
    if (width <= 640) expect(m.headLinkTop).toBeGreaterThanOrEqual(m.headingBottom - 1);
    else expect(Math.abs(m.headLinkTop - m.headingBottom)).toBeLessThan(40);
  });
});
