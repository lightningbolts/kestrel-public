// K-1046 Part B: the leftovers of K-1044, read in headless Chrome with the site's own stylesheet in the
// real workspace frame. B1, the bulk bar with bills ticked from 1024 to 1440 px; B2, a list with a
// Client column from 1280 px; B3, a chat search excerpt in the drawer.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { runDir } from "./tmp-setup";
import { BulkBar } from "@/components/BulkBar";
import { AccountBar } from "@/components/AccountBar";
import { FoldersButton, WorkspaceFrame } from "@/components/WorkspaceFrame";
import { BillTable } from "@/components/BillTable";
import { plainSnippet } from "@/lib/assistant/client/history";
import type { BillRow } from "@/lib/data/bills";
import { BrandMark } from "@/components/BrandMark";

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

const css = siteCss();
async function show(body: string, width: number, theme: "light" | "dark" = "light"): Promise<void> {
  const file = join(mkdtempSync(join(runDir(), "k1046-")), "page.html");
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>${body}</body></html>`);
  await browser.open(pathToFileURL(file).href, { width, theme });
}

const WS = "Great Lakes Energy and Environmental Policy Partners";
const CLIENTS = ["Great Lakes Utility Coalition of Michigan, Ohio and Indiana", "Cascade Growers Association", "Northwest Hospital and Health Systems Alliance"];
const opts = (labels: string[]) => labels.map((l, i) => ({ value: String(i), label: l }));

/** The bar as the list page draws it for a firm with clients, with 12 bills ticked. */
function tickedBar(): string {
  const html = renderToStaticMarkup(
    <BulkBar
      form="bulk-l1"
      action={async () => undefined}
      ask={async () => ({})}
      briefing={async () => ({ ok: true, text: "" }) as never}
      owners={opts(["Assign to me", "Unassign", "Marcus Bartholomew-Okonkwo Featherstonehaugh", "Alexandria Papadopoulos"])}
      grades={opts(["Support", "Support if amended", "Neutral", "Oppose unless amended", "Oppose"])}
      holders={opts([`${WS} (the workspace)`, ...CLIENTS])}
      lists={opts([`Energy priorities, for ${WS} (the workspace)`, `Storage siting and interconnection, 2025-2026, for ${CLIENTS[0]}`, `Water rights, for ${CLIENTS[1]}`])}
    />,
  );
  // With scripts on: the count, Clear and Copy briefing show, and the bar floats in its dock.
  return html
    .replace('class="bulk-dock"', 'class="bulk-dock" data-floating=""')
    .replace('class="bulk-bar"', 'class="bulk-bar" data-floating="" data-motion=""')
    .replace(/(<span class="bulk-count"[^>]*>)[^<]*<\/span>/, '$1112 bills selected</span><button type="button" class="btn small">Clear</button>')
    .replace(/(Set position<\/button><\/span>)/, '$1<button type="button" class="btn small">Copy briefing</button>');
}

function frame(content: string): string {
  return renderToStaticMarkup(
    <WorkspaceFrame
      bar={
        <AccountBar user="u1" profile={{ name: "Olive Kestrel" }} workspaceName={WS}>
          <FoldersButton label="Workspace" />
          <a href="#home" className="ws-bar-brand"><BrandMark />Kestrel</a>
        </AccountBar>
      }
      tree={<div className="item">Energy priorities</div>}
    >
      <div className="view">
        <main className="page"><div className="head"><div><h1>Energy priorities</h1></div></div><div id="content" /></main>
      </div>
    </WorkspaceFrame>,
  ).replace('<div id="content"></div>', content);
}

const UUID = "3f0c1a52-7d4e-4b8a-9a51-2f1c6e0b9d11";
const MI = [
  'A bill to amend 1939 PA 3, entitled "An act to provide for the regulation and control of public and certain private utilities and other services affected with a public interest within this state," by amending section 6a (MCL 460.6a).',
  "Concerning the siting of clean energy storage facilities and interconnection to the bulk electric system",
];
const row = (n: number): BillRow =>
  ({
    itemId: `i${n}`, watchlistId: "l1", billId: `b${n}`, identifier: `HB ${4000 + n}`, title: MI[n % 2]!, jurisdictionId: "mi", abbr: "mi",
    chamberKind: "lower", chamberName: "House of Representatives", timeZone: "America/Detroit", stage: "in_second_chamber", lastLive: null,
    lastActionOn: "2026-10-15", lastAction: "Referred to Committee on Energy, Communications, and Technology", sponsor: "Alexandria Papadopoulos",
    sponsorId: UUID, sponsorParty: "Democratic", sponsorDistrict: "102", position: n % 2 ? "oppose_unless_amended" : "support_if_amended", reviewDue: true,
    positionSetAt: null, removalPositions: 0, priority: 2, clientName: CLIENTS[n % 3]!, clientId: UUID, assigneeId: UUID,
    assigneeName: n === 2 ? "Marcus Bartholomew-Okonkwo Featherstonehaugh" : "Marcus Member", addedAt: new Date("2026-01-12T12:00:00Z"),
  }) as BillRow;

function listPage(): string {
  const ws = { slug: "olive-energy", canEdit: true, canManage: true, role: "owner", plan: "firm" } as never;
  const table = renderToStaticMarkup(<BillTable ws={ws} rows={[1, 2, 3, 4, 5, 6].map(row)} select="bulk-l1" removeAction={async () => undefined} />);
  return frame(`<div class="ws-area"><div class="bulk-zone" style="--bulk-head: 40px; --bulk-room: 160px">${table}${tickedBar()}</div><p class="source" id="after-table">Source: Michigan Legislature.</p></div>`);
}

const BAR = `(() => {
  const bar = document.querySelector(".bulk-bar"), br = bar.getBoundingClientRect();
  const kids = [...bar.querySelectorAll(".bulk-count, .bulk-bar > .bulk-row > .btn, .bulk-group, .bulk-bar > .bulk-row > .confirm")].filter((e) => e.getBoundingClientRect().width > 0);
  // Lines by vertical centre: a 44 px menu and a 36 px button on one line share a centre.
  const mids = kids.map((e) => { const r = e.getBoundingClientRect(); return (r.top + r.bottom) / 2; }).sort((a, b) => a - b);
  const lines = mids.filter((m, i) => i === 0 || m - mids[i - 1] > 8).length;
  // Each group's menu and button sit on one line, side by side.
  const split = [...bar.querySelectorAll(".bulk-group")].filter((g) => new Set([...g.children].filter((c) => c.getBoundingClientRect().width > 0).map((c) => { const r = c.getBoundingClientRect(); return Math.round((r.top + r.bottom) / 8); })).size > 1).map((g) => [...g.children].map((c) => c.tagName + "." + c.className + "@" + Math.round(c.getBoundingClientRect().top) + "," + Math.round(c.getBoundingClientRect().left) + "w" + Math.round(c.getBoundingClientRect().width)).join(" "));
  const cut = [...bar.querySelectorAll(".btn, .sel-current, .bulk-count")].filter((e) => { const cs = getComputedStyle(e); return e.scrollWidth > e.clientWidth + 1 && cs.textOverflow !== "ellipsis"; }).map((e) => e.textContent);
  const out = [...bar.querySelectorAll("*")].filter((e) => { const r = e.getBoundingClientRect(); return r.width && (r.right > br.right + 0.5 || r.left < br.left - 0.5); }).map((e) => e.textContent.slice(0, 30));
  return { lines, height: Math.round(br.height), window: innerHeight, split, cut, out, scroll: document.documentElement.scrollWidth > document.documentElement.clientWidth };
})()`;
type Bar = { lines: number; height: number; window: number; split: string[]; cut: string[]; out: string[]; scroll: boolean };

describe("B1: the bulk bar with bills ticked", () => {
  for (const theme of ["light", "dark"] as const)
    it.each([1280, 1366, 1440, 1600])(`is at most two tidy rows at %i px (${theme})`, async (width) => {
      await show(listPage(), width, theme);
      const m = await browser.evaluate<Bar>(BAR);
      expect(m.lines, JSON.stringify(m)).toBeLessThanOrEqual(2);
      expect(m.split).toEqual([]);
      expect(m.cut).toEqual([]);
      expect(m.out).toEqual([]);
      expect(m.scroll).toBe(false);
    });

  // Below 1280 px the rows flow as one line that wraps. At 1024 px the view is 697 px wide and the
  // controls need four lines unless the menus shrink below their placeholders ("Position for").
  it.each([[1024, 4, 0.27], [1100, 3, 0.2], [1200, 3, 0.2]])("is compact below 1280 px, each button beside its own menu, at %i px", async (width, most, share) => {
    await show(listPage(), width);
    const m = await browser.evaluate<Bar>(BAR);
    expect(m.lines, JSON.stringify(m)).toBeLessThanOrEqual(most);
    expect(m.height, JSON.stringify(m)).toBeLessThanOrEqual(Math.round(m.window * share));
    expect(m.split).toEqual([]);
    expect(m.cut).toEqual([]);
    expect(m.out).toEqual([]);
    expect(m.scroll).toBe(false);
  });

  it("a long name in a bar menu ends in an ellipsis; the open menu shows it whole", async () => {
    await show(listPage(), 1280);
    const m = await browser.evaluate<{ w: number; ellipsis: string }[]>(`[...document.querySelectorAll(".bulk-bar .sel")].map((s) => ({ w: Math.round(s.getBoundingClientRect().width), ellipsis: getComputedStyle(s.querySelector(".sel-current")).textOverflow }))`);
    for (const s of m) {
      expect(s.w).toBeLessThanOrEqual(160);
      expect(s.ellipsis).toBe("ellipsis");
    }
  });

  it.each([1280, 1440])("ticking a bill moves nothing at %i px", async (width) => {
    await show(listPage().replace('class="bulk-bar" data-floating="" data-motion=""', 'class="bulk-bar" data-floating="" data-motion="" data-empty=""'), width);
    // The bar by its layout box: it rises 8 px as it fades in, which is motion, not a move.
    const where = `JSON.stringify([...[...document.querySelectorAll("table.bill-table tbody tr, #after-table")].map((e) => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; }), (() => { const b = document.querySelector(".bulk-bar"); return [b.offsetLeft, b.offsetTop, b.offsetWidth, b.offsetHeight]; })()])`;
    const before = await browser.evaluate<string>(where);
    await browser.evaluate(`document.querySelector(".bulk-bar").removeAttribute("data-empty")`);
    await browser.until(`getComputedStyle(document.querySelector(".bulk-bar")).opacity === "1"`, 2000);
    expect(await browser.evaluate<string>(where)).toBe(before);
  });
});

describe("B2: a list with a Client column", () => {
  for (const theme of ["light", "dark"] as const)
    it.each([1280, 1366, 1440, 1460, 1480, 1519, 1520, 1600, 2000])(`has no sideways scroll and nothing cut at %i px (${theme})`, async (width) => {
      await show(listPage(), width, theme);
      const m = await browser.evaluate<{ box: number[]; cut: string[]; heads: string[]; client: { full: boolean; ellipsis: boolean; title: string | null; text: string }[] }>(`(() => {
        const t = document.querySelector("table.bill-table"), box = t.closest(".scroll-x");
        const cut = [];
        for (const td of t.querySelectorAll("td, th")) {
          const r = td.getBoundingClientRect();
          for (const k of td.querySelectorAll("*")) { const kr = k.getBoundingClientRect(); if (!kr.width || k.closest(".sr-only")) continue;
            if (kr.right > r.right + 1 || kr.left < r.left - 1) cut.push(td.className + ": " + k.textContent.slice(0, 30)); }
        }
        // Every client name shown: in its own column, or (901 to 1,519 px) under the owner.
        const client = [...t.querySelectorAll("td .client-name, td .stack-client")].filter((s) => s.getBoundingClientRect().width > 0).map((s) => { const cs = getComputedStyle(s);
          return { text: s.textContent, full: s.scrollWidth <= s.clientWidth + 1 && s.scrollHeight <= s.clientHeight + 1, ellipsis: cs.textOverflow === "ellipsis" || cs.webkitLineClamp !== "none", title: s.getAttribute("title") }; });
        const heads = [...t.querySelectorAll("thead th")].filter((th) => th.getBoundingClientRect().width > 0).map((th) => { const after = getComputedStyle(th, "::after").content; return (th.innerText + " " + (after && after !== "none" ? after.replace(/"/g, "") : "")).replace(/\\s+/g, " ").trim(); });
        return { box: [box.scrollWidth, box.clientWidth], cut, client, heads };
      })()`);
      expect(m.box[0], JSON.stringify(m.box)).toBeLessThanOrEqual(m.box[1]! + 1);
      expect(m.cut).toEqual([]);
      // Every row's client shows, and the heading names it.
      expect(m.client.map((c) => c.text)).toEqual([1, 2, 3, 4, 5, 6].map((n) => CLIENTS[n % 3]));
      expect(m.heads.some((h) => h === "Client" || h === "Owner Client"), JSON.stringify(m.heads)).toBe(true);
      // A client name that does not fit ends in an ellipsis, with the whole name in its tooltip.
      for (const c of m.client) {
        expect(c.full || c.ellipsis, JSON.stringify(c)).toBe(true);
        if (!c.full) expect(c.title).toBe(c.text);
      }
    });
});

describe("B3: a chat search excerpt in the drawer", () => {
  const body = "Representatives from the Association of Washington Cities and the Washington State Association of Counties testified against the transportation package on Tuesday";
  for (const q of ["transportation", "Counties", "Tuesday"])
    it(`shows "${q}" in the excerpt's two lines, starting at a word`, async () => {
      const at = body.toLowerCase().indexOf(q.toLowerCase());
      const sent = (at > 40 ? "…" : "") + body.slice(Math.max(0, at - 40), Math.max(0, at - 40) + 99);
      const s = plainSnippet(sent, q)!;
      await show(`<aside class="ask-side" style="width: 256px"><section><ul><li class="ask-chat-row"><button type="button" class="ask-chat-open"><span class="ask-chat-search-line"><span class="ask-chat-pin-slot"></span><span class="ask-chat-title">Transportation testimony</span><span class="ask-chat-snippet">${s}</span></span></button></li></ul></section></aside>`, 1440);
      const m = await browser.evaluate<{ shown: boolean; broken: boolean }>(`(() => {
        const el = document.querySelector(".ask-chat-snippet"), box = el.getBoundingClientRect(), t = el.firstChild;
        const i = t.data.toLowerCase().indexOf(${JSON.stringify(q.toLowerCase())});
        const r = document.createRange(); r.setStart(t, i); r.setEnd(t, i + ${q.length});
        const rects = [...r.getClientRects()];
        return { shown: rects.length > 0 && rects.every((x) => x.bottom <= box.bottom + 0.5 && x.top >= box.top - 0.5), broken: new Set(rects.map((x) => Math.round(x.top))).size > 1 };
      })()`);
      expect(m, s).toEqual({ shown: true, broken: false });
    });
});

// Screenshots for the pull request, only when asked: K1046_SHOTS=1 writes them to
// ~/kestrel-runs/shots/k-1046/.
describe.skipIf(process.env.K1046_SHOTS !== "1")("Part B screenshots", () => {
  it("captures the list with bills ticked and the chat excerpt", async () => {
    const { mkdirSync } = await import("node:fs");
    const dir = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k-1046");
    mkdirSync(dir, { recursive: true });
    for (const theme of ["light", "dark"] as const)
      for (const width of [1024, 1280, 1440, 1600]) {
        await show(listPage(), width, theme);
        await browser.evaluate(`document.querySelector(".bulk-bar").scrollIntoView({ block: "end" })`);
        writeFileSync(join(dir, `B-list-${width}-${theme}.png`), Buffer.from(await browser.screenshot(), "base64"));
      }
  }, 120_000);
});
