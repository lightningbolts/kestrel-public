// K-1006 (decision 0903) in a real browser: /lobbying, an organization and a lobbyist of Iowa and North
// Carolina, and an Iowa bill, at four widths, every folded part open. Nothing scrolls sideways and no cell's words run
// over the next. The rows are the recorded fixtures through the real loaders and rollup
// (k1006-state-setup.ts), or a sample load: K1006_SAMPLE_DB names its database. K1006_SHOTS=1 also saves
// every page to ~/kestrel-runs/shots/k1006/.
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { K1006_DB } from "./k1006-state-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const name = process.env.K1006_SAMPLE_DB ?? K1006_DB;
const WEB = `postgres://kestrel_web:kestrel_web@${host}:5432/${name}`;
const WIDTHS = [320, 375, 768, 1440];
const SHOTS = process.env.K1006_SHOTS === "1";
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k1006");
let db: Client;
let server: NextServer | null = null;
let browser: Browser | null = null;
const paths: Record<string, string> = {};
const b = () => browser!;

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${name}` });
  await db.connect();
  const one = async (sql: string, params: unknown[]) => (await db.query<{ key: string }>(sql, params)).rows[0]!.key;
  for (const [abbr, year] of [["ia", "2025"], ["nc", "2025"]] as const) {
    const jid = `ocd-jurisdiction/country:us/state:${abbr}/government`;
    paths[`overview-${abbr}`] = `/lobbying?j=${abbr}&period=${year}`;
    const org = await one("select org_id::text as key from core.lobby_org_periods where jurisdiction_id = $1 and period_start = $2 order by spend desc nulls last, bills desc, filers desc, name limit 1", [jid, `${year}-01-01`]);
    paths[`org-${abbr}`] = `/lobbying/orgs/${org}`;
    paths[`connections-${abbr}`] = `/connections?kind=org&id=${org}`;
    const filer = await one("select filer_key as key from core.lobby_filer_periods where jurisdiction_id = $1 and period_start = $2 order by bills desc, clients desc, filer_key limit 1", [jid, `${year}-01-01`]);
    paths[`lobbyist-${abbr}`] = `/lobbying/lobbyists/${filer}`;
  }
  // North Carolina's principal is a filer of its own yearly figures.
  paths["principal-nc"] = `/lobbying/lobbyists/${await one("select filer_key as key from core.lobby_filer_periods where filer_key like 'nc-p-%' order by compensation desc nulls last, filer_key limit 1", [])}`;
  paths["registered-nc"] = `/lobbying/lobbyists/${await one("select filer_key as key from core.lobby_filer_periods where filer_key like 'nc-l-%' and compensation is null and expenses is null order by filer_key limit 1", [])}`;
  paths["bill-ia"] = `/bills/ia/${await one("select s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as key from core.lobby_bill_links l join core.bills b on b.id = l.bill_id join core.sessions s on s.id = b.session_id group by 1 order by count(*) desc, 1 limit 1", [])}`;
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
  const box = (e) => {
    // A one-line cell that ends in an ellipsis (decision 0900) shows only its own box, not all its words.
    const one = e.querySelector(":scope > .blr-one");
    if (one && getComputedStyle(one).textOverflow === "ellipsis" && getComputedStyle(one).overflowX !== "visible") return one.getBoundingClientRect();
    const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect();
  };
  return cells.filter((e, i) => {
    if (e.scrollWidth > e.clientWidth + 1 && e.clientWidth > 0 && getComputedStyle(e).display !== "inline") return true;
    const next = cells[i + 1];
    if (!next || !e.textContent.trim() || !next.textContent.trim()) return false;
    const a = box(e), c = box(next);
    return a.right > c.left + 1 && c.right > a.left + 1 && a.bottom > c.top + 1 && c.bottom > a.top + 1;
  }).map((e) => e.tagName + ": " + e.textContent.slice(0, 60));
}).slice(0, 5)`;

/** Opens a page. A bill's lobbying rows come by a request of their own: measured before they are here, they
 *  would not be measured at all, and rows that land after the folds were opened would still be closed. */
async function open(page: string, width: number): Promise<void> {
  await b().open(server!.base + paths[page]!, { width });
  if (page.startsWith("bill-")) await b().until(`document.querySelectorAll("#lobbying tbody tr").length > 0 && document.querySelector("#lobbying").getAttribute("aria-busy") === "false"`);
}

describe("Iowa and North Carolina in a browser", () => {
  for (const page of ["overview-ia", "overview-nc", "org-ia", "org-nc", "lobbyist-ia", "lobbyist-nc", "principal-nc", "connections-ia", "connections-nc", "bill-ia"]) {
    it(`${page} fits at every width with everything open`, async () => {
      for (const width of WIDTHS) {
        await open(page, width);
        expect(await b().evaluate<string>("document.querySelector('main h1')?.textContent ?? ''"), page).not.toBe("");
        await b().evaluate(`document.querySelectorAll("main details:not([open])").forEach((d) => { d.open = true; })`);
        await new Promise((r) => setTimeout(r, 60));
        await shot(`${page}-${width}`);
        expect.soft(await b().evaluate<string[]>(SPILL), `${width}, spill`).toEqual([]);
        expect.soft(await b().evaluate<string[]>(COVERED), `${width}, covered`).toEqual([]);
      }
    }, 90_000);
  }

  const text = async (page: string) => {
    await open(page, 1440);
    await b().evaluate(`document.querySelectorAll("main details:not([open])").forEach((d) => { d.open = true; })`);
    return b().evaluate<string>("document.querySelector('main').innerText");
  };

  it("counts Iowa's rows as declarations on every page", async () => {
    for (const page of ["overview-ia", "org-ia", "lobbyist-ia", "bill-ia"]) {
      const words = await text(page);
      expect.soft(words, page).toMatch(/declaration/i);
      expect.soft(words.match(/[\d,]+ (?:lobbying )?(?:filing|report)s?\b/gi), page).toBeNull();
    }
    expect((await text("connections-ia")).match(/[\d,]+ (?:lobbying )?(?:filing|report)s?\b/gi)).toBeNull();
  }, 90_000);

  it("calls a North Carolina client's row with no money a registration", async () => {
    const words = await text("registered-nc");
    expect(words).toContain("None: a registration");
    expect(words).not.toContain("Not reported");
  }, 60_000);
});
