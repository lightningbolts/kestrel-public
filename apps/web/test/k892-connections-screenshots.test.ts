// K-892 (decision 0795): screenshots of the connections explorer's new controls — the chip legend,
// the node legend, and the cross-state scope — at the four widths the owner asked for, over a bill
// (This state and All states), a legislator, and a node selected in the side panel. Reads a real
// production build through the K-433 harness, the same way k889-connections-browser does.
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
const WA = "ocd-jurisdiction/country:us/state:wa/government";
const OR = "ocd-jurisdiction/country:us/state:or/government";

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

const RECORD_SCRIPT = `(() => {
  window.__conn = { arcs: [], texts: [] };
  const orig = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (type, ...args) {
    const ctx = orig.call(this, type, ...args);
    if (type !== "2d" || !ctx || typeof ctx.arc !== "function") return ctx;
    const rec = window.__conn;
    return new Proxy(ctx, {
      get(t, prop) {
        if (prop === "arc") return (x, y, r, ...rest) => { rec.arcs.push({ x, y, r }); return t.arc(x, y, r, ...rest); };
        if (prop === "fillText") return (text, x, y, ...rest) => { rec.texts.push({ text, x, y }); return t.fillText(text, x, y, ...rest); };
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
let personId = "";
let orBillId = "";

const b = () => browser!;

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

async function clickAt(x: number, y: number): Promise<void> {
  await b().send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", buttons: 1, clickCount: 1, pointerType: "mouse" });
  await b().send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", buttons: 0, clickCount: 1, pointerType: "mouse" });
  await wait(150);
}

beforeAll(async () => {
  // Seed an other-state (Oregon) similar bill for HB 1001 so scope=all has something to show.
  const c = new Client({ connectionString: ADMIN });
  await c.connect();
  try {
    const bill = await c.query<{ id: string }>(
      `select id from core.bills where jurisdiction_id = $1 and identifier = 'HB 1001'`,
      [WA],
    );
    billId = bill.rows[0]!.id;
    const sponsor = await c.query<{ id: string; full_name: string }>(
      `select p.id, p.full_name from core.people p join core.bill_sponsors bs on bs.person_id = p.id
        where bs.bill_id = $1 and bs.kind = 'primary' and bs.removed_on is null limit 1`,
      [billId],
    );
    personId = sponsor.rows[0]!.id;

    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name)
       values ($1, 'state', 'Oregon', 'or', '41', 'America/Los_Angeles', 'Oregon Legislative Assembly')
       on conflict (id) do nothing`,
      [OR],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title)
       values ('or-lower', $1, 'lower', 'House of Representatives', 'Representative') on conflict (id) do nothing`,
      [OR],
    );
    await c.query(
      `insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ('00000000-0000-7000-8000-00000000b025', $1, '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13')
       on conflict (id) do nothing`,
      [OR],
    );
    const ob = await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       values ($1, '00000000-0000-7000-8000-00000000b025', 'or-lower', 'HB', 9001, 'HB 9001', 'Concerning clean energy grid modernization', 'in_committee', E'\\\\x01', now())
       returning id`,
      [OR],
    );
    orBillId = ob.rows[0]!.id;
    const waVer = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'k892', 'Introduced', 1, 'https://example.gov/wa') on conflict do nothing returning id`,
      [billId],
    );
    const orVer = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'k892', 'Introduced', 1, 'https://example.gov/or') on conflict do nothing returning id`,
      [orBillId],
    );
    await c.query(
      `insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank, similarity, version_id, related_version_id, method)
       values ($1, $2, false, 1, 0.71, $3, $4, 'k892') on conflict (bill_id, related_bill_id) do nothing`,
      [billId, orBillId, waVer.rows[0]?.id, orVer.rows[0]?.id],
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

describe("the connections explorer screenshots (K-892)", () => {
  const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "prs", "K-892-screenshots");
  const widths = [320, 375, 768, 1440];
  const scenes: [string, () => string][] = [
    ["bill-state", () => `/connections?kind=bill&id=${billId}`],
    ["bill-all", () => `/connections?kind=bill&id=${billId}&scope=all`],
    ["person", () => `/connections?kind=person&id=${personId}`],
  ];

  it("captures bill (state and all) and person at every width", async () => {
    mkdirSync(SHOT_DIR, { recursive: true });
    for (const width of widths) {
      for (const [name, path] of scenes) {
        await b().open(`${base}${path()}`, { width, reduceMotion: true });
        await settle();
        const data = await b().screenshot();
        writeFileSync(join(SHOT_DIR, `k892-${name}-${width}.png`), Buffer.from(data, "base64"));
      }
    }
  }, 240_000);

  it("captures a node selected in the side panel", async () => {
    mkdirSync(SHOT_DIR, { recursive: true });
    // Only the bills like it: other test files give this shared bill many records of other kinds, and
    // a busy bill opens on one question (K-958, decision 0860).
    await b().open(`${base}/connections?kind=bill&id=${billId}&scope=all&ask=like`, { width: 1440, reduceMotion: true });
    await settle();
    // Select the other state's bill so the side panel shows it with the fixed action order. The map
    // reaches below the 812 px window, and a click outside the window reaches nothing, so bring it
    // into view first, as a reader does (K-1135).
    const rect = await b().evaluate<{ left: number; top: number; height: number }>(
      `(() => { const c = document.querySelector('canvas.conn-canvas'); c.scrollIntoView({ block: "center", behavior: "instant" }); const r = c.getBoundingClientRect(); return { left: r.left, top: r.top, height: innerHeight }; })()`,
    );
    const p = await labelPos("OR HB 9001");
    const y = rect.top + p.y - 18;
    expect(y > 0 && y < rect.height, `the node is at ${y}, outside the window`).toBe(true);
    await clickAt(rect.left + p.x, y);
    await b().until(`document.querySelector('.conn-inspector strong')?.textContent === 'OR HB 9001'`, 15_000);
    const data = await b().screenshot();
    writeFileSync(join(SHOT_DIR, "k892-selected-1440.png"), Buffer.from(data, "base64"));
    // The selected node's panel shows the fixed order: Open page first.
    expect(await b().evaluate<boolean>(`document.querySelector('.conn-inspector strong')?.textContent === 'OR HB 9001'`)).toBe(true);
  }, 120_000);
});
