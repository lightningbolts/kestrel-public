// K-465 (decision 0518): one spacing system in the workspace. On 2026-12-04 the owner found Recently
// viewed's two segmented groups stacked with no gap and the second stretched across the row, its
// Find button far from the field and Clear history wrapped under it touching the field, and a client
// page whose empty line touched the New list form, whose field, menu, and button ran together, and
// whose Share and Export sat low beside the title. Headless Chrome (k433-chrome.ts) lays out the same
// markup the pages render, styled by the site's whole stylesheet, at 375 and 1,280 px, and measures
// the gaps. The source checks keep the pages on the shared classes the measurements cover.
import { readFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";

const root = join(__dirname, "..");
const read = (f: string) => readFileSync(join(root, f), "utf8");

const seg = (label: string, items: string[]) =>
  `<nav class="seg" aria-label="${label}">${items.map((t, i) => `<a href="#"${i === 0 ? ' aria-current="page"' : ""}>${t}</a>`).join("")}</nav>`;

// The markup of Recently viewed's toolbar and a client's empty folder (history/page.tsx,
// clients/[id]/page.tsx, NewListForm, MenuSelect's closed button), and a workspace page head.
const body = `
<div class="ws"><nav class="tree" aria-label="Folders"></nav><div class="view"><main class="page">
  <div class="head"><div><h1>Test client A</h1><div class="meta">0 bills. <a href="#">Fiscal roll-up</a></div></div>
    <div class="actions"><a class="btn" href="#">Share</a><a class="btn" href="#">Export</a></div></div>
  <div class="ws-area">
    <div class="folder-tools" id="tools">
      <div class="folder-tools-row" id="row1">
        ${seg("Whose views", ["Yours", "Team"])}
        ${seg("Show", ["All", "Changed since your last view", "Tracked", "Not tracked"])}
      </div>
      <div class="folder-tools-row" id="row2">
        <form class="menu-form vh-search" role="search">
          <label class="sr-only" for="q">Find a bill</label>
          <input id="q" type="search" name="q" placeholder="Bill number or title">
          <button class="btn" id="find" type="submit">Find</button>
        </form>
        <details class="vh-clear"><summary class="btn" id="clear">Clear history</summary></details>
      </div>
    </div>
    <p class="empty box" id="empty">No bills for this client yet. Add bills to one of the client's lists.</p>
    <form class="form-row" id="newlist">
      <input type="hidden" name="$ACTION_ID_x" value="">
      <label for="n">New list</label>
      <input id="n" type="text" name="name" placeholder="List name">
      <div class="sel sel-static"><span class="sel-sizer"><span>Test client A</span></span><button type="button">Test client A</button></div>
      <button class="btn" id="create" type="submit">Create list</button>
    </form>
  </div>
</main></div></div>`;

// The workspace bar and three dashboard panels (InsightPanelSection, InsightTeam's trend chart, the
// Pipeline table) as the pages render them, for the 2026-12-04 second report: on a phone the bar's
// Search was an oval, a short panel note sat squeezed beside its title, and wide tables ran off the
// right edge mid-gutter; on every width the trend chart sat in a filled card with no padding, its
// bars and legend touching the card's edge.
const dash = `
<header class="ws-bar"><button class="btn small tree-open" type="button">Workspace</button><a class="ws-bar-brand" href="#">Kestrel</a>
  <button type="button" class="btn search-btn" id="search"><svg aria-hidden="true" viewBox="0 0 16 16" width="14" height="14"><circle cx="7" cy="7" r="5" fill="none" stroke="currentColor"></circle></svg><span>Search</span><kbd aria-hidden="true">/</kbd></button>
  <div class="bell"><button class="bell-button" type="button" id="bell" aria-label="Alerts"><svg aria-hidden="true" viewBox="0 0 16 16" width="16" height="16"></svg></button></div>
  <a href="#">Public site</a><a href="#">Account</a><form><button class="btn link" type="submit">Sign out</button></form></header>
<div class="ws"><nav class="tree" aria-label="Folders"></nav><div class="view"><main class="page">
  <div class="ws-area ws-insights">
    <section class="section panel" data-panel="trend" id="trend">
      <div class="section-head k-head"><h2>Pipeline over time</h2><span class="note">Tracked bills by stage, one count a day</span></div>
      <figure class="chart box pad" id="chart"><ol class="trend-cols" aria-hidden="true">${'<li class="trend-col"><span class="trend-seg" style="height:40%"></span></li>'.repeat(6)}</ol>
        <figcaption><ul class="legend" data-trend-legend=""><li>Introduced or in committee <a class="fig" href="#">11</a></li></ul></figcaption></figure>
    </section>
    <section class="section panel" data-panel="pipeline" id="pipeline">
      <div class="section-head k-head" id="pipe-head"><h2 id="pipe-h2">Pipeline</h2><span class="note" id="pipe-note">Bills by stage and position today</span></div>
      <div class="box scroll-x" id="pipe-scroll"><table class="t stack"><thead><tr><th scope="col">Stage</th>${["Support", "Concerns", "Oppose", "Monitor"].map((p) => `<th scope="col" class="num">${p}</th>`).join("")}<th scope="col" class="num">Moved forward this week</th></tr></thead>
        <tbody>${["Introduced", "Passed origin chamber"].map((st) => `<tr><td data-label="">${st}</td>${["Support", "Concerns", "Oppose", "Monitor"].map((p) => `<td class="num" data-label="${p}"><a class="fig" href="#">4</a></td>`).join("")}<td class="num" data-label="Moved forward this week">0</td></tr>`).join("")}</tbody></table></div>
    </section>
    <section class="section panel"><div class="section-head"><h2>Team this week</h2></div>
      <div class="box scroll-x" id="wide"><table class="t"><thead><tr><th>Member</th><th class="num">Positions set</th><th class="num">Notes</th><th class="num">Contacts logged</th><th class="num">Hearings attended</th><th class="num">Drafts written</th></tr></thead>
        <tbody><tr><td>someone@firm.test <span class="note">Owner</span></td><td class="num">30</td><td class="num">0</td><td class="num">0</td><td class="num">0</td><td class="num">0</td></tr></tbody></table></div>
    </section>
  </div>
</main></div></div>`;

const html = `<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width"><style>${siteCss()}</style></head><body>${body}</body></html>`;

const dashHtml = `<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width"><style>${siteCss()}</style></head><body>${dash}</body></html>`;

let http: Server | null = null;
let browser: Browser | null = null;
let url = "";

beforeAll(async () => {
  http = createServer((_req, res) => {
    res.setHeader("content-type", "text/html; charset=utf-8");
    res.end(_req.url === "/dash" ? dashHtml : html);
  });
  await new Promise<void>((r) => http!.listen(0, "127.0.0.1", r));
  url = `http://127.0.0.1:${(http.address() as { port: number }).port}/`;
  browser = await launch();
}, 60_000);

afterAll(() => {
  browser?.close();
  http?.close();
});

type Box = { left: number; right: number; top: number; bottom: number; width: number; height: number };
const boxes = (sels: string[]) =>
  browser!.evaluate<Record<string, Box>>(`(() => {
    const out = {};
    for (const s of ${JSON.stringify(sels)}) { const r = document.querySelector(s).getBoundingClientRect(); out[s] = { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height }; }
    return out;
  })()`);

describe("a workspace toolbar (Recently viewed)", () => {
  it("at 1,280 px: the groups sit side by side, each as wide as its labels, and Find is 8 px after the field", async () => {
    await browser!.open(url, { width: 1280 });
    const b = await boxes(["#row1 > nav", "#row1 > nav:nth-child(2)", "#q", "#find", "#clear", "#row2"]);
    const team = b["#row1 > nav"]!;
    const show = b["#row1 > nav:nth-child(2)"]!;
    // One row, 24 px apart.
    expect(Math.abs(show.top - team.top)).toBeLessThan(2);
    expect(Math.round(show.left - team.right)).toBe(24);
    // No segment carries more than its padding around its label: the group is not stretched.
    const slack = await browser!.evaluate<number>(`Math.max(...[...document.querySelectorAll("#row1 > nav:nth-child(2) a")].map((a) => {
      const r = document.createRange(); r.selectNodeContents(a); return a.getBoundingClientRect().width - r.getBoundingClientRect().width;
    }))`);
    expect(slack).toBeLessThanOrEqual(30);
    // The search row is 16 px under the segments; Find is a field row's 8 px after the field, and
    // Clear history the toolbar's 24 px after Find, on the same line.
    expect(Math.round(b["#row2"]!.top - Math.max(team.bottom, show.bottom))).toBe(16);
    expect(Math.round(b["#find"]!.left - b["#q"]!.right)).toBe(8);
    expect(Math.round(b["#clear"]!.left - b["#find"]!.right)).toBe(24);
    expect(Math.abs(b["#clear"]!.top - b["#find"]!.top)).toBeLessThan(2);
  });

  it("at 375 px: the groups stack 16 px apart, and Find stays on the field's line", async () => {
    await browser!.open(url, { width: 375 });
    const b = await boxes(["#row1 > nav", "#row1 > nav:nth-child(2)", "#q", "#find", "#clear"]);
    expect(Math.round(b["#row1 > nav:nth-child(2)"]!.top - b["#row1 > nav"]!.bottom)).toBe(16);
    expect(Math.abs(b["#find"]!.top - b["#q"]!.top)).toBeLessThan(2);
    expect(Math.round(b["#find"]!.left - b["#q"]!.right)).toBe(8);
    expect(Math.round(b["#clear"]!.top - b["#q"]!.bottom)).toBe(16);
  });
});

describe("an empty folder's line and its New list form", () => {
  for (const width of [375, 1280]) {
    it(`at ${width} px: the form starts 24 px under the empty line, and no two controls touch`, async () => {
      await browser!.open(url, { width });
      const b = await boxes(["#empty", "#newlist", "#n", "#newlist .sel", "#create"]);
      expect(Math.round(b["#newlist"]!.top - b["#empty"]!.bottom)).toBe(24);
      const ctl = [b["#n"]!, b["#newlist .sel"]!, b["#create"]!];
      for (let i = 1; i < ctl.length; i++) {
        const [p, c] = [ctl[i - 1]!, ctl[i]!];
        const sameLine = Math.abs(p.top - c.top) < 2;
        const gap = sameLine ? c.left - p.right : c.top - p.bottom;
        expect(Math.round(gap)).toBe(8);
      }
    });
  }
});

describe("a workspace page head", () => {
  it("at 1,280 px centres Share and Export on the title block", async () => {
    await browser!.open(url, { width: 1280 });
    const b = await boxes([".head > div:first-child", ".head .actions"]);
    const text = b[".head > div:first-child"]!;
    const actions = b[".head .actions"]!;
    expect(Math.abs((text.top + text.bottom) / 2 - (actions.top + actions.bottom) / 2)).toBeLessThan(1);
  });
});

describe("the pages use the shared patterns", () => {
  it("Recently viewed puts each toolbar line in a folder-tools-row", () => {
    expect(read("app/w/[ws]/history/page.tsx").match(/className="folder-tools-row"/g)).toHaveLength(2);
  });

  it("a client's empty folder lays out New list as a form row; the tree keeps its own stack", () => {
    expect(read("app/w/[ws]/clients/[id]/page.tsx")).toMatch(/inputId="client-new-list"\s+className="form-row"/);
    expect(read("components/NewListForm.tsx")).toContain("className={className}");
  });

  it("the shared rules space with the scale's tokens", () => {
    const g = read("app/globals.css");
    for (const [n, px] of [[1, 4], [2, 8], [3, 12], [4, 16], [5, 24], [6, 32]]) expect(g).toContain(`--space-${n}: ${px}px;`);
    const ws = read("app/styles/workspace.css");
    expect(ws).toMatch(/\n\.folder-tools \{[^}]*gap: var\(--space-4\) var\(--space-5\)/);
    expect(ws).toMatch(/\n\.folder-tools-row \{[^}]*gap: var\(--space-4\) var\(--space-5\)/);
    expect(ws).toMatch(/\n\.folder-tools \.menu-form\[role="search"\] \{[^}]*gap: var\(--space-2\)/);
    expect(ws).toMatch(/\n\.ws-area \.empty \+ :is\(form[^)]*\) \{ margin-top: var\(--space-5\); \}/);
    expect(read("app/styles/controls.css")).toMatch(/\n\.form-row \{[^}]*gap: var\(--space-2\)/);
  });
});

describe("the dashboard (second report, 2026-12-04)", () => {
  for (const width of [375, 1280]) {
    it(`at ${width} px: the trend chart is never a filled card with no padding`, async () => {
      await browser!.open(url + "dash", { width });
      const c = await browser!.evaluate<{ bg: string; pad: number }>(`(() => {
        const s = getComputedStyle(document.querySelector("#chart"));
        return { bg: s.backgroundColor, pad: parseFloat(s.paddingLeft) };
      })()`);
      const filled = !/rgba\(0, 0, 0, 0\)|transparent/.test(c.bg);
      // A chart stays flat (decision 0454); a filled box would need its padding.
      expect(filled).toBe(false);
      // And no filled box in the workspace area has its content on its edge.
      const touching = await browser!.evaluate<string[]>(`[...document.querySelectorAll(".ws-area .box")].filter((el) => {
        const s = getComputedStyle(el);
        const filled = !/rgba\\(0, 0, 0, 0\\)|transparent/.test(s.backgroundColor);
        return filled && parseFloat(s.paddingLeft) === 0 && el.textContent.trim() !== "";
      }).map((el) => el.id || el.className)`);
      expect(touching).toEqual([]);
    });
  }

  it("at 375 px: Search in the bar is a round 44 px target like the bell, not an oval", async () => {
    await browser!.open(url + "dash", { width: 375 });
    const b = await boxes(["#search", "#bell"]);
    expect(Math.round(b["#search"]!.width)).toBe(44);
    expect(Math.round(b["#search"]!.height)).toBe(44);
    expect(Math.round(b["#bell"]!.height)).toBe(44);
  });

  it("at 375 px: a panel's note sits under its title, and no table runs off the screen", async () => {
    await browser!.open(url + "dash", { width: 375 });
    const b = await boxes(["#pipe-h2", "#pipe-note"]);
    expect(b["#pipe-note"]!.top).toBeGreaterThanOrEqual(b["#pipe-h2"]!.bottom - 1);
    expect(Math.round(b["#pipe-note"]!.left)).toBe(Math.round(b["#pipe-h2"]!.left));
    // The stacked Pipeline needs no sideways scroll; the page itself never scrolls sideways.
    const o = await browser!.evaluate<{ pipe: number; doc: number; wideLeft: number; wideRight: number }>(`(() => {
      const p = document.querySelector("#pipe-scroll"), w = document.querySelector("#wide").getBoundingClientRect();
      return { pipe: p.scrollWidth - p.clientWidth, doc: document.documentElement.scrollWidth - innerWidth, wideLeft: w.left, wideRight: w.right };
    })()`);
    expect(o.pipe).toBe(0);
    expect(o.doc).toBe(0);
    // A table still too wide scrolls from screen edge to screen edge, not cut inside the gutter.
    expect(Math.round(o.wideLeft)).toBe(0);
    expect(Math.round(o.wideRight)).toBe(375);
  });

  it("the dashboard's bill and count tables stack at phone width", () => {
    const page = read("app/w/[ws]/insights/page.tsx");
    expect(page.match(/<table className="t stack"/g)?.length).toBeGreaterThanOrEqual(2);
    expect(read("components/InsightVotes.tsx")).toContain('<table className="t stack" data-votes="">');
    expect(read("components/InsightVotes.tsx")).toContain('<table className="t stack" data-sponsors="">');
    expect(read("components/InsightMovers.tsx")).toContain('<table className="t stack" data-movers="">');
    expect(read("components/InsightTeam.tsx")).toMatch(/<table className="t stack">\s*<caption className="sr-only">Tracked bills by stage group/);
    expect(read("app/w/[ws]/reports/(index)/page.tsx")).toContain('<table className="t stack">');
    expect(read("app/w/[ws]/insights/bills/page.tsx")).toContain('<table className="t stack">');
  });
});
