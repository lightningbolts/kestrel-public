// K-889 (decision 0790): the connections explorer's interaction model and graph lifecycle, read from
// a real browser (the K-433 harness) against a production build, and its requested screenshots.
//
// Round 2 replaced the jsdom + @testing-library mounted test with this harness so the interaction
// cases keep running without those dependencies:
//   - Table → Web keeps wheel zoom and canvas sizing (the wheel listener and ResizeObserver re-bind
//     to the fresh canvas after the remount).
//   - Dragging a node pins it (the inspector grows an Unpin button).
//   - A double-click on the centre navigates to the centre's page.
//   - A stale expansion is discarded after the centre changes (the first /api/connections request is
//     held via CDP Fetch interception and fulfilled with a sentinel, which must not merge).
//   - Disabling a filter removes its orphaned nodes from render and simulation.
//
// Node positions are recovered by recording the canvas's arc/fillText calls in a pre-navigation
// script, the same way the old test read them from a stubbed 2D context; this keeps the pointer
// dispatch deterministic without re-deriving the force layout in the test.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DASHBOARD_DB } from "./dashboards-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const WEB = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;
const BILLING = `postgres://kestrel_billing:kestrel_billing@${host}:5432/${DASHBOARD_DB}`;
const ADMIN = `postgres://kestrel:kestrel@${host}:5432/${DASHBOARD_DB}`;

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

// Injected before every page: records each 2D arc and fillText so a test can recover a node's
// screen position from the frame the renderer actually drew, while still drawing for real.
const RECORD_SCRIPT = `(() => {
  window.__conn = { arcs: [], texts: [] };
  const orig = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (type, ...args) {
    const ctx = orig.call(this, type, ...args);
    if (type !== "2d" || !ctx || typeof ctx.arc !== "function") return ctx;
    const rec = window.__conn;
    return new Proxy(ctx, {
      get(t, prop) {
        if (prop === "arc") {
          return (x, y, r, ...rest) => { rec.arcs.push({ x, y, r }); return t.arc(x, y, r, ...rest); };
        }
        if (prop === "fillText") {
          return (text, x, y, ...rest) => { rec.texts.push({ text, x, y }); return t.fillText(text, x, y, ...rest); };
        }
        const v = t[prop];
        return typeof v === "function" ? v.bind(t) : v;
      },
      set(t, prop, value) { t[prop] = value; return true; },
    });
  };
})();`;

let server: NextServer | null = null;
let browser: Browser | null = null;
let base = "";
let billId = "";
let billPath = "";
let companionId = "";
let companionIdentifier = "";
let personId = "";
let personName = "";

const b = () => browser!;

async function waitFor(pred: () => boolean, ms = 15_000): Promise<void> {
  const deadline = Date.now() + ms;
  while (!pred()) {
    if (Date.now() > deadline) throw new Error("waitFor timed out");
    await wait(50);
  }
}

/** Waits until the centre node's arc has been drawn and its position is stable. */
async function settle(): Promise<void> {
  await b().until(`document.querySelector('canvas.conn-canvas') && (window.__conn?.arcs?.length ?? 0) > 0`, 20_000);
  await b().until(
    `(() => {
      const arcs = window.__conn?.arcs ?? [];
      if (!arcs.length) return false;
      const best = arcs.reduce((a, c) => (a && a.r > c.r ? a : c), null);
      const key = JSON.stringify([Math.round(best.x), Math.round(best.y), Math.round(best.r)]);
      if (window.__arcKey === key) return true;
      window.__arcKey = key;
      return false;
    })()`,
    20_000,
  );
}

async function canvasRect(): Promise<{ left: number; top: number; width: number; height: number }> {
  return b().evaluate(`(() => {
    const el = document.querySelector('canvas.conn-canvas');
    // The canvas can start below the fold (K-892's two-row toolbar); scroll it in as a user would.
    el.scrollIntoView({ block: 'center', behavior: 'instant' });
    const r = el.getBoundingClientRect();
    return { left: r.left, top: r.top, width: r.width, height: r.height };
  })()`);
}

/** The centre node's screen position (its ring is the largest arc the renderer draws). */
async function centerPos(): Promise<{ x: number; y: number }> {
  const p = await b().evaluate<{ x: number; y: number } | null>(`(() => {
    const arcs = window.__conn?.arcs ?? [];
    const best = arcs.reduce((a, c) => (a && a.r > c.r ? a : c), null);
    return best ? { x: best.x, y: best.y } : null;
  })()`);
  if (!p) throw new Error("no canvas arcs recorded");
  return p;
}

/** The screen position of a node's label (label y = node y + r + 11). */
async function labelPos(label: string): Promise<{ x: number; y: number }> {
  const p = await b().evaluate<{ x: number; y: number } | null>(`(() => {
    const texts = window.__conn?.texts ?? [];
    for (let i = texts.length - 1; i >= 0; i--) {
      const t = texts[i];
      if (t.text === ${JSON.stringify(label)} || t.text.startsWith(${JSON.stringify(label)})) return { x: t.x, y: t.y };
    }
    return null;
  })()`);
  if (!p) throw new Error(`label not drawn: ${label}`);
  return p;
}

async function hasLabel(label: string): Promise<boolean> {
  return b().evaluate<boolean>(
    `(window.__conn?.texts ?? []).some((t) => t.text === ${JSON.stringify(label)} || t.text.startsWith(${JSON.stringify(label)}))`,
  );
}

function viewport(rect: { left: number; top: number }, x: number, y: number): { x: number; y: number } {
  return { x: rect.left + x, y: rect.top + y };
}

async function press(x: number, y: number, clickCount = 1): Promise<void> {
  await b().send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", buttons: 1, clickCount, pointerType: "mouse" });
}
async function release(x: number, y: number, clickCount = 1): Promise<void> {
  await b().send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", buttons: 0, clickCount, pointerType: "mouse" });
}
async function move(x: number, y: number): Promise<void> {
  await b().send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "left", buttons: 1, pointerType: "mouse" });
}
async function clickAt(x: number, y: number): Promise<void> {
  await press(x, y);
  await release(x, y);
}
async function doubleClickAt(x: number, y: number): Promise<void> {
  await press(x, y, 1);
  await release(x, y, 1);
  await press(x, y, 2);
  await release(x, y, 2);
}
async function drag(from: { x: number; y: number }, to: { x: number; y: number }): Promise<void> {
  await press(from.x, from.y);
  await move(to.x, to.y);
  await release(to.x, to.y);
}
async function wheelAt(x: number, y: number, deltaY: number): Promise<void> {
  await b().send("Input.dispatchMouseEvent", { type: "mouseWheel", x, y, deltaX: 0, deltaY });
}
// A button's visible label: a toggle renders both labels in one cell and shows one, and a filter
// chip adds a swatch, a count and a check around its label (K-892).
const LABEL = `((el) => (el.querySelector('.conn-toggle-item[data-visible]') ?? el.querySelector('.conn-chip-label') ?? el).textContent.trim())`;

async function clickButton(text: string): Promise<void> {
  await b().evaluate(`(() => {
    const btn = [...document.querySelectorAll('button')].find((el) => ${LABEL}(el) === ${JSON.stringify(text)});
    if (!btn) throw new Error('button not found: ' + ${JSON.stringify(text)});
    btn.click();
  })()`);
}

const BILL_URL = () => `/connections?kind=bill&id=${billId}`;

beforeAll(async () => {
  // Give the seeded bill a companion so the filter test can remove the orphaned sponsor while a
  // bill neighbour stays, and so there is a second bill node to click for the expansion test.
  const c = new Client({ connectionString: ADMIN });
  await c.connect();
  try {
    const bills = await c.query<{ id: string; identifier: string; path: string }>(
      `select b.id, b.identifier,
              '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(replace(b.identifier, ' ', '-')) as path
         from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id join core.sessions s on s.id = b.session_id
        where b.identifier in ('HB 1001', 'HB 1002')
        order by b.identifier`,
    );
    const hb1001 = bills.rows.find((r) => r.identifier === "HB 1001")!;
    const hb1002 = bills.rows.find((r) => r.identifier === "HB 1002")!;
    billId = hb1001.id;
    billPath = hb1001.path;
    companionId = hb1002.id;
    companionIdentifier = "WA HB 1002";

    const sponsor = await c.query<{ id: string; full_name: string }>(
      `select p.id, p.full_name
         from core.people p join core.bill_sponsors bs on bs.person_id = p.id join core.bills b on b.id = bs.bill_id
        where b.identifier = 'HB 1001' and bs.kind = 'primary' and bs.removed_on is null
        limit 1`,
    );
    personId = sponsor.rows[0]!.id;
    personName = sponsor.rows[0]!.full_name;

    await c.query(
      `insert into core.bill_relations (bill_id, related_bill_id, kind, source)
       select $1, $2, 'companion', 'test' where not exists (
         select 1 from core.bill_relations where bill_id = $1 and related_bill_id = $2 and kind = 'companion')`,
      [billId, companionId],
    );
  } finally {
    await c.end();
  }

  server = await startNext(WEB, BILLING);
  base = server.base;
  browser = await launch();
  await b().send("Page.addScriptToEvaluateOnNewDocument", { source: RECORD_SCRIPT });
}, 900_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

describe("the connections explorer interactions (K-889)", () => {
  it("keeps wheel zoom and canvas sizing after a Table → Web round trip", async () => {
    await b().open(`${base}${BILL_URL()}`, { width: 1440, reduceMotion: true });
    await settle();

    const dpr = await b().evaluate<number>(`window.devicePixelRatio`);
    const firstWidth = await b().evaluate<number>(`document.querySelector('canvas.conn-canvas').width`);
    const firstRect = await canvasRect();
    expect(firstWidth).toBe(Math.round(firstRect.width * dpr));
    expect(firstWidth).toBeGreaterThan(0);

    await clickButton("Table");
    await b().until(`!document.querySelector('canvas.conn-canvas')`);

    await clickButton("Web");
    await b().until(`document.querySelector('canvas.conn-canvas')`);
    await settle();
    const rect = await canvasRect();
    const width = await b().evaluate<number>(`document.querySelector('canvas.conn-canvas').width`);
    expect(width).toBe(Math.round(rect.width * dpr));
    expect(width).toBeGreaterThan(0);

    // The wheel listener was re-bound to the fresh canvas: a wheel changes the zoom readout.
    const before = await b().evaluate<string>(`document.querySelector('.law-web-zoom-pct').textContent`);
    await wheelAt(rect.left + rect.width / 2, rect.top + rect.height / 2, -100);
    await b().until(`document.querySelector('.law-web-zoom-pct').textContent !== ${JSON.stringify(before)}`);
  });

  it("drags a node to pin it", async () => {
    await b().open(`${base}${BILL_URL()}`, { width: 1440, reduceMotion: true });
    await settle();
    expect(await b().evaluate<boolean>(`[...document.querySelectorAll('button')].some((el) => ${LABEL}(el) === 'Unpin')`)).toBe(false);

    const rect = await canvasRect();
    const centre = await centerPos();
    const from = viewport(rect, centre.x, centre.y);
    await drag(from, { x: from.x + 40, y: from.y + 30 });

    await b().until(`[...document.querySelectorAll('button')].some((el) => ${LABEL}(el) === 'Unpin')`);
  });

  it("navigates on a double-click on the centre node", async () => {
    await b().open(`${base}${BILL_URL()}`, { width: 1440, reduceMotion: true });
    await settle();

    const rect = await canvasRect();
    const centre = await centerPos();
    const p = viewport(rect, centre.x, centre.y);
    await doubleClickAt(p.x, p.y);

    await b().until(`location.pathname === ${JSON.stringify(billPath)}`, 20_000);
  });

  it("discards a stale expansion after the centre changes", async () => {
    const paused: { requestId: string; url: string }[] = [];
    const off = b().on("Fetch.requestPaused", (params) => {
      const p = params as { requestId: string; request?: { url?: string } };
      paused.push({ requestId: p.requestId, url: p.request?.url ?? "" });
    });
    await b().send("Fetch.enable", { patterns: [{ urlPattern: "*api/connections*", requestStage: "Request" }] });
    try {
      // Only the bills like it: other test files give this shared bill many records of other kinds, and
      // a busy bill opens on one question (K-958, decision 0860).
      await b().open(`${base}${BILL_URL()}&ask=like`, { width: 1440, reduceMotion: true });
      await settle();

      // Click the companion to start an expansion (deferred past the double-click window).
      const rect = await canvasRect();
      const nb = await labelPos(companionIdentifier);
      const p = viewport(rect, nb.x, nb.y - 20);
      await clickAt(p.x, p.y);
      await waitFor(() => paused.length === 1);

      // Change the centre while the expansion is in flight.
      await clickButton("Center here");
      await waitFor(() => paused.length === 2);

      // Let the centre-change request resolve with real data, then fulfil the held expansion with
      // a sentinel neighbourhood that must be discarded.
      await b().send("Fetch.continueRequest", { requestId: paused[1]!.requestId });
      await b().send("Fetch.fulfillRequest", {
        requestId: paused[0]!.requestId,
        responseCode: 200,
        responseHeaders: [{ name: "content-type", value: "application/json" }],
        body: Buffer.from(
          JSON.stringify({
            graph: {
              center: { key: `bill:${companionId}`, id: companionId, kind: "bill", label: companionIdentifier, sublabel: "", href: "/bills/companion" },
              nodes: [
                { key: `bill:${companionId}`, id: companionId, kind: "bill", label: companionIdentifier, sublabel: "", href: "/bills/companion" },
                { key: "bill:stale", id: "stale", kind: "bill", label: "STALE NEIGHBOUR 9999", sublabel: "", href: "/bills/stale" },
              ],
              edges: [{ from: `bill:${companionId}`, to: "bill:stale", kind: "similar", label: "Similar" }],
              asOf: "2026-12-18T00:00:00.000Z",
            },
          }),
        ).toString("base64"),
      });

      // The centre is the companion's real neighbourhood and the sentinel never merged.
      await b().until(`document.querySelector('.conn-inspector strong')?.textContent === ${JSON.stringify(companionIdentifier)}`, 20_000);
      expect(await b().evaluate<boolean>(`document.body.innerText.includes('STALE NEIGHBOUR')`)).toBe(false);
    } finally {
      await b().send("Fetch.disable");
      off();
    }
  });

  it("removes orphaned nodes from render and sim when a filter is disabled", async () => {
    await b().open(`${base}${BILL_URL()}&ask=all`, { width: 1440, reduceMotion: true });
    await settle();
    // Other test files give this shared bill records of other kinds, and a crowded map hides some
    // names (K-958, decision 0860), so those kinds go first.
    await b().evaluate(`(() => {
      const keep = ["Similar bills", "Sponsors & overlap"];
      for (const chip of document.querySelectorAll('.conn-chip.on:not([hidden])')) if (!keep.includes(${LABEL}(chip))) chip.click();
    })()`);
    await b().until(`document.querySelectorAll('.conn-chip.on:not([hidden])').length === 2`);
    await wait(300);
    expect(await hasLabel(personName)).toBe(true);

    await b().evaluate(`window.__conn.arcs.length = 0; window.__conn.texts.length = 0;`);
    await clickButton("Sponsors & overlap");
    await b().until(
      `!(window.__conn?.texts ?? []).some((t) => t.text === ${JSON.stringify(personName)} || t.text.startsWith(${JSON.stringify(personName)}))`,
    );
    // Only the orphaned sponsor left: the companion bill and the centre stay.
    expect(await hasLabel(companionIdentifier)).toBe(true);
    expect(await hasLabel("WA HB 1001")).toBe(true);
  });
});

describe("the connections explorer screenshots (K-889)", () => {
  const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "prs", "K-889-screenshots");
  const widths = [320, 375, 768, 1440];
  const scenes: [string, () => string][] = [
    ["bill", BILL_URL],
    ["person", () => `/connections?kind=person&id=${personId}`],
    ["path", () => `/connections?fromKind=bill&fromId=${billId}&toKind=person&toId=${personId}`],
  ];

  it("captures bill, person, and path at every width", async () => {
    mkdirSync(SHOT_DIR, { recursive: true });
    for (const width of widths) {
      for (const [name, path] of scenes) {
        await b().open(`${base}${path()}`, { width, reduceMotion: true });
        await settle();
        const data = await b().screenshot();
        writeFileSync(join(SHOT_DIR, `k889-${name}-${width}.png`), Buffer.from(data, "base64"));
      }
    }
  }, 180_000);
});
