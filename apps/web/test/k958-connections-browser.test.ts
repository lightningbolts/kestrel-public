// K-958 (decision 0860): the connections page in a real browser, from a production build. The graph
// (or, on a phone, the list) is on the first screen; a question sets the filters and the address
// and moves nothing; the reader's own view wins; names cover no line and no other name; and the
// screenshots of a legislator and a bill at every width, in light and dark.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DASHBOARD_DB } from "./dashboards-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";
import { seedVotesMap, type Seeded } from "./k958-seed";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const url = (role: string) => `postgres://${role}:${role}@${host}:5432/${DASHBOARD_DB}`;
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "K-958");

// Keeps what the last frame drew: every link's stroke, every record's middle, and every text's box.
// A link is the only path of exactly two steps (a move, then one line or curve).
const RECORD = `(() => {
  const rec = (window.__k958 = { frames: 0, links: [], texts: [], arcs: [], pins: [] });
  window.__conn = rec;
  const orig = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (type, ...args) {
    const ctx = orig.call(this, type, ...args);
    if (type !== "2d" || !ctx || !this.classList.contains("conn-canvas")) return ctx;
    let path = [];
    let dash = [];
    const note = (name, a) => {
      if (name === "clearRect") { rec.frames++; rec.links = []; rec.texts = []; rec.arcs = []; rec.pins = []; }
      else if (name === "setLineDash") dash = a[0];
      else if (name === "beginPath") path = [];
      else if (["moveTo", "lineTo", "quadraticCurveTo", "arc", "rect", "closePath"].includes(name)) {
        path.push([name, ...a]);
        if (name === "arc") rec.arcs.push({ x: a[0], y: a[1], r: a[2] });
        // Only a pinned record's ring has this dash.
        if (name === "arc" && dash[0] === 2.5) rec.pins.push({ x: a[0], y: a[1] });
      } else if (name === "stroke" && path.length === 2 && path[0][0] === "moveTo" && path[1][0] !== "arc") {
        const [, x0, y0] = path[0];
        const [kind, ...p] = path[1];
        const at = (t) => kind === "lineTo" ? [x0 + (p[0] - x0) * t, y0 + (p[1] - y0) * t]
          : [(1-t)*(1-t)*x0 + 2*(1-t)*t*p[0] + t*t*p[2], (1-t)*(1-t)*y0 + 2*(1-t)*t*p[1] + t*t*p[3]];
        rec.links.push(Array.from({ length: 41 }, (_, i) => at(i / 40)));
      } else if (name === "fillText") {
        const w = ctx.measureText(a[0]).width;
        rec.texts.push({ text: a[0], left: a[1] - w / 2, right: a[1] + w / 2, top: a[2] - 6, bottom: a[2] + 6 });
      }
    };
    return new Proxy(ctx, {
      get(t, prop) {
        const v = t[prop];
        return typeof v === "function" ? (...a) => { note(prop, a); return v.apply(t, a); } : v;
      },
      set(t, prop, value) { t[prop] = value; return true; },
    });
  };
})();`;

type Box = { text: string; left: number; right: number; top: number; bottom: number };
type Frame = { frames: number; links: [number, number][][]; texts: Box[] };

let server: NextServer;
let browser: Browser;
let ids: Seeded;
const page = (kind: string, id: string, more = "") => `${server.base}/connections?kind=${kind}&id=${encodeURIComponent(id)}${more}`;

/** Opens a page at an exact screen size (the shared harness always opens at 812 high). */
async function open(address: string, width: number, height: number, theme: "light" | "dark" = "light") {
  await browser.open(address, { width, theme, reduceMotion: true });
  if (height !== 812) await browser.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 640 });
  await browser.until("document.querySelector('.conn-explorer')");
  await quiet();
}

/** Waits until the canvas has stopped drawing. */
async function quiet() {
  await browser.evaluate(`new Promise((done) => {
    let last = -1; let same = 0; const until = Date.now() + 8000;
    const look = () => {
      const now = window.__k958?.frames ?? 0;
      same = now === last ? same + 1 : 0;
      last = now;
      if (same >= 3 || Date.now() > until) done(true); else setTimeout(look, 60);
    };
    look();
  })`);
}

const rect = (selector: string) =>
  browser.evaluate<{ top: number; bottom: number; height: number; width: number }>(
    `(() => { const r = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect(); return { top: r.top, bottom: r.bottom, height: r.height, width: r.width }; })()`,
  );
const clickText = (selector: string, text: string) =>
  browser.evaluate(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((e) => e.textContent.trim() === ${JSON.stringify(text)}); if (!el) throw new Error("no " + ${JSON.stringify(text)}); el.click(); })()`);

async function shoot(name: string) {
  const size = await browser.evaluate<{ w: number; h: number }>("({ w: document.documentElement.clientWidth, h: Math.min(5000, document.documentElement.scrollHeight) })");
  const r = await browser.send<{ data: string }>("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y: 0, width: size.w, height: size.h, scale: 1 } });
  writeFileSync(join(SHOT_DIR, `${name}.png`), Buffer.from(r.data, "base64"));
}

beforeAll(async () => {
  mkdirSync(SHOT_DIR, { recursive: true });
  const c = new Client({ connectionString: url("kestrel") });
  await c.connect();
  try {
    ids = await seedVotesMap(c);
  } finally {
    await c.end();
  }
  server = await startNext(url("kestrel_web"), url("kestrel_billing"));
  browser = await launch();
  await browser.send("Page.addScriptToEvaluateOnNewDocument", { source: RECORD });
}, 900_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

describe("K-958 the graph is seen first", () => {
  it("shows at least half the graph, or a phone's first row, on the first screen", async () => {
    const seen: string[] = [];
    for (const [kind, id] of [["person", ids.person], ["bill", ids.bill], ["organization", ids.organization]] as const) {
      for (const [width, height] of [[1440, 900], [768, 1024]] as const) {
        await open(page(kind, id), width, height);
        const canvas = await rect("canvas.conn-canvas");
        seen.push(`${kind} ${width}x${height}: graph top ${Math.round(canvas.top)}, ${Math.round((100 * (height - canvas.top)) / canvas.height)}% on screen`);
        expect(canvas.top + canvas.height / 2, seen.at(-1)).toBeLessThanOrEqual(height);
      }
      await open(page(kind, id), 375, 812);
      expect(await browser.evaluate("getComputedStyle(document.querySelector('.conn-stage-row')).display")).toBe("none");
      const row = await rect(".conn-table tbody tr:not(.conn-group-row)");
      seen.push(`${kind} 375x812: first row ${Math.round(row.top)} to ${Math.round(row.bottom)}`);
      expect(row.bottom, seen.at(-1)).toBeLessThanOrEqual(812);
    }
    // The zoom buttons sit under the drawing, never over a name.
    await open(page("person", ids.person, "&view=web"), 320, 812);
    expect((await rect(".conn-stage .law-web-zoom")).top).toBeGreaterThanOrEqual((await rect("canvas.conn-canvas")).bottom);
    writeFileSync(join(SHOT_DIR, "positions.txt"), seen.join("\n") + "\n");
  }, 120_000);

  it("never scrolls sideways at 320 px, in any view", async () => {
    for (const [kind, id] of [["person", ids.person], ["bill", ids.bill], ["organization", ids.organization]] as const) {
      for (const view of ["", "&view=web", "&view=table"]) {
        await open(page(kind, id, view), 320, 812);
        expect(await browser.evaluate("document.documentElement.scrollWidth"), `${kind}${view}`).toBe(320);
      }
    }
  }, 60_000);
});

describe("K-958 asking a question", () => {
  it("sets the filters and the address, and moves nothing on the page", async () => {
    for (const [width, height] of [[1440, 900], [375, 812]] as const) {
      await open(page("person", ids.person), width, height);
      expect(await browser.evaluate("document.querySelector('.conn-ask[aria-current]').textContent")).toBe("Who votes like them?");
      await browser.evaluate("window.__same = true; window.scrollTo(0, 60)");
      const main = width > 640 ? "canvas.conn-canvas" : ".conn-table";
      const before = [await rect(".conn-ask-row"), await rect(main)];
      for (const [text, ask, words] of [
        ["Where did they break with their party?", "broke", "Broke with party: Nay on final passage"],
        ["What have they sponsored?", "sponsored", "Primary sponsor"],
        ["Everything", "all", "Votes together: 97% of 212 contested votes"],
        ["Who votes like them?", "votes", "Votes together: 97% of 212 contested votes"],
      ]) {
        await clickText(".conn-ask", text!);
        await browser.until(`new URL(location.href).searchParams.get("ask") === ${JSON.stringify(ask)}`);
        await quiet();
        // "Everything" spans pages, so its later rows are read from the record's own panel.
        expect(await browser.evaluate<string>("document.querySelector('.conn-explorer').textContent"), text).toContain(words);
        const after = [await rect(".conn-ask-row"), await rect(main)];
        expect(after.map((r) => r.top), text).toEqual(before.map((r) => r.top));
        expect(await browser.evaluate("window.scrollY")).toBe(60);
      }
      expect(await browser.evaluate("window.__same")).toBe(true);
    }
  }, 60_000);

  it("opens a busy bill on one question when none is asked, and says what that leaves out", async () => {
    const asked = "document.querySelector('.conn-ask[aria-current]').textContent";
    const shown = async () => Number(/(\d+) connections/.exec(await browser.evaluate<string>("document.querySelector('.conn-table').textContent"))![1]);
    await open(page("bill", ids.bill), 1440, 900);
    expect(await browser.evaluate(asked)).toBe("Who is working on it?");
    const first = await shown();
    expect(await browser.evaluate<string>("document.querySelector('.conn-under').textContent")).toMatch(/Votes \(\d+ /);
    await open(page("bill", ids.bill, "&ask=all"), 1440, 900);
    expect(await browser.evaluate(asked)).toBe("Everything");
    expect(await shown()).toBeGreaterThan(first);
  }, 60_000);

  it("shows every row of a table page, and its page buttons stay where they were clicked (K-1012)", async () => {
    for (const [width, height] of [[1440, 900], [375, 812]] as const) {
      await open(page("bill", ids.bill, "&ask=all&view=table"), width, height);
      const box = await browser.evaluate<[number, number]>("(({clientHeight: a, scrollHeight: b}) => [a, b])(document.querySelector('.conn-table-wrap'))");
      expect(box[0], `${width}`).toBe(box[1]);
      await browser.evaluate("document.querySelector('.conn-pager').scrollIntoView({ block: 'center' })");
      await quiet();
      const at = (await rect(".conn-pager")).top;
      const pages = Number(/of (\d+)/.exec(await browser.evaluate<string>("document.querySelector('.conn-pager').textContent"))![1]);
      expect(pages).toBeGreaterThan(1);
      for (const step of [...Array(pages - 1).fill("Next"), ...Array(pages - 1).fill("Previous")]) {
        await clickText(".conn-pager button", step);
        await quiet();
        expect(Math.abs((await rect(".conn-pager")).top - at), `${width} ${step}`).toBeLessThanOrEqual(1);
      }
    }
  }, 60_000);

  it("works from the keyboard, and its address opens the same question", async () => {
    await open(page("bill", ids.bill, "&ask=crossed"), 1440, 900);
    expect(await browser.evaluate("document.querySelector('.conn-ask[aria-current]').textContent")).toBe("Who crossed party lines?");
    const table = await browser.evaluate<string>("document.querySelector('.conn-table').textContent");
    expect(table).toContain("10 connections");
    expect(await browser.evaluate("document.querySelector('.conn-votes-note').textContent")).toContain(
      "11 legislators voted against their party on House passage, March 3, 2026, but Kestrel has not matched 1 of those names to a legislator's page.",
    );
    expect(await browser.evaluate("[...document.querySelectorAll('.conn-votes-note a')].map((a) => a.textContent).join()")).toBe("How every member voted on House passage, March 3, 2026");
    await browser.evaluate("[...document.querySelectorAll('.conn-ask')].at(-1).focus()");
    await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" });
    await browser.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
    await browser.until(`new URL(location.href).searchParams.get("ask") === "all"`);
  }, 60_000);

  it("keeps the reader's own view on a phone, in the address and after a reload", async () => {
    await open(page("person", ids.person), 375, 812);
    await clickText(".conn-view button", "Web");
    await browser.until("document.querySelector('canvas.conn-canvas')?.getBoundingClientRect().height > 300");
    await quiet();
    const link = await browser.evaluate<string>("location.href");
    expect(link).toContain("view=web");
    await open(link, 375, 812);
    expect((await rect("canvas.conn-canvas")).height).toBeGreaterThan(300);
    expect(await browser.evaluate("window.__k958.texts.length")).toBeGreaterThan(4);
  }, 60_000);

  it("says plainly that a legislator has no votes, and offers no votes question", async () => {
    await open(page("person", ids.silent), 1440, 900);
    const text = await browser.evaluate<string>("document.querySelector('.conn-explorer').innerText");
    expect(text).toContain("Kestrel has counted no roll call vote by this legislator. No floor roll call is stored for the Cascadia Senate.");
    expect(text).not.toContain("Who votes like them?");
    for (const width of [1440, 375]) {
      await open(page("person", ids.silent, "&view=web"), width, 900);
      // The message stands clear of the record and its name.
      const clear = await browser.evaluate<{ message: number; lowest: number; bottom: number; end: number }>(`(() => {
        const stage = document.querySelector(".conn-canvas").getBoundingClientRect();
        const box = document.querySelector(".conn-empty").getBoundingClientRect();
        const drawn = [...window.__k958.texts.map((t) => t.bottom), ...window.__k958.arcs.map((a) => a.y + a.r)];
        return { message: box.top - stage.top, lowest: Math.max(...drawn), bottom: box.bottom, end: stage.bottom };
      })()`);
      expect(clear.lowest, `${width} px`).toBeGreaterThan(0);
      expect(clear.message, `${width} px`).toBeGreaterThan(clear.lowest);
      expect(clear.bottom, `${width} px`).toBeLessThanOrEqual(clear.end);
      await shoot(`silent-${width}-light`);
    }
  }, 30_000);

  it("traces a legislator to a bill by their own vote", async () => {
    await open(`${server.base}/connections?fromKind=person&fromId=${ids.person}&toKind=bill&toId=${ids.bill}`, 1440, 900);
    expect(await browser.evaluate("document.querySelector('.conn-path').textContent")).toContain("Voted Nay on House passage, March 3, 2026");
    await shoot("path-web-1440-light");
  }, 30_000);
});

describe("K-958 pinned records", () => {
  type Point = { x: number; y: number };
  const zoom = async () => Number.parseFloat(await browser.evaluate<string>("[...document.querySelectorAll('.law-web-zoom span')].map((e) => e.textContent).find((t) => /^\\d+%$/.test(t.trim()))")) / 100;

  it("keep their place when a question or a filter takes them away and brings them back", async () => {
    await open(page("person", ids.person, "&ask=votes&view=web"), 1440, 900);
    const box = await browser.evaluate<{ x: number; y: number; w: number; h: number }>("(() => { const r = document.querySelector('canvas.conn-canvas').getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: Math.min(r.height, innerHeight - r.top) }; })()");
    const mouse = (type: string, p: Point, buttons: number) =>
      browser.send("Input.dispatchMouseEvent", { type, x: box.x + p.x, y: box.y + p.y, button: buttons || type === "mouseReleased" ? "left" : "none", buttons, clickCount: type === "mouseMoved" ? 0 : 1 });
    // The center has rings around it; any other record is one lone circle.
    const others = async () => {
      const arcs = await browser.evaluate<Point[]>("window.__k958.arcs");
      return arcs.filter((a) => arcs.filter((b) => Math.hypot(a.x - b.x, a.y - b.y) < 1).length === 1 && a.x > 0 && a.x < box.w && a.y > 0 && a.y < box.h);
    };
    const k = await zoom();
    // Two records dragged to opposite corners: places no layout would give them.
    const corners: Point[] = [{ x: 40, y: 40 }, { x: box.w - 40, y: box.h - 40 }];
    for (const to of corners) {
      const from = (await others()).find((p) => corners.every((c) => Math.hypot(p.x - c.x, p.y - c.y) > 60))!;
      await mouse("mouseMoved", from, 0);
      await mouse("mousePressed", from, 1);
      await mouse("mouseMoved", { x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 }, 1);
      await mouse("mouseMoved", to, 1);
      await mouse("mouseReleased", to, 0);
      await quiet();
    }
    expect(await zoom()).toBe(k);
    const apart = { x: (corners[1]!.x - corners[0]!.x) / k, y: (corners[1]!.y - corners[0]!.y) / k };
    const held = async (when: string) => {
      const pins = (await browser.evaluate<Point[]>("window.__k958.pins")).sort((a, b) => a.x - b.x);
      expect(pins, when).toHaveLength(2);
      const now = await zoom();
      // The readout is a whole percent, so allow for its rounding.
      expect(Math.abs((pins[1]!.x - pins[0]!.x) / now / apart.x - 1), when).toBeLessThan(0.04);
      expect(Math.abs((pins[1]!.y - pins[0]!.y) / now / apart.y - 1), when).toBeLessThan(0.04);
    };
    await clickText(".conn-ask", "What have they sponsored?");
    await quiet();
    expect(await browser.evaluate("window.__k958.pins.length")).toBe(0);
    await clickText(".conn-ask", "Who votes like them?");
    await quiet();
    await held("after another question");
    for (const pressed of ["false", "true"]) {
      await browser.evaluate("[...document.querySelectorAll('.conn-chip')].find((e) => e.textContent.includes('Votes')).click()");
      await browser.until(`[...document.querySelectorAll('.conn-chip')].find((e) => e.textContent.includes('Votes')).getAttribute('aria-pressed') === '${pressed}'`);
      await quiet();
    }
    await held("after the filter went off and on");
  }, 60_000);
});

describe("K-958 names on the graph", () => {
  it("never cover a line or another name in the first view of any kind", async () => {
    const report: string[] = [];
    const problems: string[] = [];
    const kinds = ["person", "bill", "organization", "lobbyist", "rulemaking", "section", "agency", "statute", "committee"] as const;
    for (const [width, height] of [[1440, 900], [768, 1024], [375, 812], [320, 812]] as const) {
      for (const kind of kinds) {
        const at = `${kind} ${width}`;
        await open(page(kind === "rulemaking" || kind === "section" ? "rule" : kind, ids[kind], "&view=web"), width, height);
        const f = await browser.evaluate<Frame>("({ frames: window.__k958.frames, links: window.__k958.links, texts: window.__k958.texts })");
        const size = await rect("canvas.conn-canvas");
        expect(f.links.length, at).toBeGreaterThan(0);
        for (const [i, a] of f.texts.entries()) {
          if (a.left < 0 || a.right > size.width || a.top < 0 || a.bottom > size.height) problems.push(`${at}: "${a.text}" leaves the canvas`);
          if (f.links.some((l) => l.some(([x, y]) => x > a.left && x < a.right && y > a.top && y < a.bottom))) problems.push(`${at}: "${a.text}" covers a line`);
          for (const b of f.texts.slice(i + 1)) {
            if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom) problems.push(`${at}: "${a.text}" covers "${b.text}"`);
          }
        }
        report.push(`${at}: ${f.links.length} lines, ${f.texts.length} texts`);
        if (width !== 768 && kind !== "person" && kind !== "bill") await shoot(`${kind}-web-${width}-light`);
      }
    }
    writeFileSync(join(SHOT_DIR, "labels.txt"), [...report, ...problems].join("\n") + "\n");
    expect(problems).toEqual([]);
  }, 180_000);
});

describe("K-958 screenshots", () => {
  it("captures a legislator and a bill in every view, width, and theme", async () => {
    for (const theme of ["light", "dark"] as const) {
      for (const [width, height] of [[1440, 900], [768, 1024], [375, 812], [320, 812]] as const) {
        for (const kind of ["person", "bill"] as const) {
          for (const view of ["web", "tree", "table"]) {
            await open(page(kind, ids[kind], `&view=${view}`), width, height, theme);
            await shoot(`${kind}-${view}-${width}-${theme}`);
          }
        }
      }
    }
  }, 240_000);
});
