// K-1037 screenshots of global search in a production build served by next start: a bill whose
// title holds the match past its one line, and a bill matched only in its description, at 320, 375,
// 768 and 1440 px, light and dark. It also checks that every bold match is inside its title's box,
// and prints how many characters one title line holds at 1440 px (DIALOG_TITLE_CHARS). It starts a
// server and a browser, so it runs only when asked: K1037_SHOTS=1.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin, tag } from "./fixtures";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "k1037-shots");
const SHOTS = process.env.K1037_SHOTS === "1";
const t = tag();
const JID = `ocd-jurisdiction/test:k1037-shots-${t}/government`;
const WORD = "zelkova";
let c: Client;
let server: NextServer | null = null;
let browser: Browser | null = null;
let base = "";
const b = () => browser!;

beforeAll(async () => {
  if (!SHOTS) return;
  c = await admin();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'territory', 'K-1037 shots', 'kq', 'America/New_York', 'Test Legislature')`,
    [JID],
  );
  const session = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-08') returning id`,
      [JID],
    )
  ).rows[0]!.id;
  const add = async (n: number, title: string, description: string | null, on: string) =>
    c.query(
      `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, description,
                               stage, last_action_on, content_hash, changed_at)
       values ($1, $2, 'HB', $3::int, 'HB ' || $3::int, $4, $5, 'in_committee', $6, '\\x00', now())`,
      [JID, session, n, title, description, on],
    );
  await add(
    1401,
    `An act relating to municipal forestry programs, street tree inventories, urban canopy grants, and the planting of ${WORD} trees on public rights of way`,
    null,
    "2026-12-01",
  );
  await add(1402, `${WORD} planting in state parks and along the highways of the state, with reporting to the legislature`, null, "2026-11-20");
  await add(1403, "Concerning urban forestry grants", `Creates a grant program for cities that plant ${WORD} and other drought tolerant street trees.`, "2026-11-10");
  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!);
  base = server.base;
  browser = await launch();
  mkdirSync(SHOT_DIR, { recursive: true });
}, 900_000);

afterAll(async () => {
  if (!SHOTS) return;
  try {
    browser?.close();
    server?.stop();
  } finally {
    await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.jurisdictions where id = $1", [JID]);
    await c.end();
  }
});

// For each bill row: whether its first bold match is inside the visible title box, the text shown,
// and how many characters of the title are visible.
const MEASURE = `(() => [...document.querySelectorAll("dialog.search .search-row")].map((row) => {
  const title = row.querySelector(".search-title");
  const box = title.getBoundingClientRect();
  const shown = [...title.querySelectorAll(":scope > span")].find((s) => getComputedStyle(s).display !== "none") ?? title;
  const hit = shown.querySelector(".hit");
  const h = hit && hit.getBoundingClientRect();
  const walker = document.createTreeWalker(shown, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  let total = 0, visible = 0, node;
  while ((node = walker.nextNode())) {
    for (let i = 0; i < node.length; i++) {
      range.setStart(node, i); range.setEnd(node, i + 1);
      const r = range.getBoundingClientRect();
      if (r.width > 0 && r.right <= box.right + 0.5 && r.bottom <= box.bottom + 0.5) visible = total + i + 1;
    }
    total += node.length;
  }
  const match = row.querySelector(".search-match");
  const m = match && match.querySelector(".hit") && match.querySelector(".hit").getBoundingClientRect();
  const mb = match && match.getBoundingClientRect();
  return {
    text: shown.textContent.slice(0, 70),
    hitInside: h ? h.right <= box.right + 0.5 && h.bottom <= box.bottom + 0.5 && h.width > 0 : null,
    matchLine: match ? match.textContent.slice(0, 60) : null,
    matchInside: m ? m.bottom <= mb.bottom + 0.5 && m.width > 0 : null,
    visible, total, width: Math.round(box.width),
  };
}))()`;

describe.skipIf(!SHOTS)("K-1037 global search screenshots", () => {
  it("captures the dialog at every width and theme, with every match in sight", async () => {
    const measures: Record<string, unknown> = {};
    for (const width of [320, 375, 768, 1440]) {
      for (const theme of ["light", "dark"] as const) {
        await b().open(`${base}/`, { width, theme, reduceMotion: true });
        await b().evaluate(`document.querySelector(".search-btn").click()`);
        await b().until(`document.activeElement?.matches('dialog.search input[type="search"]')`);
        await b().send("Input.insertText", { text: WORD });
        await b().until(`document.querySelectorAll("dialog.search .search-row").length >= 3`, 20_000);
        await b().until(`document.querySelector("dialog.search .search-results")?.getAttribute("aria-busy") !== "true"`, 20_000);
        const rows = await b().evaluate<{ hitInside: boolean | null; matchInside: boolean | null }[]>(MEASURE);
        measures[`${width}-${theme}`] = rows;
        for (const r of rows) {
          if (r.hitInside !== null) expect(r.hitInside, `${width} ${theme} ${JSON.stringify(r)}`).toBe(true);
          if (r.matchInside !== null) expect(r.matchInside, `${width} ${theme} ${JSON.stringify(r)}`).toBe(true);
        }
        const data = await b().screenshot();
        writeFileSync(join(SHOT_DIR, `search-${width}-${theme}.png`), Buffer.from(data, "base64"));
      }
    }
    console.log("K1037_MEASURE", JSON.stringify(measures, null, 2));
  }, 600_000);
});
