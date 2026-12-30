// K-895 (decision 0798): after Expand all, the bill graph and the statute web organize into a
// layout that fits, the centre stays inside the canvas, edge pills show short numbers, and no two
// drawn label boxes overlap. Reads a real production build through the K-433 harness and records the
// canvas's arcs and text the same way k889 and k892 do, plus the measured text width so the test can
// reconstruct each label box.
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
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

const BILL = "canvas.bill-graph-canvas";
/** This file's own bills: HB 8951 to HB 8971 (no fixture uses them). */
const FIRST = 8951;
const LAW = "canvas.law-web-svg";

// Injected before every page: records each 2D arc and fillText (with its measured width and
// alignment) so a test can recover a node's screen position and a label's box from the frame the
// renderer actually drew.
const RECORD_SCRIPT = `(() => {
  window.__conn = { arcs: [], texts: [] };
  const orig = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (type, ...args) {
    const ctx = orig.call(this, type, ...args);
    if (type !== "2d" || !ctx || typeof ctx.arc !== "function") return ctx;
    if (!this.matches("canvas.bill-graph-canvas, canvas.law-web-svg")) return ctx;
    const rec = window.__conn;
    return new Proxy(ctx, {
      get(t, prop) {
        if (prop === "clearRect") return (...args) => {
          rec.texts = [];
          rec.arcs = [];
          return t.clearRect(...args);
        };
        if (prop === "arc") {
          return (x, y, r, ...rest) => { rec.arcs.push({ x, y, r }); return t.arc(x, y, r, ...rest); };
        }
        if (prop === "fillText") {
          return (text, x, y, ...rest) => {
            rec.texts.push({ text, x, y, w: t.measureText(text).width, align: t.textAlign, pill: t.font.startsWith("500 11px") });
            return t.fillText(text, x, y, ...rest);
          };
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
let billPath = "";

const b = () => browser!;

async function settle(selector: string, ms = 30_000): Promise<void> {
  await b().until(`document.querySelector(${JSON.stringify(selector)}) && (window.__conn?.arcs?.length ?? 0) > 0`, ms);
  await b().evaluate(`document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:"center", behavior:"instant"})`);
  await b().evaluate("window.__arcKey = null");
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
    ms,
  );
}

async function clickButton(text: string): Promise<void> {
  await b().evaluate(`(() => {
    const btn = [...document.querySelectorAll('[data-law-web] button, [data-bill-graph] button')].find((el) => el.textContent.trim() === ${JSON.stringify(text)});
    if (!btn) throw new Error('button not found: ' + ${JSON.stringify(text)});
    btn.click();
  })()`);
}

/** Statute roots paint first. The centre bill has the largest ring. */
async function centerInside(selector: string): Promise<boolean> {
  return b().evaluate<boolean>(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)});
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const arcs = window.__conn?.arcs ?? [];
    const best = el.closest("[data-law-web]") ? arcs[0] : arcs.reduce((a, c) => (a && a.r > c.r ? a : c), null);
    if (!best) return false;
    return best.x >= 0 && best.x <= rect.width && best.y >= 0 && best.y <= rect.height;
  })()`);
}

/** Check every pair on the latest frame, including identical identifiers and titles. */
async function checkLabels(): Promise<void> {
  const result = await b().evaluate<{ total: number; pairs: string[][] }>(`(() => {
    const boxes = window.__conn.texts.map((t) => {
      const w = t.w + (t.pill ? 12 : 0);
      const h = t.pill ? 16 : 14;
      return { left: t.x - w / 2, right: t.x + w / 2, top: t.y - h / 2, bottom: t.y + h / 2, text: t.text };
    });
    const pairs = [];
    for (let i = 0; i < boxes.length; i++) {
      for (let j = i + 1; j < boxes.length; j++) {
        const a = boxes[i], b = boxes[j];
        if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom) {
          pairs.push([a.text, b.text]);
        }
      }
    }
    return { pairs, total: boxes.length };
  })()`);
  expect(result.total).toBeGreaterThan(1);
  expect(result.pairs).toEqual([]);
}

async function expandAndFit(selector: string) {
  await clickButton("Expand all");
  // Await actual growth, even when the loading state lasts less than one poll.
  await b().until(selector === LAW
    ? 'Number((document.querySelector("[data-law-web]").textContent.replaceAll(",", "").match(/(\\d+) parts shown/) ?? [])[1] ?? 0) >= 2000'
    : 'new Set(window.__conn.arcs.map(a => a.x + ":" + a.y)).size >= 21', 120_000);
  await settle(selector);
  await checkLabels();
  if (selector === BILL) expect(await hasText("Same subject")).toBe(false);
  await b().evaluate("window.__conn.arcs = []");
  await clickButton("Fit");
  await settle(selector);
  expect(await centerInside(selector)).toBe(true);
  await checkLabels();
}

async function hasText(text: string): Promise<boolean> {
  return b().evaluate<boolean>(`(window.__conn?.texts ?? []).some((t) => t.text === ${JSON.stringify(text)})`);
}

async function shot(name: string): Promise<void> {
  const data = await b().screenshot();
  writeFileSync(join(SHOT_DIR, `${name}.png`), Buffer.from(data, "base64"));
}

const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "prs", "K-895-screenshots");

beforeAll(async () => {
  // Seed a same-state similar bill for HB 1001 so the bill graph draws a "76%" similarity pill.
  const c = new Client({ connectionString: ADMIN });
  await c.connect();
  try {
    // Five direct neighbours and three additional bills behind each one.
    // Bills of this file's own, numbered clear of every shared fixture: other files read the
    // shared Washington bills' graphs at the same time, and Next's data cache on disk is shared,
    // so a graph cached by another file's server would answer for this seed.
    // A run stopped before its teardown leaves these rows behind; start clean.
    await c.query("delete from core.related_bills where method = 'k895'");
    await c.query("delete from core.bill_versions where source_version_key = 'k895'");
    await c.query(
      `delete from core.bills where jurisdiction_id = $1 and bill_type = 'HB'
          and base_number between ${FIRST} and ${FIRST + 20} and title like 'K-895 graph bill %'`,
      [WA],
    );
    const bills = await c.query<{ id: string; path: string }>(
      `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title,
                               stage, content_hash, changed_at)
       select $1, s.id, 'HB', n, 'HB ' || n, 'K-895 graph bill ' || n, 'introduced',
              sha256(('k895-' || n)::bytea), now()
         from core.sessions s cross join generate_series(${FIRST}, ${FIRST + 20}) n
        where s.jurisdiction_id = $1 and s.identifier = '2025-2026'
       returning id, '/bills/wa/2025-2026/hb-' || base_number as path`,
      [WA],
    );
    bills.rows.sort((a, b) => a.path.localeCompare(b.path, "en", { numeric: true }));
    billPath = bills.rows[0]!.path;
    const ids = bills.rows.map((row) => row.id);
    await c.query(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       select id, 'k895', 'Introduced', 1, 'https://example.gov/k895' from unnest($1::uuid[]) id`,
      [ids],
    );
    await c.query(
      `insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank, similarity, version_id, related_version_id, method)
       select a.bill_id, b.bill_id, true, case when i <= 5 then i else (i-6)%3+1 end,
              case when i <= 5 then 0.76 else 0.70 end, a.id, b.id, 'k895'
         from generate_series(1,20) i
         join core.bill_versions a on a.bill_id = ($1::uuid[])[case when i <= 5 then 1 else 2+(i-6)/3 end]
         join core.bill_versions b on b.bill_id = ($1::uuid[])[i+1]
        where a.source_version_key = 'k895' and b.source_version_key = 'k895'`,
      [ids],
    );
    // One Expand all loads the visible titles' direct children. Include 2,040 nodes
    // on that first expansion, without depending on a second request for deeper parts.
    await c.query(
      `insert into core.statute_nodes
         (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth, section_count, child_count)
       select $1, 'RCW ' || t || case when ch = 0 then '' else '.' || lpad(ch::text,2,'0') end,
              case when ch = 0 then 'title' else 'chapter' end,
              case when ch > 0 then 'RCW ' || t end, lpad(t::text,4,'0') || '.' || lpad(ch::text,2,'0'),
              'General provisions ' || t || '.' || ch, 'https://example.gov/k895', 'https://example.gov/k895',
              case when ch = 0 then 0 else 1 end, case when ch = 0 then 990 else 30 end,
              case when ch = 0 then 33 else 0 end
         from generate_series(1,60) t cross join generate_series(0,33) ch`,
      [WA],
    );
  } finally {
    await c.end();
  }

  // `sharedRead` keeps reads in Next's data cache on disk, which outlives a test's server: another
  // test's /law/wa (one title) would be served in place of this seed. Start from an empty cache.
  rmSync(fileURLToPath(new URL("../.next/cache/fetch-cache", import.meta.url)), {
    recursive: true,
    force: true,
  });
  server = await startNext(WEB, BILLING);
  base = server.base;
  browser = await launch();
  await b().send("Page.addScriptToEvaluateOnNewDocument", { source: RECORD_SCRIPT });
}, 900_000);

afterAll(async () => {
  browser?.close();
  server?.stop();
  const c = new Client({ connectionString: ADMIN });
  await c.connect();
  try {
    await c.query("delete from core.related_bills where method = 'k895'");
    await c.query("delete from core.bill_versions where source_version_key = 'k895'");
    await c.query(
      `delete from core.bills where jurisdiction_id = $1 and bill_type = 'HB'
          and base_number between ${FIRST} and ${FIRST + 20} and title like 'K-895 graph bill %'`,
      [WA],
    );
    await c.query("delete from core.statute_nodes where jurisdiction_id = $1 and source_url = 'https://example.gov/k895'", [WA]);
  } finally {
    await c.end();
  }
});

describe("the bill graph after Expand all (K-895)", () => {
  it("shows a short similarity pill and keeps labels clear, then fits the centre", { timeout: 120_000 }, async () => {
    await b().open(`${base}${billPath}?links=graph`, { width: 1440, reduceMotion: true });
    await settle(BILL);

    expect(await hasText("76%")).toBe(true);
    expect(await hasText("Same subject")).toBe(false);
    await checkLabels();
    await expandAndFit(BILL);
  });
});

describe("the statute web after Expand all (K-895)", () => {
  it("fits a forest without overlapping labels", { timeout: 180_000 }, async () => {
    await b().open(`${base}/law/wa?view=web`, { width: 1440, reduceMotion: true });
    await settle(LAW);
    await expandAndFit(LAW);
  });
});

describe("K-895 screenshots", () => {
  it("captures both views before and after expansion at four widths", async () => {
    mkdirSync(SHOT_DIR, { recursive: true });
    for (const width of [320, 375, 768, 1440]) {
      await b().open(`${base}${billPath}?links=graph`, { width, reduceMotion: true });
      if (width >= 640) {
        await settle(BILL);
      } else {
        // K-603 deliberately serves the list here. There is no Expand all on phones.
        await b().until("!!document.querySelector('[data-bill-connections-list]')");
        await b().evaluate("document.querySelector('[data-bill-connections-list]').scrollIntoView({block:'center'})");
      }
      await shot(`k895-bill-${width}-before`);
      if (width >= 640) await expandAndFit(BILL);
      await shot(`k895-bill-${width}-after`);

      await b().open(`${base}/law/wa?view=web`, { width, reduceMotion: true });
      await settle(LAW);
      await shot(`k895-web-${width}-before`);
      await expandAndFit(LAW);
      await shot(`k895-web-${width}-after`);
    }
  }, 300_000);
});
