// K-978 (decision 0875) in a real browser: the state lobbying pages, a Colorado bill (public and in a
// workspace), search and Connections at four widths. Nothing scrolls sideways, every menu and every
// folded part opens, the buttons of a row are one height, and ten fast clicks on the bill's pager move
// nothing. The rows are K-959's fixtures through the real loader and rollup (k978-state-setup.ts).
// K978_SHOTS=1 also saves every page to ~/kestrel-runs/shots/k978/.
import { createServer, type Server } from "node:http";
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { STATES_DB } from "./k978-state-setup";
import { makeUser, makeWorkspace, tag } from "./fixtures";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${STATES_DB}`;
process.env.KESTREL_BILLING_DATABASE_URL = `postgres://kestrel_billing:kestrel_billing@${host}:5432/${STATES_DB}`;
const WIDTHS = [320, 375, 768, 1440];
const SHOTS = process.env.K978_SHOTS === "1";
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k978");
const t = tag();
let db: Client;
let auth: Server | null = null;
let server: NextServer | null = null;
let browser: Browser | null = null;
let cookie = "";
let busy = "";
const paths: Record<string, string> = {};
const b = () => browser!;
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${STATES_DB}` });
  await db.connect();
  const user = await makeUser(t, "Sam");
  const slug = `k978-${t}`;
  await makeWorkspace(user.id, slug, "K-978 workspace");
  const subject = `user_Sam_${t}`;
  auth = createServer((req, res) => {
    let sub = "";
    try {
      sub = JSON.parse(Buffer.from((req.headers.authorization ?? "").split(".")[1] ?? "", "base64url").toString()).sub ?? "";
    } catch {
      sub = "";
    }
    res.setHeader("content-type", "application/json");
    if (req.url?.startsWith("/auth/v1/user") && sub === subject) {
      res.end(JSON.stringify({ id: sub, aud: "authenticated", role: "authenticated", email: user.email, email_confirmed_at: "2026-01-01T00:00:00Z", user_metadata: {}, app_metadata: {} }));
      return;
    }
    res.statusCode = 401;
    res.end(JSON.stringify({ error: "unknown session" }));
  });
  await new Promise<void>((r) => auth!.listen(0, r));
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const exp = Math.floor(Date.now() / 1000) + 3600;
  const token = `${b64({ alg: "HS256", typ: "JWT" })}.${b64({ sub: subject, email: user.email, exp, aud: "authenticated", role: "authenticated" })}.c2ln`;
  cookie = `base64-${b64({ access_token: token, refresh_token: "r", expires_at: exp, expires_in: 3600, token_type: "bearer", user: { id: subject, email: user.email } })}`;

  const one = async <T extends object>(sql: string) => (await db.query<T>(sql)).rows[0]!;
  const id = (abbr: string) => `ocd-jurisdiction/country:us/state:${abbr}/government`;
  const named = await one<{ id: string; path: string }>(
    `select b.id, 'hb-' || b.base_number as path from core.bills b join core.lobby_org_bills ob on ob.bill_id = b.id
      where ob.jurisdiction_id = '${id("co")}' group by b.id order by count(*) desc limit 1`,
  );
  busy = named.id;
  for (const abbr of ["co", "il", "tx"]) {
    paths[`overview-${abbr}`] = `/lobbying?j=${abbr}&period=2026`;
    const org = await one<{ id: string }>(
      `select org_id as id from core.lobby_org_periods where jurisdiction_id = '${id(abbr)}' and name not like 'Busy%' order by bills desc, spend_low desc nulls last, name limit 1`,
    );
    paths[`org-${abbr}`] = `/lobbying/orgs/${org.id}`;
    const filer = await one<{ key: string }>(
      `select filer_key as key from core.lobby_filer_summaries where jurisdiction_id = '${id(abbr)}' and filer_key <> 'co-9780' order by bill_count desc, reports desc, filer_key limit 1`,
    );
    paths[`filer-${abbr}`] = `/lobbying/lobbyists/${filer.key}`;
  }
  const both = await one<{ id: string }>("select org_id as id from core.lobby_reports where source_key = 'k978:wa'");
  paths["org-two-places"] = `/lobbying/orgs/${both.id}`;
  // 25 bills, so bars; years with no figure; and one report behind most of a year (k978_state_seed.py).
  const chart = await one<{ id: string }>("select id from core.orgs where normalized_name = 'busy chart client'");
  paths["org-chart"] = `/lobbying/orgs/${chart.id}`;
  paths["overview-wa"] = "/lobbying?period=2026";
  paths["bill-public"] = `/bills/co/2026A/${named.path}`;
  paths["bill-workspace"] = `/w/${slug}/bills/${busy}`;
  paths["connections-bill"] = `/connections?kind=bill&id=${busy}`;
  // The site's data cache on disk outlives a test's server: another test's list of legislatures has no
  // Colorado, and an earlier run's bill address has an old id. Start from an empty one (as K-895 does).
  rmSync(fileURLToPath(new URL("../.next/cache/fetch-cache", import.meta.url)), { recursive: true, force: true });
  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!, {
    CLICK_SUPABASE_URL: `http://localhost:${(auth.address() as { port: number }).port}`,
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k978-local",
  });
  browser = await launch();
}, 900_000);

afterAll(async () => {
  browser?.close();
  server?.stop();
  auth?.close();
  await db?.end();
});

async function open(name: string, width: number): Promise<void> {
  const path = paths[name]!;
  if (path.startsWith("/w/")) await b().send("Network.setCookie", { name: "sb-localhost-auth-token", value: cookie, url: server!.base });
  else await b().send("Network.clearBrowserCookies");
  await b().open(server!.base + path, { width });
  if (!name.startsWith("bill-")) return;
  try {
    await b().until(`document.querySelectorAll("#lobbying tbody tr").length > 0 && document.querySelector("#lobbying").getAttribute("aria-busy") === "false"`);
  } catch {
    throw new Error(`no lobbying rows at ${path}: ${await b().evaluate<string>(`location.href + " | " + document.title + " | " + (document.querySelector("#lobbying")?.innerText ?? "no section, " + document.querySelector("main")?.innerText).slice(0, 400)`)}`);
  }
}

async function shot(name: string, selector: string | null = null, tall = 2600): Promise<void> {
  if (!SHOTS) return;
  mkdirSync(SHOT_DIR, { recursive: true });
  const box = await b().evaluate<{ y: number; h: number; w: number }>(
    `(() => { const e = ${selector ? `document.querySelector(${JSON.stringify(selector)})` : "null"}; const r = e?.getBoundingClientRect();
       return { y: r ? Math.max(0, r.top + scrollY - 24) : 0, h: Math.min(${tall}, r ? r.height + 48 : document.documentElement.scrollHeight), w: innerWidth }; })()`,
  );
  const r = await b().send<{ data: string }>("Page.captureScreenshot", {
    format: "png", captureBeyondViewport: true, clip: { x: 0, y: box.y, width: box.w, height: box.h, scale: 1 },
  });
  writeFileSync(join(SHOT_DIR, `${name}.png`), Buffer.from(r.data, "base64"));
}

/**
 * What spills past the right edge, by name, outside a box that scrolls on its own. Measured against
 * the page's own width: on a phone, innerWidth grows with whatever spills, so it never shows a spill.
 */
const SPILL = `(() => {
  const wide = document.documentElement.clientWidth;
  if (document.documentElement.scrollWidth <= wide) return [];
  return [...document.querySelectorAll("body *")].filter((e) => e.getBoundingClientRect().right > wide + 1).slice(0, 5)
    .map((e) => e.tagName + "." + e.className + ": " + (e.textContent ?? "").slice(0, 40));
})()`;
/** Rows of buttons whose heights differ. */
const UNEVEN = `[...document.querySelectorAll("main .pager-links, main .actions, main .bill-search")].filter((row) => {
  const h = [...row.querySelectorAll(":scope > .btn, :scope > a, :scope > button, :scope > input")].map((e) => Math.round(e.getBoundingClientRect().height)).filter(Boolean);
  return new Set(h).size > 1;
}).map((row) => row.className + ": " + [...row.children].map((e) => e.textContent + "=" + Math.round(e.getBoundingClientRect().height)).join(", "))`;
const OPEN_ALL = `document.querySelectorAll("main details:not([open])").forEach((d) => { d.open = true; })`;

const PAGES = [
  "overview-co", "overview-il", "overview-tx", "org-co", "org-il", "org-tx", "org-two-places",
  "org-chart", "overview-wa",
  "filer-co", "filer-il", "filer-tx", "bill-public", "bill-workspace", "connections-bill",
];

describe("state lobbying in a browser", () => {
  for (const name of PAGES) {
    it(`${name} fits at every width with everything open`, async () => {
      for (const width of WIDTHS) {
        await open(name, width);
        if (name === "connections-bill") await b().until(`document.body.textContent.includes("Busy Bill Client")`);
        expect(await b().evaluate<string[]>(SPILL), `${width}`).toEqual([]);
        expect(await b().evaluate<string[]>(UNEVEN), `${width}`).toEqual([]);
        // A range under the year never pushes the pay column out of view on a phone.
        if (name.startsWith("filer-")) {
          expect(await b().evaluate<boolean>(`(() => { const t = document.querySelector(".lobby-clients"); return t.getBoundingClientRect().right <= document.documentElement.clientWidth; })()`), `clients at ${width}`).toBe(true);
        }
        const section = name.startsWith("bill-") ? "#lobbying" : null;
        await shot(`${name}-${width}`, section);
        await b().evaluate(OPEN_ALL);
        await wait(60);
        expect(await b().evaluate<string[]>(SPILL), `${width}, open`).toEqual([]);
        if (!name.startsWith("connections")) await shot(`${name}-${width}-open`, section);
        // The bill page and the explorer have older native titles of their own; these are the lobbying parts.
        if (name.startsWith("connections")) continue;
        expect(await b().evaluate<string[]>(`[...document.querySelectorAll("${section ? `${section} [title]` : "main [title]"}")].filter((e) => !e.closest("svg, iframe")).map((e) => e.outerHTML.slice(0, 80))`), `${width}`).toEqual([]);
      }
    }, 90_000);
  }

  // K-1049 (decision 0918): the stacked lines became one that opens onto each place's source.
  it("folds two places' sources into one line of every section, which opens onto both and moves nothing above it", async () => {
    for (const width of WIDTHS) {
      await open("org-chart", width);
      const heads = await b().evaluate<{ lines: number; left: number; right: number }[]>(
        `[...document.querySelectorAll("main .section-head:has(.source-list)")].map((head) => {
           const line = head.querySelector(".source-list");
           const a = head.getBoundingClientRect();
           const parts = [...line.querySelector("summary").children].map((e) => e.getBoundingClientRect());
           return { lines: (line.querySelector("summary") ?? line).textContent.split("As of ").length - 1, left: Math.min(...parts.map((r) => r.left)) - a.left, right: a.right - Math.max(...parts.map((r) => r.right)) };
         })`,
      );
      expect(heads, `${width}`).toHaveLength(6);
      for (const h of heads) {
        expect(h.lines, `${width}`).toBe(1);
        // At the right edge of its heading's line on a wide window, and at the left under it on a narrow one.
        expect(Math.abs(width > 1024 ? h.right : h.left), `${width}`).toBeLessThanOrEqual(1);
        expect(Math.min(h.left, h.right), `${width}`).toBeGreaterThanOrEqual(-1);
      }
      const opened = await b().evaluate<{ before: number; after: number; names: string[] }>(`(async () => {
        const d = document.querySelector("main .source-list details");
        const at = () => d.closest("section").getBoundingClientRect().top + scrollY;
        const before = at();
        d.querySelector("summary").click();
        await new Promise((r) => setTimeout(r, 500));
        return { before, after: at(), names: [...d.querySelectorAll("li")].map((e) => e.textContent.split(":")[0]) };
      })()`);
      expect(opened.after, `${width}`).toBe(opened.before);
      expect(opened.names.length, `${width}`).toBe(2);
      expect(await b().evaluate<string[]>(SPILL), `${width}, sources open`).toEqual([]);
    }
  }, 60_000);

  it("opens every filter menu of the overview without spilling", async () => {
    for (const width of WIDTHS) {
      for (const place of ["overview-co", "overview-tx"]) {
        await open(place, width);
        await b().evaluate(`document.querySelectorAll("details.bill-fold").forEach((d) => { d.open = true; })`);
        const n = await b().evaluate<number>(`document.querySelectorAll("#lobby-search [aria-haspopup]").length`);
        expect(n).toBeGreaterThan(1);
        for (let i = 0; i < n; i++) {
          await b().evaluate(`document.querySelectorAll("#lobby-search [aria-haspopup]")[${i}].click()`);
          await wait(120);
          expect(await b().evaluate<string[]>(SPILL), `${place} ${width} menu ${i}`).toEqual([]);
          if (i === 0) await shot(`${place}-${width}-menu`, null, 900);
          await b().key("Escape");
        }
      }
    }
  }, 120_000);

  it("names the state in the connections tree and table", async () => {
    for (const width of WIDTHS) {
      for (const view of ["Tree", "Table"]) {
        await open("connections-bill", width);
        await b().until(`document.body.textContent.includes("Busy Bill Client")`);
        await b().evaluate(`[...document.querySelectorAll("main button")].find((e) => e.textContent.trim() === "${view}").click()`);
        await b().until(`document.querySelector("main").innerText.includes("Lobbied in Colorado")`);
        await wait(150);
        expect(await b().evaluate<string[]>(SPILL), `${view} ${width}`).toEqual([]);
        await shot(`connections-${view.toLowerCase()}-${width}`, null, 1900);
      }
    }
  }, 90_000);

  it("shows the state in the search results", async () => {
    paths.search = "/";
    for (const width of WIDTHS) {
      await open("search", width);
      const found = await b().evaluate<{ groups: { kind: string; items: { context: string }[] }[] }>(
        `fetch("/api/search?q=${encodeURIComponent("Busy Bill Client 01")}").then((r) => r.json())`,
      );
      const items = found.groups.find((g) => g.kind === "lobbying")!.items;
      expect(items[0]!.context).toBe("Lobbying in Colorado");
      await b().until(`(() => { if (document.querySelector("dialog.search[open]")) return true; document.querySelector('[aria-keyshortcuts="/ Meta+K Control+K"]')?.click(); return false; })()`, 15_000);
      await b().evaluate(`document.querySelector("dialog.search input").focus()`);
      await b().send("Input.insertText", { text: "Busy Bill Client 01" });
      await b().until(`document.querySelector("dialog.search [role=listbox]")?.textContent.includes("Lobbying in Colorado")`, 15_000);
      await shot(`search-${width}`, null, 900);
      expect(await b().evaluate<string[]>(SPILL), `${width}`).toEqual([]);
    }
  }, 60_000);

  it("moves nothing on ten fast clicks of the bill's pager", async () => {
    for (const name of ["bill-public", "bill-workspace"]) {
      await open(name, 1440);
      const link = (label: string) => `[...document.querySelectorAll("#lobbying .pager-links > :is(a, span.btn)")].find((e) => e.textContent.trim() === "${label}")`;
      const places = `JSON.stringify([...document.querySelectorAll("#lobbying .pager-links > *, #lobbying-h, #lobbying th")].map((e) => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top)]; }).concat([[0, Math.round(scrollY)]]))`;
      await b().evaluate(`document.querySelector("#lobbying").scrollIntoView()`);
      const before = await b().evaluate<string>(places);
      const seen = new Set<string>();
      for (let i = 0; i < 10; i++) {
        await b().evaluate(`(${link(i % 4 < 2 ? "Next" : "Previous")})?.click?.()`);
        seen.add(await b().evaluate<string>(places));
        await wait(15);
      }
      await b().until(`document.querySelector("#lobbying").getAttribute("aria-busy") === "false"`);
      seen.add(await b().evaluate<string>(places));
      expect([...seen], name).toEqual([before]);
    }
  }, 60_000);
});
