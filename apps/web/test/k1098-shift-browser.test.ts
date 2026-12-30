// K-1098 in a real browser: the bill's Connections panel is as tall while it loads as when it has
// loaded, at phone and desk widths, with the longest position a row can state: every position, one
// after another. The position is still there in full. Screenshots go to ~/kestrel-runs/shots/k1098/.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { positionWords, REPORTED_POSITION } from "../lib/data/lobbyingLabels";
import { DASHBOARD_DB } from "./dashboards-setup";
import { tag } from "./fixtures";
import { seedNames, seedPath } from "./k1098-seed";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const url = (user: string) => `postgres://${user}:${user}@${host}:5432/${DASHBOARD_DB}`;
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k1098");
const WHEN = process.env.KESTREL_SHOTS ?? "after";
const LONGEST = Object.keys(REPORTED_POSITION).map((position, i) => ({ position, words: [], last: `2026-${String(9 - i).padStart(2, "0")}-01`, reports: 1 }));
const WORDS = positionWords(LONGEST);

let server: NextServer | null = null;
let browser: Browser | null = null;
const path = "/bills/zr/2025-2026/hf-1031";

// The panel's answer waits until the test lets it through, so the skeleton can be measured.
const HOLD = `(() => {
  const real = window.fetch;
  const gate = new Promise((open) => { window.__openPanel = open; });
  window.fetch = async (...args) => {
    if (String(args[0]).includes("only=lobbying-rules")) await gate;
    return real(...args);
  };
})();`;

// Its own bill, so no other test's rows change under it.
beforeAll(async () => {
  mkdirSync(SHOT_DIR, { recursive: true });
  const db = new Client({ connectionString: url("kestrel") });
  await db.connect();
  try {
    const t = tag();
    const seed = await seedPath(db, t);
    const orgs = await seedNames(db, seed, t);
    // A bill page is a state's or Congress's, at two letters.
    await db.query("update core.jurisdictions set kind = 'city' where abbr = 'zr'");
    await db.query("update core.jurisdictions set kind = 'state', abbr = 'zr' where id = $1", [seed.jurisdiction]);
    await db.query(
      `update core.lobby_bill_summaries set top_orgs = (
         select jsonb_agg(case when o->>'orgId' = $2 then jsonb_set(o, '{positions}', $3::jsonb) else o end order by n)
           from jsonb_array_elements(top_orgs) with ordinality as x(o, n))
        where bill_id = $1`,
      [seed.bill, orgs[0], JSON.stringify(LONGEST)],
    );
  } finally {
    await db.end();
  }
  server = await startNext(url("kestrel_web"), url("kestrel_billing"));
  browser = await launch();
  await browser.send("Page.addScriptToEvaluateOnNewDocument", { source: HOLD });
}, 900_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

async function shoot(name: string) {
  const at = await browser!.evaluate<{ y: number; w: number; h: number }>(`(() => { const r = document.querySelector("[data-blr=lobbied]").getBoundingClientRect(); return { y: r.top + scrollY, w: document.documentElement.clientWidth, h: r.height }; })()`);
  const r = await browser!.send<{ data: string }>("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y: at.y, width: at.w, height: at.h, scale: 1 } });
  writeFileSync(join(SHOT_DIR, `panel-shift-${WHEN}-${name}.png`), Buffer.from(r.data, "base64"));
}

describe("the bill's Connections panel", () => {
  it.each([320, 375, 768, 1440])("does not move when it loads, at %i px", async (width) => {
    const b = browser!;
    await b.open(`${server!.base}${path}`, { width, theme: "light", reduceMotion: true });
    await b.until("document.querySelector('.blr-sk [data-blr=lobbied] tbody tr')", 60_000);
    const height = "document.querySelector('[data-blr=lobbied]').getBoundingClientRect().height";
    const before = await b.evaluate<number>(height);
    await shoot(`skeleton-${width}`);
    await b.evaluate("window.__openPanel()");
    await b.until("document.querySelector('[data-blr=lobbied] tbody b') && !document.querySelector('.blr-sk')", 60_000);
    const after = await b.evaluate<number>(height);
    await shoot(`loaded-${width}`);
    // Whole in the row, as K-1110 has it: nothing is clipped or scrolled away.
    const seen = await b.evaluate<{ text: string; cut: boolean; spills: boolean }>(`(() => {
      const words = [...document.querySelectorAll("[data-blr=lobbied] td[data-label=Position] b")].find((e) => e.textContent.includes("earlier"));
      const box = words.closest(".blr-one"), s = getComputedStyle(box);
      return { text: words.textContent, cut: s.overflowX !== "visible" || s.overflowY !== "visible" || box.scrollWidth > box.clientWidth + 1,
        spills: document.documentElement.scrollWidth > document.documentElement.clientWidth };
    })()`);
    expect(seen.text.toLowerCase()).toBe(WORDS);
    expect([seen.cut, seen.spills]).toEqual([false, false]);
    expect(Math.abs(after - before), `skeleton ${before}, loaded ${after}`).toBeLessThanOrEqual(1);
  }, 300_000);
});
