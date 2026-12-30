// K-943 (decision 0844): screenshots of the connections explorer with lobbying and rules, at the
// four widths the owner asks for and in both themes: a busy bill (ranked, capped, "+N more"), an
// organization, a rulemaking, and an agency. Reads a real production build through the K-433 harness,
// as k892-connections-screenshots does, and writes the images to ~/kestrel-runs/shots/K-943/.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DASHBOARD_DB } from "./dashboards-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";
import { fillBillSummaries } from "./k976-summaries";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const WEB = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;
const BILLING = `postgres://kestrel_billing:kestrel_billing@${host}:5432/${DASHBOARD_DB}`;
const ADMIN = `postgres://kestrel:kestrel@${host}:5432/${DASHBOARD_DB}`;
const WA = "ocd-jurisdiction/country:us/state:wa/government";
const US = "ocd-jurisdiction/country:us/government";

const RECORD_SCRIPT = `(() => {
  window.__conn = { arcs: [], texts: [] };
  const orig = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (type, ...args) {
    const ctx = orig.call(this, type, ...args);
    if (type !== "2d" || !ctx || typeof ctx.arc !== "function") return ctx;
    const rec = window.__conn;
    return new Proxy(ctx, {
      get(t, prop) {
        if (prop === "arc") return (x, y, r, ...rest) => { rec.arcs.push({ x, y, r }); return t.arc(x, y, r, ...rest); };
        if (prop === "fillText") return (text, x, y, ...rest) => { rec.texts.push({ text, x, y }); return t.fillText(text, x, y, ...rest); };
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
const ids = { bill: "", org: "", rulemaking: "", agency: "" };
const b = () => browser!;

/** The whole page, not only the viewport, so the web below the controls is in the picture. */
async function fullPage(): Promise<string> {
  const size = await b().evaluate<{ w: number; h: number }>(
    "({ w: document.documentElement.clientWidth, h: Math.min(6000, document.documentElement.scrollHeight) })",
  );
  const r = await b().send<{ data: string }>("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: true,
    clip: { x: 0, y: 0, width: size.w, height: size.h, scale: 1 },
  });
  return r.data;
}

async function settle(): Promise<void> {
  await b().until(`document.querySelector('canvas.conn-canvas') && (window.__conn?.arcs?.length ?? 0) > 0`, 30_000);
  await b().until(
    `(() => {
      const arcs = window.__conn?.arcs ?? [];
      if (!arcs.length) return false;
      const best = arcs.reduce((a, c) => (a && a.r > c.r ? a : c), null);
      const key = JSON.stringify([Math.round(best.x), Math.round(best.y), Math.round(best.r), arcs.length > 0]);
      if (window.__arcKey === key) return true;
      window.__arcKey = key;
      return false;
    })()`,
    30_000,
  );
}

const ORGS = [
  "Washington Farm Bureau", "Association of Washington Business", "Washington State Labor Council",
  "Puget Sound Energy", "Washington Environmental Council", "Washington Realtors", "Climate Solutions",
  "Avista Corporation", "Washington Research Council", "Seattle Chamber of Commerce",
  "Washington Conservation Action", "Northwest Energy Coalition", "Washington Public Utility Districts Association",
  "Renewable Northwest",
];

beforeAll(async () => {
  const c = new Client({ connectionString: ADMIN });
  await c.connect();
  try {
    ids.bill = (await c.query<{ id: string }>(`select id from core.bills where jurisdiction_id = $1 and identifier = 'HB 1001'`, [WA])).rows[0]!.id;
    const bill2 = (await c.query<{ id: string }>(`select id from core.bills where jurisdiction_id = $1 and identifier <> 'HB 1001' order by identifier limit 1`, [WA])).rows[0]!.id;
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'federal', 'United States', 'us', 'America/New_York', 'Congress') on conflict (id) do nothing`,
      [US],
    );
    const orgIds: string[] = [];
    for (const name of ORGS) {
      orgIds.push((await c.query<{ id: string }>(
        `insert into core.orgs (name, normalized_name) values ($1, lower($1))
         on conflict (normalized_name) do update set name = excluded.name returning id`,
        [name],
      )).rows[0]!.id);
    }
    ids.org = orgIds[0]!;
    for (let i = 0; i < orgIds.length; i++) {
      const filings = Array.from({ length: Math.max(1, 9 - i) }, (_, k) => ({
        start: `2026-${String(10 - Math.min(k, 9)).padStart(2, "0")}-01`, filer: i % 2 ? "Gordon Thomas Honeywell" : "Strategies 360",
        key: i % 2 ? "pdc-GORDTHH" : "pdc-STRAT360", url: `https://www.pdc.wa.gov/reports/${1000 + i * 10 + k}`,
      }));
      for (const billId of i === 0 ? [ids.bill, bill2] : [ids.bill]) {
        await c.query(
          `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
           values ($1, $2, $3, '2026-01-01', '2026-01-01', '2026-12-31', 1, $4, $5) on conflict do nothing`,
          [orgIds[i], billId, WA, filings.length, JSON.stringify(filings)],
        );
      }
    }
    await fillBillSummaries(c, [ids.bill, bill2]);
    await c.query(
      `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, reports, filers, bills, filer_list)
       values ($1, $2, '2026-01-01', '2026-12-31', $3, 182000, 'pdc-l2', 24, 2, 2, $4) on conflict do nothing`,
      [ids.org, WA, ORGS[0], JSON.stringify([
        { key: "pdc-STRAT360", name: "Strategies 360", amount: 120000 },
        { key: "pdc-GORDTHH", name: "Gordon Thomas Honeywell", amount: 62000 },
      ])],
    );
    await c.query(
      `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count, agencies, filings)
       values ($1, $2, $3, '2026-01-01', '2026-01-01', 24, 2, $4, '[]') on conflict do nothing`,
      [ids.org, ORGS[0], [WA, US], JSON.stringify([{ j: "us", name: "Environmental Protection Agency (EPA)", reports: 6 }, { j: "us", name: "Agriculture, Dept of (USDA)", reports: 4 }])],
    );
    for (const [key, name] of [["pdc-STRAT360", "Strategies 360"], ["pdc-GORDTHH", "Gordon Thomas Honeywell"]] as const) {
      await c.query(
        `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills)
         values ($1, $2, $3, '2026-01-01', '2026-01-01', 30, 1, $4) on conflict do nothing`,
        [key, WA, name, JSON.stringify([{ billId: ids.bill, last: "2026-01-01", reports: 9 }])],
      );
    }
    await c.query(
      `insert into core.agencies (jurisdiction_id, name, normalized_name) values ($1, 'Environmental Protection Agency', 'environmental protection agency')
       on conflict do nothing`,
      [US],
    );
    // Sign-ins on HB 1001: pro, con, and mixed.
    const hearing = await c.query<{ id: string; item: string }>(
      `select h.id, hi.id as item from core.hearing_items hi join core.hearings h on h.id = hi.hearing_id where hi.bill_id = $1 limit 1`,
      [ids.bill],
    );
    let item = hearing.rows[0]?.item;
    if (!item) {
      const bill = await c.query<{ session_id: string; origin_chamber_id: string }>("select session_id, origin_chamber_id from core.bills where id = $1", [ids.bill]);
      const h = await c.query<{ id: string }>(
        `insert into core.hearings (jurisdiction_id, session_id, chamber_id, kind, starts_at, status, source_key, content_hash)
         values ($1, $2, $3, 'committee', '2026-01-20 13:30-08', 'held', 'k943-shot', '\\x01') returning id`,
        [WA, bill.rows[0]!.session_id, bill.rows[0]!.origin_chamber_id],
      );
      item = (await c.query<{ id: string }>(
        `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing') returning id`,
        [h.rows[0]!.id, ids.bill],
      )).rows[0]!.id;
    }
    const signIns: [number, string][] = [[0, "pro"], [0, "pro"], [4, "con"], [6, "pro"], [6, "con"], [10, "pro"]];
    for (let k = 0; k < signIns.length; k++) {
      const [i, position] = signIns[k]!;
      await c.query(
        `insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode, source_key) values ($1, $2, $3, $4, 'testify', $5)
         on conflict do nothing`,
        [item, ids.bill, orgIds[i], position, `k943-shot-${k}`],
      );
    }
    // A Washington agency's rulemaking that follows from HB 1001, rests on an RCW, and amends a WAC section.
    ids.agency = (await c.query<{ id: string }>(
      `insert into core.agencies (jurisdiction_id, name, normalized_name) values ($1, 'Ecology, Department of', 'department of ecology')
       on conflict (jurisdiction_id, normalized_name) do update set name = excluded.name returning id`,
      [WA],
    )).rows[0]!.id;
    const statute = await c.query<{ id: string; cite: string }>(
      `select n.id, n.cite from core.statute_nodes n join core.statute_bill_links l on l.jurisdiction_id = n.jurisdiction_id and l.cite = n.cite
        where l.bill_id = $1 and n.removed_at is null limit 1`,
      [ids.bill],
    );
    const st = statute.rows[0] ?? (await c.query<{ id: string; cite: string }>(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, heading, source_url, official_url)
       values ($1, '70A.15.1010', 'section', '70A.15.1010', 'Declaration of public policy.', 'https://app.leg.wa.gov', 'https://app.leg.wa.gov')
       on conflict (jurisdiction_id, cite) do update set heading = excluded.heading returning id, cite`,
      [WA],
    )).rows[0]!;
    await c.query(
      `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url)
       values ('wac', $1, 'Washington Administrative Code', 'WAC', 'wa-wac', 'America/Los_Angeles', 'https://app.leg.wa.gov/wac/') on conflict do nothing`,
      [WA],
    );
    for (const [cite, heading] of [["WAC 173-400-040", "General standards for maximum emissions."], ["WAC 173-400-050", "Emission standards for combustion and incinerator units."]]) {
      await c.query(
        `insert into core.rule_nodes (code, cite, level, parent_cite, sort_key, heading, source_url, official_url)
         values ('wac', $1, 'section', 'WAC 173-400', $1, $2, 'https://app.leg.wa.gov', 'https://app.leg.wa.gov') on conflict do nothing`,
        [cite, heading],
      );
      await c.query(
        `insert into core.rule_statute_refs (code, cite, statute_jurisdiction_id, statute_cite, kind) values ('wac', $1, $2, $3, 'authority') on conflict do nothing`,
        [cite, WA, st.cite],
      );
    }
    ids.rulemaking = (await c.query<{ id: string }>(
      `insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage, stage_on, filing_count)
       values ($1, '26-14-087', $2, 'Air quality: general standards for maximum emissions', 'proposed', '2026-11-04', 2)
       on conflict (jurisdiction_id, key) do update set title = excluded.title returning id`,
      [WA, ids.agency],
    )).rows[0]!.id;
    for (const [num, kind, filed] of [["26-14-087", "preproposal", "2026-07-01"], ["26-22-031", "proposed", "2026-11-04"]]) {
      const f = (await c.query<{ id: string }>(
        `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, agency_id, rulemaking_id, title, filed_on, published_on,
           source_url, source_key, content_hash)
         values ($1, $2, $3, 'PROPOSED RULES', $4, $5, 'Air quality: general standards for maximum emissions', $6, $6,
           'https://lawfilesext.leg.wa.gov/law/wsr/2026/22/26-22-031.htm', 'wa-wsr:' || $2, '\\x01')
         on conflict (jurisdiction_id, document_number) do update set title = excluded.title returning id`,
        [WA, num, kind, ids.agency, ids.rulemaking, filed],
      )).rows[0]!.id;
      await c.query(`insert into core.rule_filing_sections (filing_id, code, cite, action) values ($1, 'wac', 'WAC 173-400-040', 'amends'), ($1, 'wac', 'WAC 173-400-050', 'amends') on conflict do nothing`, [f]);
      await c.query(`insert into core.rule_filing_statutes (filing_id, jurisdiction_id, cite, kind, statute_node_id) values ($1, $2, $3, 'authority', $4) on conflict do nothing`, [f, WA, st.cite, st.id]);
      await c.query(`insert into core.rule_filing_bills (filing_id, bill_id, cited, how) values ($1, $2, 'HB 1001 (chapter 12, Laws of 2026)', 'session_law') on conflict do nothing`, [f, ids.bill]);
    }
  } finally {
    await c.end();
  }

  server = await startNext(WEB, BILLING);
  base = server.base;
  browser = await launch();
  await b().send("Page.addScriptToEvaluateOnNewDocument", { source: RECORD_SCRIPT });
}, 1_200_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

describe("the connections explorer with lobbying and rules (K-943)", () => {
  const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "K-943");
  const widths = [320, 375, 768, 1440];
  const scenes: [string, () => string][] = [
    ["bill", () => `/connections?kind=bill&id=${ids.bill}`],
    ["organization", () => `/connections?kind=organization&id=${ids.org}`],
    ["rulemaking", () => `/connections?kind=rule&id=${ids.rulemaking}`],
    ["agency", () => `/connections?kind=agency&id=${ids.agency}`],
  ];

  // First, before the many page loads below count against the per-IP public rate limit.
  it("shows the top lobbying organizations and rules on the bill page", async () => {
    const href = await (async () => {
      const c = new Client({ connectionString: ADMIN });
      await c.connect();
      try {
        const r = await c.query<{ path: string }>(
          `select '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(replace(b.identifier, ' ', '-')) as path
             from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id join core.sessions s on s.id = b.session_id
            where b.id = $1`,
          [ids.bill],
        );
        return r.rows[0]!.path;
      } finally {
        await c.end();
      }
    })();
    // A cold server can answer the bill page "not found" until its first pages have loaded; the
    // passing runs opened the explorer first, so this does too, and reloads a few times if needed.
    await b().open(`${base}/connections?kind=bill&id=${ids.bill}`, { width: 1440, reduceMotion: true });
    await settle();
    for (let attempt = 0; attempt < 8; attempt++) {
      await b().open(`${base}${href}#connections`, { width: 1440, reduceMotion: true });
      if (await b().evaluate<boolean>("!!document.querySelector('#connections')")) break;
      await new Promise((r) => setTimeout(r, 10_000));
    }
    try {
      await b().until(`!!document.querySelector('[data-bill-lobby-rules]')`, 60_000);
    } catch (error) {
      const seen = await b().evaluate<string>(
        `fetch('/api/connections?kind=bill&id=${ids.bill}&only=lobbying-rules').then(async (r) => r.status + ' ' + (await r.text()).slice(0, 300))
          .then((api) => JSON.stringify({ api, url: location.href, section: !!document.querySelector('#connections'), h1: document.querySelector('h1')?.textContent }))`,
      );
      throw new Error(`the panel did not appear: ${seen}: ${String(error)}`);
    }
    await b().evaluate("document.querySelector('[data-bill-lobby-rules]').scrollIntoView({ block: 'center' })");
    const data = await b().screenshot();
    writeFileSync(join(SHOT_DIR, "k943-bill-page-panel-1440-light.png"), Buffer.from(data, "base64"));
    const text = await b().evaluate<string>("document.querySelector('[data-bill-lobby-rules]').innerText");
    expect(text).toContain("Organizations that lobbied on it");
    // The owner renamed the heading in K-1029 (approved wording).
    expect(text).toContain("Rules from this bill");
  }, 400_000);

  it("opens a real page for every rules link the explorer draws", async () => {
    const links = await b().evaluate<{ label: string; href: string }[]>(
      `fetch('/api/connections?kind=rule&id=${ids.rulemaking}').then((r) => r.json()).then(({ graph }) => [
        { label: 'filing', href: graph.center.href },
        ...graph.nodes.filter((n) => n.kind === 'agency' || n.kind === 'rule').map((n) => ({ label: n.kind + ' ' + n.label, href: n.href })),
        ...graph.edges.filter((e) => e.proof && e.proof.href.startsWith('/rules/')).map((e) => ({ label: 'proof ' + e.label, href: e.proof.href })),
      ])`,
    );
    expect(links.some((l) => l.href.startsWith("/rules/agencies/"))).toBe(true);
    expect(links.some((l) => /^\/rules\/[a-z]{2}\//.test(l.href))).toBe(true);
    for (const link of links) {
      await b().open(`${base}${link.href}`, { width: 1440, reduceMotion: true });
      const h1 = await b().evaluate<string>("document.querySelector('h1')?.textContent ?? ''");
      expect(h1, `${link.label} → ${link.href}`).not.toBe("Page not found");
      expect(h1, `${link.label} → ${link.href}`).not.toBe("");
    }
  }, 300_000);

  it("captures each new kind at every width, in light and dark", async () => {
    mkdirSync(SHOT_DIR, { recursive: true });
    for (const theme of ["light", "dark"] as const) {
      for (const width of widths) {
        for (const [name, path] of scenes) {
          if (theme === "dark" && name === "agency") continue;
          await b().open(`${base}${path()}`, { width, theme, reduceMotion: true });
          await settle();
          const data = await fullPage();
          writeFileSync(join(SHOT_DIR, `k943-${name}-${width}-${theme}.png`), Buffer.from(data, "base64"));
        }
      }
    }
  }, 900_000);

  it("ranks a busy bill's organizations and says exactly how many more there are", async () => {
    await b().open(`${base}/connections?kind=bill&id=${ids.bill}`, { width: 1440, reduceMotion: true });
    await settle();
    const text = await b().evaluate<string>("document.querySelector('.conn-explorer').innerText");
    expect(text).toContain("+6 more organizations that lobbied on it, ranked by filings.");
    for (const label of ["Lobbying", "Testimony", "Rules", "Organization", "Rulemaking"]) expect(text).toContain(label);
  }, 120_000);

});
