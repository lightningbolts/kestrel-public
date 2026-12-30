// K-949: the changed screens in headless Chrome with the site's own stylesheets:
// - a refused Track card does not collapse the bill header, and names what was refused;
// - the alert panel's buttons are on top at 375, 768, and 1440 px;
// - a printed client table shows positions as text, keeps every column, and hides filters;
// - a printed report viewer fits the page;
// - bill titles keep their descenders, board owner names stay inside cards;
// - the phone activity title uses the row, and the bulk bar is at most two rows high and
//   never covers the selected row.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { Board } from "@/components/Board";
import { BillTable } from "@/components/BillTable";
import { LimitUpgrade } from "@/components/UpgradePrompt";
import { ListSettings } from "@/components/ListSettings";
import { SeenBar } from "@/components/SeenBar";
import type { BillRow } from "@/lib/data/bills";
import { runDir } from "./tmp-setup";

let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 30_000);
afterAll(() => browser?.close());

const css = siteCss();
function page(body: string): string {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>${body}</body></html>`;
}
async function show(body: string, width: number, theme: "light" | "dark" = "light", media = ""): Promise<void> {
  const file = join(mkdtempSync(join(runDir(), "k949-")), "page.html");
  writeFileSync(file, page(body));
  await browser.open(pathToFileURL(file).href, { width, theme });
  if (media) await browser.send("Emulation.setEmulatedMedia", { media, features: [] });
}

const UUID = "3f0c1a52-7d4e-4b8a-9a51-2f1c6e0b9d11";
const row = (n: number, over: Partial<BillRow> = {}): BillRow => ({
  itemId: `i${n}`,
  watchlistId: "l1",
  billId: `b${n}`,
  identifier: `HB ${1000 + n}`,
  title: `Concerning test subject ${n} with g and j descenders`,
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
  position: "support_if_amended",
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

function billHead(withCard: boolean): string {
  return renderToStaticMarkup(
    <main className="page">
      <div className="head">
        <div>
          <div className="eyebrow">HB 1003, 2025-26 session</div>
          <h1>
            <span className="bill-title-clamp">
              Concerning test subject 4 with long words going jogging in Olympia
            </span>
          </h1>
          <div className="meta">Official title under the short title</div>
        </div>
        <div className="actions">
          <button className="btn primary" type="button">
            Track this bill
          </button>
          <a className="btn" href="#">
            Public page
          </a>
        </div>
      </div>
      <div className="bill-area bill-page">
        <div data-track-upgrade-slot="">
          {withCard ? (
            <LimitUpgrade
              slug="acme"
              message="The Free plan tracks up to 25 bills, and Acme has 25."
              viewer={{ owner: true, billing: null }}
              doing={{ what: "tracking HB 1003", resume: "/bills/wa/2025-2026/hb-1003" }}
              className="track-upgrade"
            />
          ) : null}
        </div>
        <ol className="stage-track" aria-label="Bill stage">
          <li className="on">
            <span className="st-bar" />
            <span className="st-name">Introduced</span>
          </li>
          <li className="on">
            <span className="st-bar" />
            <span className="st-name">Passed origin chamber</span>
          </li>
          <li>
            <span className="st-bar" />
            <span className="st-name">Passed both chambers</span>
          </li>
        </ol>
        <section className="section" id="after-head">
          <div className="section-head">
            <h2>What it does</h2>
          </div>
          <p className="bill-lede">A lede under the title.</p>
        </section>
      </div>
    </main>,
  );
}

describe("the refused Track card and the bill header", () => {
  it.each([1440, 375])("keeps the title's width with the card shown at %i px", async (width) => {
    await show(billHead(false), width);
    const without = await browser.evaluate<number>(`document.querySelector(".head h1").getBoundingClientRect().width`);
    await show(billHead(true), width);
    const m = await browser.evaluate<{ w: number; card: { left: number; right: number; width: number }; text: string; W: number }>(
      `(() => {
        const h = document.querySelector(".head h1").getBoundingClientRect();
        const card = document.querySelector("[data-upgrade]").getBoundingClientRect();
        return { w: h.width, card: { left: card.left, right: card.right, width: card.width },
          text: document.querySelector("[data-upgrade]").textContent, W: innerWidth };
      })()`,
    );
    expect(Math.abs(m.w - without)).toBeLessThanOrEqual(1);
    expect(m.card.width).toBeGreaterThan(200);
    expect(m.card.left).toBeGreaterThanOrEqual(-1);
    expect(m.card.right).toBeLessThanOrEqual(m.W + 1);
    expect(m.text).toContain("Tracking HB 1003 needs more room than the Free plan's 25 bills.");
    expect(m.text).toContain("Upgrade to Advocate");
  });
});

describe("the list settings panel on a phone", () => {
  it.each([320, 375, 768, 1440])("stays inside the page frame and keeps its controls tappable at %i px", async (width) => {
    await show(
      renderToStaticMarkup(
        <main className="page">
          <div className="head">
            <div>
              <h1>Housing priorities</h1>
              <div className="meta">6 bills, for Cascade Growers Association</div>
            </div>
            <div className="actions">
              <ListSettings slug="acme" list={{ id: "l1", name: "Housing priorities" }} />
              <a className="btn" href="#">
                Share
              </a>
            </div>
          </div>
          <div className="ws-area" />
        </main>,
      ),
      width,
    );
    const m = await browser.evaluate<{
      panel: { left: number; right: number; top: number; bottom: number };
      W: number;
      controls: { label: string; inPanel: boolean; hit: boolean; visible: boolean }[];
    }>(`(() => {
      document.querySelector(".list-settings").open = true;
      const panel = document.querySelector(".list-settings-panel").getBoundingClientRect();
      const p = document.querySelector(".list-settings-panel");
      const els = [
        ["input", p.querySelector('input[name="name"]')],
        ["Rename", [...p.querySelectorAll("button")].find((b) => b.textContent.trim() === "Rename")],
        ["Archive list", [...p.querySelectorAll("button")].find((b) => b.textContent.trim() === "Archive list")],
      ];
      const controls = els.map(([label, el]) => {
        const r = el.getBoundingClientRect();
        const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return {
          label,
          inPanel: r.left >= panel.left - 0.5 && r.right <= panel.right + 0.5 && r.width > 0 && r.height > 0,
          hit: at === el || el.contains(at),
          visible: r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= innerHeight,
        };
      });
      return { panel: { left: panel.left, right: panel.right, top: panel.top, bottom: panel.bottom }, W: innerWidth, controls };
    })()`);
    expect(m.panel.left).toBeGreaterThanOrEqual(0);
    expect(m.panel.right).toBeLessThanOrEqual(m.W);
    expect(m.controls).toHaveLength(3);
    for (const c of m.controls) {
      expect(c, c.label).toMatchObject({ inPanel: true, hit: true, visible: true });
    }
  });
});

describe("the refused Track card in the flow", () => {
  it.each([768, 1440])("covers neither the title, the stage track, nor the section after it at %i px", async (width) => {
    await show(billHead(true), width);
    const m = await browser.evaluate<{
      card: { left: number; top: number; right: number; bottom: number };
      title: { left: number; top: number; right: number; bottom: number };
      track: { left: number; top: number; right: number; bottom: number };
      after: { left: number; top: number; right: number; bottom: number };
    }>(`(() => {
      const r = (s) => {
        const b = document.querySelector(s).getBoundingClientRect();
        return { left: b.left, top: b.top, right: b.right, bottom: b.bottom };
      };
      return {
        card: r("[data-upgrade]"),
        title: r(".head h1"),
        track: r(".stage-track"),
        after: r("#after-head"),
      };
    })()`);
    const hits = (a: typeof m.card, b: typeof m.card) =>
      a.left < b.right - 0.5 && a.right > b.left + 0.5 && a.top < b.bottom - 0.5 && a.bottom > b.top + 0.5;
    expect(hits(m.card, m.title)).toBe(false);
    expect(hits(m.card, m.track)).toBe(false);
    expect(hits(m.card, m.after)).toBe(false);
    expect(m.card.top).toBeLessThan(m.track.top);
  });
});

describe("the workspace home upgrade band", () => {
  it.each([768, 1440])("keeps the frame's band gap above the new-actions box at %i px", async (width) => {
    await show(
      renderToStaticMarkup(
        <main className="page">
          <div className="ws-area">
            <LimitUpgrade
              slug="acme"
              message="The Free plan tracks up to 25 bills, and Acme has 25."
              viewer={{ owner: true, billing: null }}
            />
            <SeenBar slug="acme" kind="workspace" targetId="ws" back="/w/acme" bills={10} events={2} />
          </div>
        </main>,
      ),
      width,
    );
    const m = await browser.evaluate<{ gap: number; band: boolean; seen: boolean }>(`(() => {
      const band = document.querySelector("[data-upgrade]").getBoundingClientRect();
      const seen = document.querySelector(".seen-bar").getBoundingClientRect();
      return { gap: seen.top - band.bottom, band: band.height > 0, seen: seen.height > 0 };
    })()`);
    expect(m.band).toBe(true);
    expect(m.seen).toBe(true);
    expect(m.gap).toBeGreaterThanOrEqual(width <= 900 ? 47 : 79);
  });
});

describe("the alert panel above the top bar", () => {
  const bar = `
    <header class="pub-nav"><nav aria-label="Public site">
      <a href="/" class="brand">Kestrel</a>
      <span class="pub-links"></span>
      <button type="button" class="search-btn">Search</button>
      <div class="ask-capsule" data-ask-capsule="">
        <div class="ask-capsule-cell"><div class="bell"><button type="button" class="bell-button" aria-label="Alerts"></button></div></div>
        <div class="ask-capsule-cell"><button type="button" class="ask-button"><span class="ask-button-label">Ask Kestrel</span></button></div>
      </div>
      <details class="avatar-menu"><summary class="avatar-trigger"><span class="u-avatar">MM</span></summary><div class="avatar-drop">Menu</div></details>
    </nav></header>
    <main class="page"><h1>Bill page</h1><p>Content under the bar.</p></main>
    <div class="bell-scrim" aria-hidden="true"></div>
    <div class="bell-panel" data-portal="" role="dialog" tabindex="-1" style="--bell-top:63px;--bell-right:16px">
      <div class="bell-head"><h2>Alerts</h2>
        <button type="button" class="btn link" id="mark-all">Mark all read</button>
        <button type="button" class="btn link bell-close" id="close-panel">Close</button>
      </div>
      <div class="bell-scroll"><p class="note">One unread alert.</p></div>
    </div>`;
  it.each([375, 768, 1440])("puts each panel button on top at %i px", async (width) => {
    await show(bar, width, "light");
    const result = await browser.evaluate<{ id: string; hit: boolean; text: string }[]>(`(() => {
      return [...document.querySelectorAll(".bell-panel button")].filter((b) => b.getClientRects().length > 0).map((b) => {
        const r = b.getBoundingClientRect();
        const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return { id: b.id, hit: at === b || b.contains(at), text: at?.textContent || "" };
      });
    })()`);
    expect(result.length).toBeGreaterThan(0);
    for (const b of result) expect(b, `${b.id} got ${b.text}`).toMatchObject({ hit: true });
    if (width === 375) expect(result.map((r) => r.id).sort()).toEqual(["close-panel", "mark-all"]);
  });
});

const editorWs = { slug: "acme", canEdit: true } as never;

describe("printing", () => {
  it("prints a client table with positions as text, whole columns, and no filter labels", async () => {
    const html = renderToStaticMarkup(
      <main className="page">
        <div className="ws-area">
          <div className="folder-tools">
            <span className="label-inline">View</span>
            <span className="label-inline">Position</span>
            <span className="label-inline">Owner</span>
            <button type="button" className="btn">
              Find
            </button>
          </div>
          <div className="box scroll-x">
            <BillTable ws={editorWs} rows={[row(1), row(2, { identifier: "HB 1001" })]} />
          </div>
        </div>
      </main>,
    );
    await show(html, 800, "light", "print");
    const m = await browser.evaluate<{
      tools: string;
      printPos: { display: string; text: string }[];
      sel: string;
      table: { scroll: number; client: number; right: number; W: number };
      headers: string[];
    }>(`(() => {
      const t = document.querySelector("table.bill-table");
      const ts = [...t.querySelectorAll("thead th")].map((th) => th.textContent);
      const last = t.querySelector("tbody tr td:last-child");
      return {
        tools: getComputedStyle(document.querySelector(".folder-tools")).display,
        printPos: [...document.querySelectorAll(".print-position")].map((e) => ({ display: getComputedStyle(e).display, text: e.textContent })),
        sel: getComputedStyle(document.querySelector(".col-position .sel")).display,
        table: { scroll: t.scrollWidth, client: t.clientWidth, right: t.getBoundingClientRect().right, W: window.innerWidth },
        headers: ts,
      };
    })()`);
    expect(m.tools).toBe("none");
    expect(m.printPos).toHaveLength(2);
    expect(m.printPos.every((p) => p.display !== "none" && p.text.includes("Support if amended"))).toBe(true);
    expect(m.sel).toBe("none");
    expect(m.headers).toContain("Client");
    expect(m.headers).toContain("Owner");
    expect(m.headers).toContain("Position");
    expect(m.table.right).toBeLessThanOrEqual(m.table.W + 1);
    expect(m.table.scroll).toBeLessThanOrEqual(m.table.client + 1);
    await browser.send("Emulation.setEmulatedMedia", { media: "", features: [] });
  });

  it("prints the report viewer whole instead of cropping it", async () => {
    const html = `
      <main class="page"><div class="ws-area"><div class="pdf-view">
        <div class="pdf-bar"><span class="note">PDF file</span><span class="row-forms"><a class="btn" href="#">Download</a></span></div>
        <div class="pdf-viewer"><div class="pdf-toolbar"><span class="note">1 page</span></div>
          <div class="pdf-stage"><canvas class="pdf-page" width="1520" height="1960" style="width:760px;height:980px"></canvas></div>
        </div>
        <p class="note"><a href="#">Back to reports</a></p>
      </div></div></main>`;
    await show(html, 800, "light", "print");
    const m = await browser.evaluate<{ toolbar: string; stage: { overflow: string; max: string }; page: { left: number; right: number; W: number }; back: string }>(`(() => {
      const p = document.querySelector(".pdf-page").getBoundingClientRect();
      const s = getComputedStyle(document.querySelector(".pdf-stage"));
      return { toolbar: getComputedStyle(document.querySelector(".pdf-toolbar")).display,
        stage: { overflow: s.overflow, max: s.maxHeight }, page: { left: p.left, right: p.right, W: innerWidth },
        back: getComputedStyle(document.querySelector(".pdf-view > p.note")).display };
    })()`);
    expect(m.toolbar).toBe("none");
    expect(m.stage.overflow).toBe("visible");
    expect(m.stage.max).toBe("none");
    expect(m.page.left).toBeGreaterThanOrEqual(-1);
    expect(m.page.right).toBeLessThanOrEqual(m.page.W + 1);
    expect(m.back).toBe("none");
    await browser.send("Emulation.setEmulatedMedia", { media: "", features: [] });
  });
});

describe("the remaining layout defects", () => {
  it("keeps the official title's descenders inside its two-line clamp", async () => {
    await show(billHead(false), 1440);
    const m = await browser.evaluate<{ lh: number; font: number; pb: number; lines: number }>(`(() => {
      const el = document.querySelector(".bill-title-clamp");
      const s = getComputedStyle(el);
      return { lh: parseFloat(s.lineHeight), font: parseFloat(s.fontSize), pb: parseFloat(s.paddingBottom), lines: 2 };
    })()`);
    expect(m.lh / m.font).toBeGreaterThanOrEqual(1.15);
    expect(m.pb).toBeGreaterThan(0);
  });

  it.each([1440, 375])("keeps owner names inside Board cards at %i px", async (width) => {
    const rows = [
      row(1, { stage: "in_committee", assigneeName: "Marcus Member With A Long Name" }),
      row(2, { stage: "passed_origin", assigneeName: "Alexandria Longname" }),
    ];
    await show(
      renderToStaticMarkup(
        <main className="page">
          <div className="ws-area">
            <Board rows={rows} slug="acme" />
          </div>
        </main>,
      ),
      width,
    );
    const m = await browser.evaluate<{ outside: string[]; overflow: boolean }>(`(() => {
      const outside = [];
      for (const owner of document.querySelectorAll(".card-owner")) {
        const card = owner.closest(".card").getBoundingClientRect();
        const r = owner.getBoundingClientRect();
        if (r.right > card.right + 0.5 || r.left < card.left - 0.5) outside.push(owner.textContent + " " + Math.round(r.right) + ">" + Math.round(card.right));
      }
      return { outside, overflow: document.documentElement.scrollWidth > innerWidth + 0.5 };
    })()`);
    expect(m.outside).toEqual([]);
    expect(m.overflow).toBe(false);
  });

  it.each([375, 320])("gives the activity feed title the row at %i px", async (width) => {
    const html = `
      <main class="page"><div class="ws-area">
        <div class="box scroll-x"><table class="t feed">
          <colgroup><col class="col-bill"><col class="col-action"><col class="col-title"><col class="col-position"><col class="col-client"></colgroup>
          <thead><tr><th class="col-bill">Bill</th><th class="col-action">Action</th><th class="col-title">Title</th><th class="col-position">Position</th><th class="col-client">Client</th></tr></thead>
          <tbody class="feed-day"><tr class="feed-day-head"><th colspan="5"><h2 class="day-rule">Seen Today</h2></th></tr>
            <tr>
              <td class="col-bill"><a class="bill-no" href="#">HB 1010</a></td>
              <td class="col-action"><a href="#">Third reading, passed.</a></td>
              <td class="col-title"><span class="feed-title" title="Concerning test subject 10">Concerning test subject 10</span></td>
              <td class="col-position"><span class="pos-mark pos-support">Support</span></td>
              <td class="col-client">Acme Health</td>
            </tr>
          </tbody>
        </table></div>
      </div></main>`;
    await show(html, width);
    const m = await browser.evaluate<{ w: number; page: number; overflow: boolean }>(`(() => {
      const td = document.querySelector("td.col-title").getBoundingClientRect();
      const page = document.querySelector(".ws-area").getBoundingClientRect();
      return { w: td.width, page: page.width, overflow: document.documentElement.scrollWidth > innerWidth + 0.5 };
    })()`);
    expect(m.w).toBeGreaterThan(m.page * 0.8);
    expect(m.overflow).toBe(false);
  });

  it("keeps the 375 px bulk bar within two rows and off the selected row", async () => {
    const html = renderToStaticMarkup(
      <main className="page">
        <div className="ws-area">
          <div className="box scroll-x">
            <table className="t bill-table" data-bulk-table="bulk">
              <thead>
                <tr>
                  <th className="col-bill">Bill</th>
                  <th className="col-title">Title</th>
                  <th className="col-stage">Stage</th>
                  <th className="col-position">Position</th>
                </tr>
              </thead>
              <tbody>
                <tr id="selected">
                  <td className="col-bill">HB 1001</td>
                  <td className="col-title">Concerning selected row</td>
                  <td className="col-stage">In committee</td>
                  <td className="col-position">Support</td>
                </tr>
              </tbody>
            </table>
          </div>
          <form className="bulk-bar" data-floating="" aria-label="Selected bills">
            <span className="bulk-count">1 bill selected</span>
            <button type="button" className="btn small">Clear</button>
            <span className="bulk-group">
              <span className="sel"><button type="button" className="btn small">Owner</button></span>
              <button type="submit" className="btn small">Assign owner</button>
            </span>
            <span className="bulk-group">
              <span className="sel"><button type="button" className="btn small">Position</button></span>
              <button type="submit" className="btn small">Set position</button>
            </span>
            <button type="submit" className="btn small">Mark selected as seen</button>
            <button type="submit" className="btn small danger">Remove from list</button>
          </form>
        </div>
      </main>,
    );
    await show(html, 375);
    const m = await browser.evaluate<{ h: number; row: { top: number; bottom: number }; bar: { top: number; bottom: number }; overflow: boolean }>(`(() => {
      const row = document.getElementById("selected").getBoundingClientRect();
      const bar = document.querySelector(".bulk-bar").getBoundingClientRect();
      return { h: bar.height, row: { top: row.top, bottom: row.bottom }, bar: { top: bar.top, bottom: bar.bottom },
        overflow: document.documentElement.scrollWidth > innerWidth + 0.5 };
    })()`);
    expect(m.h).toBeLessThanOrEqual(2 * 44 + 16);
    expect(m.bar.top >= m.row.bottom - 0.5 || m.bar.bottom <= m.row.top + 0.5).toBe(true);
    expect(m.overflow).toBe(false);
  });
});
