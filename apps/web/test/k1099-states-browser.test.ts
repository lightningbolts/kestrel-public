// K-1099 (decision 0948) in a real browser: /lobbying, an organization, a lobbyist, an employer and a
// bill of Kentucky at four widths, every folded part open. Nothing scrolls sideways and no cell's
// words run over the next. The rows are the fixtures through the real loader and rollup
// (k1099-state-setup.ts), or a sample load: K1099_SAMPLE_DB names its database. K1099_SHOTS=1 also
// saves every page to ~/kestrel-runs/shots/k1099/.
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { K1099_DB } from "./k1099-state-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const name = process.env.K1099_SAMPLE_DB ?? K1099_DB;
const WEB = `postgres://kestrel_web:kestrel_web@${host}:5432/${name}`;
const WIDTHS = [320, 375, 768, 1440];
const SHOTS = process.env.K1099_SHOTS === "1";
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k1099");
let db: Client;
let server: NextServer | null = null;
let browser: Browser | null = null;
const paths: Record<string, string> = {};
const b = () => browser!;

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${name}` });
  await db.connect();
  const one = async (sql: string) => (await db.query<{ key: string }>(sql)).rows[0]!.key;
  const ky = "jurisdiction_id = 'ocd-jurisdiction/country:us/state:ky/government' and period_start = '2026-01-01'";
  paths.overview = "/lobbying?j=ky&period=2026";
  paths.org = `/lobbying/orgs/${await one(`select org_id::text as key from core.lobby_org_periods where ${ky} order by bills desc, spend desc nulls last, name limit 1`)}`;
  paths.lobbyist = `/lobbying/lobbyists/${await one(`select filer_key as key from core.lobby_filer_periods where ${ky} and filer_key like 'ky-a-%' order by clients desc, filer_key limit 1`)}`;
  paths.employer = `/lobbying/lobbyists/${await one(`select filer_key as key from core.lobby_filer_periods where ${ky} and filer_key like 'ky-e-%' order by bills desc, filer_key limit 1`)}`;
  paths.bill = `/bills/ky/2026RS/hb-${await one("select b.base_number::text as key from core.lobby_bill_links l join core.bills b on b.id = l.bill_id where b.jurisdiction_id = 'ocd-jurisdiction/country:us/state:ky/government' and b.bill_type = 'HB' group by b.base_number order by count(*) desc, b.base_number limit 1")}`;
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
  // The bill page's connections table shortens a long name with an ellipsis, on every state's bills.
  const clipped = (e) => [e, ...e.querySelectorAll("*")].some((x) => getComputedStyle(x).textOverflow === "ellipsis");
  return cells.filter((e, i) => {
    if (clipped(e)) return false;
    if (e.scrollWidth > e.clientWidth + 1 && e.clientWidth > 0 && getComputedStyle(e).display !== "inline") return true;
    const next = cells[i + 1];
    if (!next || !e.textContent.trim() || !next.textContent.trim()) return false;
    const a = box(e), c = box(next);
    return a.right > c.left + 1 && c.right > a.left + 1 && a.bottom > c.top + 1 && c.bottom > a.top + 1;
  }).map((e) => e.tagName + ": " + e.textContent.slice(0, 60));
}).slice(0, 5)`;

describe("Kentucky in a browser", () => {
  for (const page of ["overview", "org", "lobbyist", "employer", "bill"]) {
    it(`${page} fits at every width with everything open`, async () => {
      for (const width of WIDTHS) {
        await b().open(server!.base + paths[page]!, { width });
        expect(await b().evaluate<string>("document.querySelector('main h1')?.textContent ?? ''"), page).not.toBe("");
        await b().evaluate(`document.querySelectorAll("main details:not([open])").forEach((d) => { d.open = true; })`);
        await new Promise((r) => setTimeout(r, 60));
        await shot(`${page}-${width}`);
        expect.soft(await b().evaluate<string[]>(SPILL), `${width}, spill`).toEqual([]);
        expect.soft(await b().evaluate<string[]>(COVERED), `${width}, covered`).toEqual([]);
        const words = await b().evaluate<string>("document.querySelector('main').textContent");
        expect.soft(words, page).not.toContain("subcontracted");
        if (page !== "bill") expect.soft(words, page).toContain("Kentucky");
        if (page === "employer") expect.soft(words, page).toContain("in its own expenses");
      }
    }, 90_000);
  }
});
