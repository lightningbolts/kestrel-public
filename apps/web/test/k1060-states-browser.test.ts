// K-1060 (decision 0925) in a real browser: /lobbying, an organization and a lobbyist of Connecticut at
// four widths, every folded part open. Nothing scrolls sideways, no cell's words run over the next, and
// each page says whose lobbyists are missing. The rows are the recorded fixtures through the real loader
// and rollup (k1060-state-setup.ts), or a sample load: K1060_SAMPLE_DB names its database. K1060_SHOTS=1
// also saves every page to ~/kestrel-runs/shots/k1060/.
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { K1060_DB } from "./k1060-state-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const name = process.env.K1060_SAMPLE_DB ?? K1060_DB;
const WEB = `postgres://kestrel_web:kestrel_web@${host}:5432/${name}`;
const WIDTHS = [320, 375, 768, 1440];
const SHOTS = process.env.K1060_SHOTS === "1";
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k1060");
let db: Client;
let server: NextServer | null = null;
let browser: Browser | null = null;
const paths: Record<string, string> = {};
const b = () => browser!;

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${name}` });
  await db.connect();
  const one = async (sql: string, params: unknown[]) => (await db.query<{ key: string }>(sql, params)).rows[0]!.key;
  const jid = "ocd-jurisdiction/country:us/state:ct/government";
  paths.overview = "/lobbying?j=ct&period=2025";
  paths.org = `/lobbying/orgs/${await one("select org_id::text as key from core.lobby_org_periods where jurisdiction_id = $1 and period_start = '2025-01-01' order by filers desc, name limit 1", [jid])}`;
  paths.lobbyist = `/lobbying/lobbyists/${await one("select filer_key as key from core.lobby_filer_periods where jurisdiction_id = $1 and period_start = '2025-01-01' order by clients desc, filer_key limit 1", [jid])}`;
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

describe("Connecticut in a browser", () => {
  for (const page of ["overview", "org", "lobbyist"]) {
    it(`${page} fits at every width with everything open`, async () => {
      for (const width of WIDTHS) {
        await b().open(server!.base + paths[page]!, { width });
        expect(await b().evaluate<string>("document.querySelector('main h1')?.textContent ?? ''"), page).not.toBe("");
        const words = await b().evaluate<string>("document.querySelector('main')?.textContent ?? ''");
        // A reader must not take the list for every lobbyist: hired firms' clients are not in it.
        expect(words, page).toContain("The source does not name the clients of hired lobbying firms, so they are missing");
        expect(words, page).toContain("Lobbying reports in Connecticut do not name bills.");
        expect(words, page).not.toContain("$0");
        // The clients are read without a sideways scroll.
        if (page === "lobbyist") expect.soft(await b().evaluate<number>(`(() => { const box = document.querySelector(".lobby-clients").parentElement; return box.scrollWidth - box.clientWidth; })()`), `${width}, clients scroll`).toBeLessThanOrEqual(1);
        await b().evaluate(`document.querySelectorAll("main details:not([open])").forEach((d) => { d.open = true; })`);
        await new Promise((r) => setTimeout(r, 60));
        await shot(`${page}-${width}`);
        expect.soft(await b().evaluate<string[]>(SPILL), `${width}, spill`).toEqual([]);
        expect.soft(await b().evaluate<string[]>(COVERED), `${width}, covered`).toEqual([]);
      }
    }, 90_000);
  }
});
