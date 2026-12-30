// K-972 (decision 0869): the /lobbying page's totals equal plain SQL over the base tables. The
// scratch database comes from test/k972-lobby-setup.ts: base L-2 reports and LD-2 filings, then the
// real rollup. Two Washington years and two federal quarters, each checked against its own query
// over core.lobby_reports or core.lda_filings. Federal and Washington figures are never added.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { Client } from "pg";
import { LOBBY_DB } from "./k972-lobby-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${LOBBY_DB}`;

const env = vi.hoisted(() => ({ ctx: null as object | null, store: new Map<string, string>() }));
vi.mock("@opennextjs/cloudflare", () => ({
  getCloudflareContext: () => {
    if (!env.ctx) throw new Error("no Worker request");
    return { ctx: env.ctx, env: {} };
  },
}));
vi.mock("next/cache", () => ({
  unstable_cache: (fill: () => Promise<string>, parts: string[]) => async () => {
    const key = parts.join(",");
    if (!env.store.has(key)) env.store.set(key, await fill());
    return env.store.get(key)!;
  },
}));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  usePathname: () => "/lobbying",
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));

const WA = "ocd-jurisdiction/country:us/state:wa/government";
const US = "ocd-jurisdiction/country:us/government";
const usd = (n: number) => new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 }).format(n);
let db: Client;

async function overviewHtml(sp: Record<string, string>): Promise<string> {
  env.ctx = {};
  env.store.clear();
  vi.resetModules();
  try {
    const mod = await import("@/app/(public)/lobbying/page");
    const page = await (mod.default as unknown as (p: unknown) => Promise<React.ReactElement>)({ searchParams: Promise.resolve(sp) });
    return renderToStaticMarkup(page);
  } finally {
    env.ctx = null;
  }
}

/** The figures row: spend, organizations, bills, as the page prints them. */
function figures(html: string): { spend: string; orgs: number } {
  const row = /<div class="lobby-figures">(.*?)<\/div>/s.exec(html)?.[1] ?? "";
  const bs = [...row.matchAll(/<b>(.*?)<\/b>/gs)].map((m) => m[1]!.replace(/<[^>]+>/g, "").trim());
  return { spend: bs[0]!, orgs: Number(bs[1]!.replace(/,/g, "")) };
}

/** The spenders table's rows: name and spending. */
function spenderRows(html: string): { name: string; spend: number }[] {
  const table = /<section[^>]*id="spenders".*?<\/table>/s.exec(html)?.[0] ?? "";
  return [...table.matchAll(/<tr><td[^>]*>.*?<a [^>]*>(.*?)<\/a><\/td><td class="num"[^>]*>(.*?)<\/td>/gs)].map((m) => ({
    name: m[1]!,
    spend: Number(m[2]!.replace(/[$,]/g, "")),
  }));
}

async function one<T>(sql: string, params: unknown[] = []): Promise<T> {
  return (await db.query(sql, params)).rows[0] as T;
}

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${LOBBY_DB}` });
  await db.connect();
});
afterAll(async () => {
  await db.end();
});

describe("Washington totals equal the L-2 reports in core.lobby_reports", () => {
  // The Washington total counts every stored, not removed report row: an organization's rows and
  // the lobbyist's own funds. An organization's spending leaves the own funds out.
  const wa = (year: number) =>
    one<{ total: string; orgs: string; own: string }>(
      `select sum(coalesce(compensation, 0) + coalesce(expenses, 0)) as total,
              count(distinct org_id) filter (where not own_funds and org_id is not null) as orgs,
              coalesce(sum(coalesce(compensation, 0) + coalesce(expenses, 0)) filter (where own_funds), 0) as own
         from core.lobby_reports
        where jurisdiction_id = $1 and removed_at is null and period_start >= make_date($2, 1, 1) and period_start < make_date($2 + 1, 1, 1)`,
      [WA, year],
    );

  for (const year of [2024, 2025]) {
    it(`${year}: the page's total, organizations and rows match the base reports`, async () => {
      const want = await wa(year);
      const html = await overviewHtml({ period: String(year) });
      const got = figures(html);
      expect(got.spend).toBe(usd(Number(want.total)));
      expect(got.orgs).toBe(Number(want.orgs));
      const rows = spenderRows(html);
      expect(rows).toHaveLength(Number(want.orgs));
      // Each organization's row equals its own base rows; the rows and the own funds make the total.
      const per = await db.query<{ name: string; spend: string }>(
        `select o.name, sum(coalesce(r.compensation, 0) + coalesce(r.expenses, 0)) as spend
           from core.lobby_reports r join core.orgs o on o.id = r.org_id
          where r.jurisdiction_id = $1 and r.removed_at is null and not r.own_funds
            and r.period_start >= make_date($2, 1, 1) and r.period_start < make_date($2 + 1, 1, 1)
          group by o.name`,
        [WA, year],
      );
      for (const r of per.rows) expect(rows.find((x) => x.name === r.name)?.spend).toBe(Math.round(Number(r.spend)));
      expect(rows.reduce((n, r) => n + r.spend, 0) + Math.round(Number(want.own))).toBeCloseTo(Number(want.total), -1);
    });
  }

  it("has no federal figure in it", async () => {
    const html = await overviewHtml({ period: "2025" });
    expect(html).not.toContain("Beacon Energy");
    expect(html).not.toContain("lda.gov");
  });
});

describe("the spenders list reads a page, not the period (K-982)", () => {
  it("takes an unfiltered total from the stored count and never counts beside the list", async () => {
    const { readOverview } = await import("@/lib/data/lobbyingPublic");
    const sent: string[] = [];
    const spy = { query: (sql: string, params?: unknown[]) => (sent.push(sql), db.query(sql, params)) } as unknown as Client;
    const seen = await readOverview(spy, { place: "us", period: "", q: "", issue: "", page: 1 } as never, "2026-12-23");
    const counted = await db.query<{ n: number }>(
      "select count(*)::int as n from core.lobby_org_periods where jurisdiction_id = $1 and period_start = $2::date",
      [US, seen!.period!.start],
    );
    expect(seen!.total).toBe(counted.rows[0]!.n);
    expect(seen!.total).toBeGreaterThan(0);
    expect(sent.filter((s) => s.includes("lobby_org_periods") && s.includes("count("))).toEqual([]);
  });
});

describe("federal totals equal the latest LD-2 filings in core.lda_filings", () => {
  // The latest posted filing of each registrant, client, year and period stands alone; no firm here
  // hires another and no client files for itself, so its income is the spending.
  const us = (start: string) =>
    one<{ total: string; orgs: string }>(
      `select sum(coalesce(income, 0)) as total, count(distinct c.org_id) as orgs
         from (select distinct on (registrant_id, client_id, filing_year, filing_period) *
                 from core.lda_filings where period_start = $1::date and kind = 'report'
                order by registrant_id, client_id, filing_year, filing_period, posted_at desc) f
         join core.lda_clients c on c.id = f.client_id`,
      [start],
    );

  for (const [slug, start] of [
    ["2025-q1", "2025-01-01"],
    ["2025-q2", "2025-04-01"],
  ] as const) {
    it(`${slug}: the page's total and organizations match the base filings`, async () => {
      const want = await us(start);
      const html = await overviewHtml({ j: "us", period: slug });
      const got = figures(html);
      expect(got.spend).toBe(usd(Number(want.total)));
      expect(got.orgs).toBe(Number(want.orgs));
      expect(spenderRows(html).reduce((n, r) => n + r.spend, 0)).toBe(Number(want.total));
    });
  }

  it("counts an amendment alone, not on top of the filing it replaced", async () => {
    const html = await overviewHtml({ j: "us", period: "2025-q1" });
    expect(figures(html).spend).toBe(usd(42000));
  });

  it("never adds Washington to the federal total", async () => {
    const wa = await one<{ total: string }>(
      "select sum(spend) as total from core.lobby_jurisdiction_periods where jurisdiction_id = $1",
      [WA],
    );
    const fed = await one<{ total: string }>(
      "select sum(spend) as total from core.lobby_jurisdiction_periods where jurisdiction_id = $1",
      [US],
    );
    expect(Number(wa.total)).toBeGreaterThan(0);
    expect(Number(fed.total)).toBeGreaterThan(0);
    const html = await overviewHtml({ j: "us", period: "2025-q2" });
    expect(figures(html).spend).toBe(usd(20000));
    expect(html).not.toContain(usd(Number(wa.total) + Number(fed.total)));
  });
});
