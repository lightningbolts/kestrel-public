// K-1022 (decision 0890) in a real browser: /lobbying, an organization and a lobbyist of Oregon
// and Louisiana at four widths, every folded part open. Nothing scrolls sideways and no cell's words run
// over the next. The rows are the recorded fixtures through the real loaders and rollup
// (k1022-state-setup.ts), or a sample load: K1022_SAMPLE_DB names its database. K1022_SHOTS=1 also saves
// every page to ~/kestrel-runs/shots/k1022/.
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { K1022_DB } from "./k1022-state-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const SAMPLE = process.env.K1022_SAMPLE_DB;
const name = SAMPLE ?? K1022_DB;
const WEB = `postgres://kestrel_web:kestrel_web@${host}:5432/${name}`;
const WIDTHS = [320, 375, 768, 1440];
const SHOTS = process.env.K1022_SHOTS === "1";
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k1022");
let db: Client;
let server: NextServer | null = null;
let browser: Browser | null = null;
const paths: Record<string, string> = {};
const b = () => browser!;

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${name}` });
  await db.connect();
  const one = async (sql: string, params: unknown[]) => (await db.query<{ key: string }>(sql, params)).rows[0]!.key;
  for (const [abbr, year] of [["or", "2026"], ["la", "2026"]] as const) {
    const jid = `ocd-jurisdiction/country:us/state:${abbr}/government`;
    paths[`overview-${abbr}`] = `/lobbying?j=${abbr}&period=${year}`;
    paths[`org-${abbr}`] = `/lobbying/orgs/${await one("select org_id::text as key from core.lobby_org_periods where jurisdiction_id = $1 and period_start = $2 order by spend desc nulls last, bills desc, filers desc, name limit 1", [jid, `${year}-01-01`])}`;
    // Oregon's: the lobbyist who spent most; Louisiana's: the one with most clients.
    paths[`lobbyist-${abbr}`] = `/lobbying/lobbyists/${await one("select filer_key as key from core.lobby_filer_periods where jurisdiction_id = $1 and period_start = $2 and filer_key not like 'or-c%' order by expenses desc nulls last, bills desc, clients desc, filer_key limit 1", [jid, `${year}-01-01`])}`;
  }
  paths["employer-or"] = `/lobbying/lobbyists/${await one("select filer_key as key from core.lobby_filer_periods where filer_key like 'or-c%' order by expenses desc nulls last, filer_key limit 1", [])}`;
  // The year and the client of the largest single report: both pages must name it.
  if (SAMPLE) {
    const [org, year] = (await one("select org_id || ' ' || extract(year from period_start) as key from core.lobby_reports where jurisdiction_id = $1 and filer_key like 'or-c%' order by expenses desc nulls last limit 1", ["ocd-jurisdiction/country:us/state:or/government"])).split(" ");
    paths["note-overview-or"] = `/lobbying?j=or&period=${year}`;
    paths["note-org-or"] = `/lobbying/orgs/${org}`;
  }
  // The site's data cache on disk outlives a test's server (as K-978 does).
  rmSync(fileURLToPath(new URL("../.next/cache/fetch-cache", import.meta.url)), { recursive: true, force: true });
  server = await startNext(WEB, `postgres://kestrel_billing:kestrel_billing@${host}:5432/${name}`);
  browser = await launch();
}, 900_000);

afterAll(async () => {
  browser?.close();
  server?.stop();
  await db?.end();
});

async function shot(file: string): Promise<void> {
  if (!SHOTS) return;
  mkdirSync(SHOT_DIR, { recursive: true });
  const box = await b().evaluate<{ w: number; h: number }>("({ w: innerWidth, h: Math.min(6000, document.documentElement.scrollHeight) })");
  const r = await b().send<{ data: string }>("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y: 0, width: box.w, height: box.h, scale: 1 } });
  writeFileSync(join(SHOT_DIR, `${file}.png`), Buffer.from(r.data, "base64"));
}

/** What spills past the right edge, against the page's own width (as K-978 measures it). */
const SPILL = `(() => {
  const wide = document.documentElement.clientWidth;
  if (document.documentElement.scrollWidth <= wide) return [];
  return [...document.querySelectorAll("body *")].filter((e) => e.getBoundingClientRect().right > wide + 1).slice(0, 5)
    .map((e) => e.tagName + "." + e.className + ": " + (e.textContent ?? "").slice(0, 40));
})()`;
/** Cells and facts whose words are wider than their box, or whose box covers the one beside it. */
const COVERED = `[...document.querySelectorAll("main tbody tr, main dl.facts")].flatMap((row) => {
  const cells = [...row.children].filter((e) => e.getClientRects().length);
  const box = (e) => { const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect(); };
  return cells.filter((e, i) => {
    if (e.scrollWidth > e.clientWidth + 1 && e.clientWidth > 0 && getComputedStyle(e).display !== "inline") return true;
    const next = cells[i + 1];
    if (!next || !e.textContent.trim() || !next.textContent.trim()) return false;
    const a = box(e), c = box(next);
    return a.right > c.left + 1 && c.right > a.left + 1 && a.bottom > c.top + 1 && c.bottom > a.top + 1;
  }).map((e) => e.tagName + ": " + e.textContent.slice(0, 60));
}).slice(0, 5)`;

describe("Oregon and Louisiana in a browser", () => {
  for (const page of ["overview-or", "overview-la", "org-or", "org-la", "lobbyist-or", "lobbyist-la", "employer-or", ...(SAMPLE ? ["note-overview-or", "note-org-or"] : [])]) {
    it(`${page} fits at every width with everything open`, async () => {
      for (const width of WIDTHS) {
        await b().open(server!.base + paths[page]!, { width });
        expect(await b().evaluate<string>("document.querySelector('main h1')?.textContent ?? ''"), page).not.toBe("");
        if (page.startsWith("note-")) expect(await b().evaluate<string>("document.querySelector('main').textContent"), page).toMatch(/\$[\d,]+ of this is one report, Q[1-4] \d{4}/);
        await b().evaluate(`document.querySelectorAll("main details:not([open])").forEach((d) => { d.open = true; })`);
        await new Promise((r) => setTimeout(r, 60));
        await shot(`${page}-${width}`);
        expect.soft(await b().evaluate<string[]>(SPILL), `${width}, spill`).toEqual([]);
        expect.soft(await b().evaluate<string[]>(COVERED), `${width}, covered`).toEqual([]);
      }
    }, 90_000);
  }
});
