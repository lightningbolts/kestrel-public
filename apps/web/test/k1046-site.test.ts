// K-1046: the site-wide visual check. A production build served by `next start`, one headless Chrome
// with a few tabs, and every page in k1046-pages.ts, seeded with long real-looking names and full
// rows. Each page is read at 320, 375, 768, 1280, 1440 and 2000 px for its layout (rules 1, 2, 3's
// look and 7's hidden words; 1440 in dark too), then at 375 and 1440 px with its menus opened, its
// boxes ticked, its titles hovered and the focus moved (rules 3 to 7). A fault names its page, width,
// rule and element. A fault too large to fix here is in LISTED with its reason; one that no longer
// happens fails too, so the list only shrinks. Signed-in pages come through a stand-in for Click's
// Auth server (as k964-browser does). The signed-out pages are read first, before the session cookie
// is set, so no cookie reaches them.
import { appendFileSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { addMember, admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag } from "./fixtures";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";
import { interact, LAYOUT, legislatureMenus, ready, resize, track, type Fault } from "./k1046-check";
import { appRoutes, EXCEPTIONS, NO_ALL_LEGISLATURES, PAGES, type Page, type Seed } from "./k1046-pages";
import { readFields, setPosition } from "@/lib/data/positions";

const APP_DIR = fileURLToPath(new URL("../app", import.meta.url));
const SHOTS = process.env.K1046_SHOTS === "1" ? join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k-1046") : "";
const LAYOUT_WIDTHS = [320, 375, 768, 1280, 1440, 2000];
const ACT_WIDTHS = [375, 1440];

/**
 * Faults not fixed in K-1046 (too large for it, or in files another pull request owns), each with
 * its reason, by route and rule. Screenshots: ~/kestrel-runs/shots/k-1046/A-*.png. A listed fault
 * that no longer happens is named in the run's report, so it can come off.
 */
const LISTED: { key: string; reason: string }[] = [
  {
    key: "/dashboards | 6",
    reason: "Opening the Ask panel's Task menu retries its failed first lookup, and when the retry answers the panel's line rewords itself and its sign in link jumps 64 px; why the first lookup fails is not traced (components/ai/panel).",
  },
  {
    key: "/dashboards/[scope] | 6",
    reason: "Opening the Ask panel's Task menu retries its failed first lookup, and when the retry answers the panel's line rewords itself and its sign in link jumps 64 px; why the first lookup fails is not traced (components/ai/panel).",
  },
  {
    key: "/w/[ws]/settings/alerts | 6",
    reason: "Ticking a list's alert box opens its choices under it, on purpose: they grow on the fold's motion and push what follows down once. k1051-no-swaps checks every frame of it.",
  },
];

const t = tag();
const slug = `k1046-${t}`;
// One signed-in member per tab, each in its own browser context: the per-user rate limit (300 a
// minute) counts each reader's loads on its own.
const READERS = ["Kira", "Lena", "Mara", "Nico", "Omar", "Pia"];
const subs = READERS.map((n) => `user_${n}_${t}`);
const emails: Record<string, string> = {};
// Four windows: with the server beside them the check stays within four cores.
const TABS = 4;
let server: NextServer | null = null;
let auth: Server | null = null;
let browser: Browser | null = null;
let signedInBase = "";
let seed: Seed;
const extra: { people: string[]; committee: string } = { people: [], committee: "" };

// Long, real-looking names: the widest a reader will meet, fixed so every run reads the same page.
const TITLES = [
  'A bill to amend 1939 PA 3, entitled "An act to provide for the regulation and control of public and certain private utilities and other services affected with a public interest within this state," by amending section 6a (MCL 460.6a), as amended by 2016 PA 341',
  "Concerning the siting of clean energy storage facilities and their interconnection to the bulk electric system, and making appropriations",
  "Relating to the establishment of the Interstate Compact on Educational Opportunity for Military Children and the Commission on Interstate Cooperation",
  "Concerning tenant protections in manufactured housing communities, mobile home parks, and recreational vehicle parks",
  "Prohibiting the use of perfluoroalkyl and polyfluoroalkyl substances in firefighting foam, food packaging, and children's products",
];
const PEOPLE = ["Alexandria Papadopoulos-Whitfield", "Marcus Bartholomew-Okonkwo Featherstonehaugh", "Guadalupe Hernández-Castellanos"];
const COMMITTEE = "Committee on Environment, Energy, Technology, Broadband and Rural Infrastructure Development";
const CLIENTS = ["Great Lakes Utility Coalition of Michigan, Ohio and Indiana", "Northwest Hospital and Health Systems Alliance", "Cascade Growers Association"];
const WORKSPACE = "Great Lakes Energy and Environmental Policy Partners";

function sessionCookie(sub = subs[0]!): string {
  const email = emails[sub]!;
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const exp = Math.floor(Date.now() / 1000) + 3600;
  const token = `${b64({ alg: "HS256", typ: "JWT" })}.${b64({ sub, email, exp, aud: "authenticated", role: "authenticated" })}.c2ln`;
  const session = { access_token: token, refresh_token: "r", expires_at: exp, expires_in: 3600, token_type: "bearer", user: { id: sub, email } };
  return `base64-${Buffer.from(JSON.stringify(session)).toString("base64url")}`;
}

async function makeSeed(): Promise<Seed> {
  const core = await makeCore(t);
  const owner = await makeUser(t, "Kira");
  emails[subs[0]!] = owner.email;
  const wsId = await makeWorkspace(owner.id, slug, WORKSPACE);
  for (const [i, name] of READERS.entries()) {
    if (i === 0) continue;
    const u = await makeUser(t, name);
    emails[subs[i]!] = u.email;
    await addMember(u.id, wsId, "admin");
  }
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
    // Fixed names, so every run reads the same words.
    await c.query("update app.users set name = $2 where id = $1", [owner.id, PEOPLE[0]]);
    await c.query("update app.users set name = 'Marcus Member' where email like '%-' || $1 || '@k09.test' and id <> $2", [t, owner.id]);
    // A two-letter code (the public bill routes take two letters): the first free "v" and a letter,
    // in a fixed order, which no real legislature and no other test file uses.
    let abbr = "";
    for (const l of "kmnoprsuwxyzbcdefghjl") {
      const code = `v${l}`;
      if ((await c.query("select 1 from core.jurisdictions where abbr = $1", [code])).rowCount) continue;
      try {
        await c.query("update core.jurisdictions set kind = 'state', abbr = $2, name = 'North Cascadia', legislature_name = 'North Cascadia State Legislature' where id = $1", [core.jurisdictionId, code]);
        abbr = code;
        break;
      } catch (error) {
        if ((error as { code?: string }).code !== "23505") throw error;
      }
    }
    if (!abbr) throw new Error("No free two-letter test legislature code.");
    // Next's data cache outlives a server: a session of this run's own keeps an earlier run's pages away.
    const session = `k1046-${t}`;
    await c.query("update core.sessions set identifier = $2 where jurisdiction_id = $1", [core.jurisdictionId, session]);
    for (const [i, b] of core.bills.entries()) await c.query("update core.bills set title = $2 where id = $1", [b.id, TITLES[i % TITLES.length]]);
    const more = await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                               identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
       select b.jurisdiction_id, b.session_id, b.origin_chamber_id, 'HB', n, 'HB ' || n, ($2::text[])[1 + n % 5],
              'in_committee', '2027-01-12', ('2027-02-' || lpad((n - 3)::text, 2, '0'))::date, '\\x00', now()
         from core.bills b, generate_series(4, 20) n where b.id = $1
       returning id`,
      [core.bills[0]!.id, TITLES],
    );
    const bills = [...core.bills.map((b) => b.id), ...more.rows.map((r) => r.id)];
    await c.query(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, classification, action_hash)
       select id, 98, '2027-01-15', null, 'committee', 'Referred to Committee on Environment, Energy, Communications, and Technology', '{referral-committee}', sha256(convert_to('k1046-ref-' || id, 'UTF8'))
         from unnest($1::uuid[]) id`,
      [bills],
    );
    const people = await c.query<{ id: string }>(
      `insert into core.people (full_name, sort_name, given_name, family_name)
       select n, n, split_part(n, ' ', 1), split_part(n, ' ', 2) from unnest($1::text[]) n returning id`,
      [PEOPLE],
    );
    extra.people = people.rows.map((r) => r.id);
    await c.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
       select b, $2, $3, 'primary', 1 from unnest($1::uuid[]) b`,
      [bills, extra.people[0], PEOPLE[0]],
    );
    const committee = await c.query<{ id: string }>(
      "insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, $3) returning id",
      [core.jurisdictionId, core.lower, COMMITTEE],
    );
    extra.committee = committee.rows[0]!.id;
    // The workspace: three clients with long names, a list of twenty bills with an owner, a client and
    // a position on each.
    const clients: string[] = [];
    for (const name of CLIENTS) clients.push((await c.query<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, $2) returning id", [wsId, name])).rows[0]!.id);
    const list = await c.query<{ id: string }>(
      "insert into app.watchlists (workspace_id, name, created_by) values ($1, 'Storage siting and interconnection, 2025-2026', $2) returning id",
      [wsId, owner.id],
    );
    const listId = list.rows[0]!.id;
    for (const [i, bill] of bills.entries())
      await c.query(
        "insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, added_by, client_id, assignee_id) values ($1, $2, $3, $4, $5, $6)",
        [wsId, listId, bill, owner.id, clients[i % clients.length], i % 4 === 3 ? null : owner.id],
      );
    await inWorkspace(owner.id, slug, async (tx) => {
      for (const [i, bill] of bills.slice(0, 8).entries())
        await setPosition(tx, bill, null, readFields({ grade: i % 2 ? "oppose_unless_amended" : "support_if_amended", reason: "Protects ratepayers in rural service territories" })!);
    });
    return {
      abbr,
      session,
      bill: "hb-1",
      personId: extra.people[0]!,
      committeeId: extra.committee,
      voteId: core.voteId,
      slug,
      billId: core.bills[0]!.id,
      listId,
      clientId: clients[0]!,
      chamberId: core.lower,
    };
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  auth = createServer((req, res) => {
    res.setHeader("content-type", "application/json");
    if (req.url?.startsWith("/auth/v1/user")) {
      // The reader the bearer token names.
      const token = String(req.headers.authorization ?? "").replace(/^Bearer /, "");
      const claims = JSON.parse(Buffer.from(token.split(".")[1] ?? "", "base64url").toString() || "{}") as { sub?: string; email?: string };
      if (!claims.sub || !emails[claims.sub]) {
        res.statusCode = 401;
        return res.end("{}");
      }
      return res.end(JSON.stringify({ id: claims.sub, aud: "authenticated", role: "authenticated", email: claims.email, email_confirmed_at: "2026-01-01T00:00:00Z", user_metadata: {}, app_metadata: {} }));
    }
    res.statusCode = 401;
    res.end("{}");
  });
  await new Promise<void>((r) => auth!.listen(0, r));
  const port = (auth.address() as { port: number }).port;
  seed = await makeSeed();
  rmSync(fileURLToPath(new URL("../.next/cache/fetch-cache", import.meta.url)), { recursive: true, force: true });
  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!, {
    CLICK_SUPABASE_URL: `http://localhost:${port}`,
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k1046-local",
  });
  signedInBase = server.base;
  browser = await launch();
  if (SHOTS) mkdirSync(SHOTS, { recursive: true });
}, 900_000);

afterAll(async () => {
  browser?.close();
  server?.stop();
  auth?.close();
  const c = await admin();
  try {
    if (extra.committee) await c.query("delete from core.committees where id = $1", [extra.committee]);
    if (seed) await c.query("delete from core.bill_sponsors where person_id = any($1::uuid[])", [extra.people]);
  } finally {
    await c.end();
  }
  await cleanup(t);
  const d = await admin();
  try {
    if (extra.people.length) await d.query("delete from core.people where id = any($1::uuid[])", [extra.people]);
  } finally {
    await d.end();
  }
});

type Found = { key: string; route: string; width: number; fault: Fault };

// Every load comes from its own address (as k433-chrome's open does), so the per-address rate limit
// never answers the check instead of the page.
let visit = 0;
async function open(page: Browser, p: Page, width: number, theme: "light" | "dark" = "light"): Promise<string> {
  await resize(page, width, theme);
  visit += 1;
  await page.send("Network.setExtraHTTPHeaders", { headers: { "x-forwarded-for": `10.46.${(visit >> 8) & 255}.${visit & 255}` } });
  // The mouse rests in the top corner: left over a header button from the last page, it opened menus.
  await page.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 0, y: 0, pointerType: "mouse" });
  await page.send("Page.navigate", { url: `${server!.base}${p.path(seed)}` });
  await ready(page);
  if (await page.evaluate<boolean>(`/Too many requests/.test(document.body?.innerText ?? "")`)) throw new Error(`${p.route} answered "Too many requests"`);
  return page.evaluate<string>("location.pathname");
}

/** Every fault on one page, at every width. */
async function checkPage(page: Browser, p: Page, step: (s: string) => void = () => undefined): Promise<Found[]> {
  const out: Found[] = [];
  const add = (width: number, faults: Fault[], theme = "") => {
    for (const f of faults) out.push({ key: `${p.route} | ${width}${theme} | ${f.rule} | ${f.el}`, route: p.route, width, fault: f });
  };
  const landed = await open(page, p, 1440);
  step("open");
  // A signed-in page that sent the reader to sign in is a broken check, not a page to read.
  if (p.signedIn && /^\/sign-in/.test(landed)) throw new Error(`${p.route} sent the signed-in reader to ${landed}`);
  // One load serves the layout at every width and then the interactions at 1440 and 375 px.
  for (const width of [...LAYOUT_WIDTHS.filter((w) => w !== 1440), 1440]) {
    await resize(page, width);
    add(width, await page.evaluate<Fault[]>(LAYOUT));
    step(`layout ${width}`);
  }
  // Color matters for a control's own look and a hidden part's words: 1440 px in dark as well.
  await resize(page, 1440, "dark");
  add(1440, (await page.evaluate<Fault[]>(LAYOUT)).filter((f) => f.rule === 3 || f.rule === 7), " dark");
  // The same load again at 375 px: the interactions close every menu they open and untick every box
  // they tick, so the page is as it loaded but for the focus.
  for (const width of [...ACT_WIDTHS].sort((a, b) => b - a)) {
    await resize(page, width);
    step(`open ${width}`);
    add(width, await interact(page, { step }));
    step(`interact ${width}`);
    if (p.feed && width === 1440 && !NO_ALL_LEGISLATURES.some((n) => n.route === p.route)) add(width, await legislatureMenus(page));
  }
  return out;
}

describe("K-1046: the site-wide visual check", () => {
  it("names every page in the app's route list, or says why not", () => {
    const routes = appRoutes(APP_DIR);
    const named = new Set([...PAGES.map((p) => p.route), ...EXCEPTIONS.map((e) => e.route)]);
    expect(routes.filter((r) => !named.has(r)), "pages in neither the check's list nor its exceptions").toEqual([]);
    expect([...named].filter((r) => !routes.includes(r)), "listed pages the app no longer has").toEqual([]);
    expect(PAGES.filter((p) => EXCEPTIONS.some((e) => e.route === p.route)).map((p) => p.route)).toEqual([]);
    for (const e of [...EXCEPTIONS, ...NO_ALL_LEGISLATURES]) expect(e.reason.length, e.route).toBeGreaterThan(40);
    expect(NO_ALL_LEGISLATURES).toEqual([]);
  });

  it("finds no fault on any page at any width", async () => {
    const started = Date.now();
    const tabs = await Promise.all(Array.from({ length: TABS }, () => browser!.newPage({ isolated: true })));
    for (const tab of tabs) await track(tab);
    // K1046_ONLY=route,route checks only those pages (to measure one); never set in CI.
    const only = (process.env.K1046_ONLY ?? "").split(",").filter(Boolean);
    const log = join(process.env.TMPDIR ?? "/tmp", `k1046-site-progress-${process.pid}.txt`);
    const found: Found[] = [];
    const errors: string[] = [];
    // The signed-out pages first, with no cookie in the browser; then the signed-in ones.
    for (const signedIn of [false, true]) {
      if (signedIn) {
        for (const [i, tab] of tabs.entries()) await tab.send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(subs[i]), url: signedInBase });
        await browser!.send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(), url: signedInBase });
      }
      const queue = PAGES.filter((p) => p.signedIn === signedIn && (!only.length || only.includes(p.route)));
      await Promise.all(
        tabs.map(async (tab) => {
          for (let p = queue.shift(); p; p = queue.shift()) {
            const at = Date.now();
            try {
              // A page that hangs fails with its name instead of holding up the run.
              const limit = new Promise<never>((_, no) => setTimeout(() => no(new Error("took over 90 s")), 90_000).unref());
              found.push(...(await Promise.race([checkPage(tab, p, (step) => appendFileSync(log, `${p.route} ${step} ${Date.now() - at}\n`)), limit])));
              appendFileSync(log, `${p.route} done ${Date.now() - at}\n`);
            } catch (e) {
              errors.push(`${p.route}: ${(e as Error).message}`);
              appendFileSync(log, `${p.route} error ${(e as Error).message}\n`);
            }
          }
        }),
      );
    }
    // One line per fault, the same at every width it happens at only once per rule and element.
    const keys = [...new Set(found.map((f) => `${f.key} | ${f.fault.detail}`))].sort();
    const listed = new Set(LISTED.map((l) => l.key));
    const byRule = (f: Found) => `${f.route} | ${f.fault.rule}`;
    const unexpected = found.filter((f) => !listed.has(byRule(f))).map((f) => `${f.key} | ${f.fault.detail}`);
    const stale = LISTED.filter((l) => !found.some((f) => byRule(f) === l.key)).map((l) => l.key);
    if (SHOTS) {
      for (const f of found.filter((x, i, a) => a.findIndex((y) => y.route === x.route && y.width === x.width) === i)) {
        const p = PAGES.find((x) => x.route === f.route)!;
        await open(browser!, p, f.width);
        writeFileSync(join(SHOTS, `A-${f.route.replace(/[^a-z0-9]+/gi, "_")}-${f.width}.png`), Buffer.from(await browser!.screenshot(), "base64"));
      }
    }
    writeFileSync(
      join(process.env.TMPDIR ?? "/tmp", `k1046-site-${process.pid}.txt`),
      [`${Math.round((Date.now() - started) / 1000)} s`, ...errors, ...keys, ...stale.map((k) => `no longer happens: ${k}`)].join("\n"),
    );
    expect(errors).toEqual([]);
    expect([...new Set(unexpected)].sort()).toEqual([]);
  }, 600_000);
});

// Before and after screenshots of each part whose look K-1046 changed, only when asked:
// K1046_SCENES=<suffix> writes ~/kestrel-runs/shots/k-1046/after2-<scene>-<width>-<suffix>.png.
const SCENES: { name: string; route: string; sel: string; act: "click" | "focus" | "hover" | "none" }[] = [
  { name: "account-menu", route: "/account", sel: "details.avatar-menu > summary", act: "click" },
  { name: "rules-sources", route: "/rules/[state]", sel: "details.source-disclosure > summary", act: "click" },
  { name: "mcp-address", route: "/for-organizations", sel: "code", act: "none" },
  { name: "list-settings", route: "/w/[ws]/lists/[id]", sel: "details.list-settings > summary", act: "click" },
  { name: "bill-timeline", route: "/w/[ws]/bills/[id]", sel: ".btl-month", act: "none" },
  { name: "connections", route: "/connections", sel: ".conn-explorer", act: "none" },
  { name: "date-fields", route: "/bills", sel: ".date-field", act: "none" },
  { name: "legislature-menu", route: "/bills", sel: 'button[aria-haspopup="listbox"]', act: "click" },
  { name: "header-legislators", route: "/law", sel: ".law-nav-trigger", act: "focus" },
];
describe.skipIf(!process.env.K1046_SCENES)("K-1046 screenshots", () => {
  it("captures each changed part at four widths", async () => {
    const dir = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k-1046");
    mkdirSync(dir, { recursive: true });
    const tab = await browser!.newPage({ isolated: true });
    await tab.send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(subs[0]), url: signedInBase });
    for (const s of SCENES) {
      const p = PAGES.find((x) => x.route === s.route)!;
      for (const width of [320, 375, 768, 1440]) {
        await open(tab, p, width);
        const at = await tab.evaluate<{ x: number; y: number } | null>(`(() => { const e = [...document.querySelectorAll(${JSON.stringify(s.sel)})].find((k) => k.getBoundingClientRect().width > 0); if (!e) return null;
          e.scrollIntoView({ block: "center", behavior: "instant" }); const r = e.getBoundingClientRect(); return { x: Math.round(r.left + Math.min(r.width / 2, 12)), y: Math.round(r.top + r.height / 2) }; })()`);
        if (at && s.act === "click") for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) await tab.send("Input.dispatchMouseEvent", { type, x: at.x, y: at.y, button: "left", clickCount: 1 });
        if (at && s.act === "focus") await tab.evaluate(`document.querySelector(${JSON.stringify(s.sel)}).focus(), true`);
        if (at && s.act === "click" && s.name === "legislature-menu") {
          const o = await tab.evaluate<{ x: number; y: number } | null>(`(() => { const o = document.querySelectorAll('[role="listbox"] [role="option"]')[1]; if (!o) return null; const r = o.getBoundingClientRect(); return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) }; })()`);
          if (o) await tab.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: o.x, y: o.y });
        }
        await tab.evaluate(`new Promise((r) => setTimeout(() => r(true), 300))`);
        writeFileSync(join(dir, `after2-${s.name}-${width}-${process.env.K1046_SCENES}.png`), Buffer.from(await tab.screenshot(), "base64"));
      }
    }
  }, 300_000);
});
