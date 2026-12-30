// K-1049 (decision 0918) in a real browser: /lobbying and /rules with every legislature, and an
// organization that reports in several places, at four widths, light and dark. Nothing spills sideways,
// the menu goes to a place and back to all, a list being loaded moves nothing, and opening the sources
// leaves its section where it was. The lobbying rows are the recorded states' (k978-state-setup.ts); the
// rules are made up here and removed after. K1049_SHOTS=1 also saves every view to
// ~/kestrel-runs/shots/k-1049/.
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { STATES_DB } from "./k978-state-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const WIDTHS = [320, 375, 768, 1440];
const THEMES = ["light", "dark"] as const;
const SHOTS = process.env.K1049_SHOTS === "1";
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k-1049");
const CODES: [string, string, string, string, string, number][] = [
  ["wac", "wa", "Washington Administrative Code", "WAC", "wa-wac", 81234],
  ["cfr", "us", "Code of Federal Regulations", "CFR", "us-cfr", 221987],
];
let db: Client;
let server: NextServer | null = null;
let browser: Browser | null = null;
const paths: Record<string, string> = {
  "lobbying-all": "/lobbying",
  "lobbying-search": "/lobbying?q=evergreen",
  "lobbying-none": "/lobbying?q=zzzz-nothing",
  "lobbying-short": "/lobbying?q=---",
  "rules-old-link": "/rules?stage=final",
  "rules-all": "/rules",
  "rules-search": "/rules?title=salmon",
  "rules-one": "/rules?state=wa",
};
const VIEWS = [...Object.keys(paths), "org", "lobbyist"];
const b = () => browser!;
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const jid = "(select id from core.jurisdictions where abbr = $1 order by kind <> 'state', id limit 1)";

async function unseed() {
  await db.query("delete from core.rule_filings where source_key like 'k1049b:%'");
  await db.query("delete from core.rule_codes where code = any($1)", [CODES.map((c) => c[0])]);
  await db.query("delete from ingest.runs where code_version = 'k1049b'");
}

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${STATES_DB}` });
  await db.connect();
  await unseed();
  for (const [code, abbr, name, short, source, count] of CODES) {
    await db.query(
      `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url, section_count)
       values ($2, ${jid}, $3, $4, $5, 'America/New_York', 'https://example.test/', $6)`,
      [abbr, code, name, short, source, count],
    );
    for (const adapter of [source, abbr === "wa" ? "wa-wsr" : "us-fr"]) {
      await db.query(
        `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version) values ($2, ${jid}, 'live', 'succeeded', now() - interval '3 hours', 'k1049b')`,
        [abbr, adapter],
      );
    }
    await db.query(
      `insert into core.rule_filings (jurisdiction_id, comments_close_on, document_number, kind, source_kind, title, filed_on, published_on, source_url, source_key, content_hash)
       select ${jid}, case when g % 2 = 1 then current_date + 30 end, case when $1 = 'wa' then '26-24-' else '2026-24' end || lpad(g::text, 3, '0'), case when g % 3 = 0 then 'final' else 'proposed' end, 'Rule',
              case g % 4 when 0 then 'Salmon recovery grants' when 1 then 'Commercial driver training and licensing requirements for instructors, schools and third-party testers'
                         when 2 then 'Air quality' else 'Hospital staffing plans' end,
              current_date - g, current_date - g + 1, 'https://example.test/' || g, 'k1049b:' || $1 || g, 'x' from generate_series(1, 40) g`,
      [abbr],
    );
  }
  paths.org = `/lobbying/orgs/${(await db.query<{ id: string }>("select org_id as id from core.lobby_org_periods group by 1 having count(distinct jurisdiction_id) >= 3 limit 1")).rows[0]!.id}`;
  // A lobbyist whose clients the source prints in capitals.
  const caps = await db.query<{ key: string }>(
    `select r.filer_key as key from core.lobby_reports r where r.client_name_raw = upper(r.client_name_raw) and r.client_name_raw ~ '[A-Z]{4}'
      and r.filer_key like 'co-%' group by 1 order by count(distinct r.client_name_raw) desc limit 1`,
  );
  paths.lobbyist = `/lobbying/lobbyists/${encodeURIComponent(caps.rows[0]!.key)}`;
  // Another test's answers outlive its server in the site's cache on disk (as in K-978 and K-895).
  rmSync(fileURLToPath(new URL("../.next/cache/fetch-cache", import.meta.url)), { recursive: true, force: true });
  server = await startNext(`postgres://kestrel_web:kestrel_web@${host}:5432/${STATES_DB}`, `postgres://kestrel_billing:kestrel_billing@${host}:5432/${STATES_DB}`);
  browser = await launch();
}, 900_000);
afterAll(async () => {
  browser?.close();
  server?.stop();
  if (db) await unseed();
  await db?.end();
});

const open = (path: string, width: number, theme: "light" | "dark" = "light") => b().open(server!.base + path, { width, theme });
async function shot(name: string, tall = 3000) {
  if (!SHOTS) return;
  mkdirSync(SHOT_DIR, { recursive: true });
  const box = await b().evaluate<{ w: number; h: number }>(`({ w: innerWidth, h: Math.min(${tall}, document.documentElement.scrollHeight) })`);
  const r = await b().send<{ data: string }>("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y: 0, width: box.w, height: box.h, scale: 1 } });
  writeFileSync(join(SHOT_DIR, `${name}.png`), Buffer.from(r.data, "base64"));
}
/** What spills past the right edge of the page. */
const SPILL = `(() => {
  const wide = document.documentElement.clientWidth;
  if (document.documentElement.scrollWidth <= wide) return [];
  return [...document.querySelectorAll("body *")].filter((e) => e.getBoundingClientRect().right > wide + 1).slice(0, 5)
    .map((e) => e.tagName + "." + e.className + ": " + (e.textContent ?? "").slice(0, 40));
})()`;
/** Cells whose words run into the next column, and headings and places broken inside a word. */
const CRAMPED = `(() => {
  const box = (e) => { const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect(); };
  const cells = [...document.querySelectorAll("main table")]
    .filter((t) => getComputedStyle(t.querySelector("tbody td") ?? t).display === "table-cell") // not one stacked for a phone
    .flatMap((t) => [...t.querySelectorAll("th, td")]);
  const into = cells.filter((c) => c.nextElementSibling && box(c).right > c.nextElementSibling.getBoundingClientRect().left + 0.5);
  const broken = cells.filter((c) => (c.tagName === "TH" || c.dataset.label === "Legislature") && !c.textContent.trim().includes(" ") && box(c).height > 1.7 * parseFloat(getComputedStyle(c).fontSize));
  return [...into, ...broken].slice(0, 5).map((c) => c.textContent.slice(0, 40));
})()`;
const MENU = "document.querySelector('.filter-fields .sel:not(.sel-static) > button')";
const openMenu = async () => {
  await b().evaluate("document.querySelectorAll('details.bill-fold').forEach((d) => { d.open = true; })");
  await b().until(`!!${MENU}`, 20_000);
  await b().evaluate(`${MENU}.click()`);
  await b().until("document.querySelectorAll('.filter-fields [role=option]').length > 1", 5000);
  await wait(300);
};
const options = () => b().evaluate<string[]>("[...document.querySelectorAll('.filter-fields [role=option]')].map((o) => o.textContent.trim())");
const choose = (label: string) =>
  b().evaluate(`[...document.querySelectorAll('.filter-fields [role=option]')].find((o) => o.textContent.trim() === ${JSON.stringify(label)}).click()`);

describe("every view at every width, light and dark", () => {
  it.each(VIEWS)("%s fits, folded and open", async (name) => {
    for (const theme of THEMES) {
      for (const width of WIDTHS) {
        const at = `${name} ${width} ${theme}`;
        await open(paths[name]!, width, theme);
        expect(await b().evaluate<string[]>(SPILL), at).toEqual([]);
        expect(await b().evaluate<string[]>(CRAMPED), at).toEqual([]);
        await shot(`${name}-${width}-${theme}`);
        const moved = await b().evaluate<number[]>(`(async () => {
          const lists = [...document.querySelectorAll("main .source-list details")];
          const at = () => lists.map((d) => d.closest("section, header, main").getBoundingClientRect().top + scrollY);
          if (!lists.length) return [];
          const before = at()[0];
          lists[0].querySelector("summary").click();
          await new Promise((r) => setTimeout(r, 400));
          return [at()[0] - before];
        })()`);
        for (const by of moved) expect(by, `${at}, sources open`).toBe(0);
        expect(await b().evaluate<string[]>(SPILL), `${at}, sources open`).toEqual([]);
        if (moved.length > 0) await shot(`${name}-${width}-${theme}-sources`, 1100);
      }
    }
  }, 180_000);
});

describe("the legislature menu", () => {
  it.each([
    ["lobbying", "Colorado", "?j=co"],
    ["rules", "Washington", "?state=wa"],
  ])("on /%s starts at All legislatures, goes to one place and comes back", async (page, place, search) => {
    for (const theme of THEMES) {
      for (const width of WIDTHS) {
        const at = `${page} ${width} ${theme}`;
        await open(`/${page}`, width, theme);
        await openMenu();
        expect((await options())[0], at).toBe("All legislatures");
        expect(await b().evaluate<string>("document.querySelector('.filter-fields [role=option][aria-selected=true]').textContent.trim()"), at).toBe("All legislatures");
        expect(await b().evaluate<string[]>(SPILL), at).toEqual([]);
        await shot(`${page}-menu-${width}-${theme}`, 1000);
        await choose(place);
        await b().until(`location.search === ${JSON.stringify(search)}`, 15_000);
        await b().until(`document.querySelector('.list-panel')?.getAttribute('aria-busy') !== 'true' && !!${MENU} && ${MENU}.textContent.includes(${JSON.stringify(place)})`, 15_000);
        await openMenu();
        await choose("All legislatures");
        await b().until("!/(state|j)=[a-z]{2}(&|$)/.test(location.search)", 15_000);
        await b().until(`!!document.querySelector(${JSON.stringify(page === "lobbying" ? "#places-h" : "#rule-codes-h")})`, 15_000);
      }
    }
  }, 180_000);
});
