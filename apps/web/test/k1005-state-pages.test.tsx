// Ohio, Maryland and Nevada on the lobbying pages (K-1005, decision 0887), from their recorded fixtures
// through the real loaders and rollup (k1005-state-setup.ts): what each row is called, which figures
// are shown, and which are never compared.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { Client } from "pg";
import { K1005_DB } from "./k1005-state-setup";

// The page asks who is reading, for its Follow button: here, nobody signed in (K-1225).
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined }), headers: async () => new Headers() }));

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${K1005_DB}`;

vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  usePathname: () => "/lobbying",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));

const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");
/** One section of a page, by its heading's id. */
const section = (html: string, id: string) => text(html.split("<section").find((s) => s.includes(`id="${id}"`)) ?? "");
let db: Client;

async function page(load: () => Promise<{ default: (p: never) => unknown }>, props: object): Promise<string> {
  const mod = await load();
  return renderToStaticMarkup((await mod.default(props as never)) as React.ReactElement);
}
const overview = (sp: Record<string, string>) => page(() => import("@/app/(public)/lobbying/page") as never, { searchParams: Promise.resolve(sp) });
const orgPage = (id: string) => page(() => import("@/app/(public)/lobbying/orgs/[id]/page") as never, { params: Promise.resolve({ id }), searchParams: Promise.resolve({}) });
const filerPage = (id: string) => page(() => import("@/app/(public)/lobbying/lobbyists/[id]/page") as never, { params: Promise.resolve({ id }), searchParams: Promise.resolve({}) });
const one = async <T extends object>(sql: string, params: unknown[] = []) => (await db.query<T>(sql, params)).rows[0]!;
const orgOf = async (abbr: string, name: string) =>
  (await one<{ id: string }>("select org_id as id from core.lobby_reports where source_key like $1 and client_name_raw = $2 limit 1", [`${abbr}:%`, name])).id;
const at = (now: string) => vi.useFakeTimers({ toFake: ["Date"], now: new Date(now) });

beforeAll(async () => {
  at("2026-12-23T18:00:00Z");
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${K1005_DB}` });
  await db.connect();
});
afterAll(async () => {
  await db.end();
  vi.useRealTimers();
});

describe("Maryland", () => {
  it("never compares half a year with a whole one, and says which is half", async () => {
    at("2027-01-15T18:00:00Z");
    const half = await overview({ j: "md", period: "2026" });
    expect(half).not.toContain('id="changes-h"');
    expect(section(half, "totals-h")).toContain("only the table for November to April is published so far");
    // Its first whole year has none before it to compare with.
    const whole = await overview({ j: "md", period: "2025" });
    expect(whole).not.toContain('id="changes-h"');
    expect(section(whole, "totals-h")).not.toContain("Half a year");
    // Once the whole year is loaded the two are compared, and an organization with no amount in one
    // of them is not shown as having spent nothing.
    await db.query("update core.lobby_reports set period_end = '2026-10-31' where source_key like 'md:2026:a:%'");
    try {
      at("2027-01-16T18:00:00Z");
      const both = await overview({ j: "md", period: "2026" });
      const changed = section(both, "changes-h");
      expect(changed).toContain("2026 against 2025");
      expect(changed).toContain("1/ST Racing");
      expect(changed).not.toContain("None");
    } finally {
      await db.query("update core.lobby_reports set period_end = '2026-04-30' where source_key like 'md:2026:a:%'");
      at("2026-12-23T18:00:00Z");
    }
  });

  it("calls an employer's total an expenditure, not pay or a registration", async () => {
    const id = await orgOf("md", "1/ST Racing MD LLC");
    const org = await orgPage(id);
    const filings = section(org, "filings-h");
    expect(filings).toMatch(/Expenditure total \$224,415/);
    expect(filings).toMatch(/Registration None: a registration/);
    expect(section(org, "spend-h")).toContain("Half a year");
    const { key } = await one<{ key: string }>("select filer_key as key from core.lobby_reports where source_key like 'md:2025:a:%' and client_name_raw = '1/ST Racing MD LLC'");
    const filer = section(await filerPage(key), "clients-h");
    expect(filer).toContain("Expenditures");
    expect(filer).toContain("$224,415");
    // The half year is marked on the employer's own page too, and only that year.
    expect(filer.match(/Half a year/g)).toHaveLength(1);
    expect(section(org, "spend-h")).not.toContain("Not reported");
    expect(filer).not.toMatch(/Compensation|Not reported/);
  });

  it("shows a registrant no amount column", async () => {
    const { key } = await one<{ key: string }>("select filer_key as key from core.lobby_reports where source_key like 'md:2025:r:%' order by 1 limit 1");
    const html = await filerPage(key);
    expect(section(html, "clients-h")).not.toMatch(/Compensation|Expenditures|Not reported/);
    expect(text(html)).not.toMatch(/filer id/i);
  });
});

describe("Nevada", () => {
  it("lists organizations by their lobbyists, with no spending and no change", async () => {
    for (const now of ["2026-12-23T18:00:00Z", "2027-02-15T18:00:00Z"]) {
      at(now);
      const html = await overview({ j: "nv", period: "2025" });
      expect(section(html, "totals-h")).toContain("Expenditures lobbyists reported");
      const list = section(html, "spenders-h");
      expect(list).toContain("Organizations with registered lobbyists");
      expect(list).not.toMatch(/Largest spenders| Spending /);
      expect(html).not.toContain('id="changes-h"');
      const counts = [...html.matchAll(/data-label="Lobbyists">([\d,]+)</g)].map((m) => Number(m[1]));
      expect(counts.length).toBeGreaterThan(3);
      expect(counts).toEqual([...counts].sort((a, b) => b - a));
    }
    at("2026-12-23T18:00:00Z");
  });

  it("downloads the list the page shows", async () => {
    const { GET } = (await import("@/app/(public)/lobbying/csv/route")) as unknown as { GET: (r: Request, c?: unknown) => Promise<Response> };
    const csv = await (await GET(new Request("https://k.example/lobbying/csv?j=nv&period=2025"), {})).text();
    expect(csv.split("\r\n")[0]).toBe("Organization,Kestrel page,Period,Reports,Lobbyists");
  });

  it("calls what a lobbyist spent expenditures, and a client's row a registration", async () => {
    const { key, id } = await one<{ key: string; id: string }>(
      "select filer_key as key, max(org_id::text) as id from core.lobby_reports where lobbyist_name = 'Anderson, Christopher' group by 1",
    );
    const rows = section(await filerPage(key), "clients-h");
    expect(rows).toContain("Expenditures");
    expect(rows).toContain("$7,953");
    expect(rows).toContain("what the lobbyist spent");
    expect(rows).toContain("None: a registration");
    expect(rows).not.toMatch(/Compensation|Not reported/);
    const org = await orgPage(id);
    expect(section(org, "spend-h")).toContain("Registrations over time");
    expect(section(org, "spend-h")).not.toContain("The list goes by");
    expect(section(org, "filings-h")).not.toMatch(/Report |Amount/);
  });
});

describe("Ohio", () => {
  it("shows reports that name bills and no amounts", async () => {
    const html = await overview({ j: "oh", period: "2026" });
    expect(section(html, "totals-h")).toMatch(/No amounts/);
    expect(section(html, "spenders-h")).toContain("Organizations that reported lobbying");
    const filings = section(await orgPage(await orgOf("oh", "2U")), "filings-h");
    expect(filings).toContain("May to August 2026");
    expect(filings).not.toContain("Registration");
  });
});

// periodBillsSql and namesBillsSql (decision 0885): one rule each, and the same words, wherever a
// period's bills are counted.
describe("a count of bills nobody can give", () => {
  const OH = "ocd-jurisdiction/country:us/state:oh/government";
  const ORG = "0190a000-0000-7000-8000-000000001005";
  const NOTE = "Bills are not counted for a period before the first session Kestrel has";
  const copy = (table: string, set: object, where: string, params: unknown[]) =>
    db.query(`insert into core.${table} select (jsonb_populate_record(p, $1::jsonb)).* from core.${table} p where ${where}`, [JSON.stringify(set), ...params]);

  it("is never 0 on any page, in the CSV or in the MCP answer, and a true 0 stays 0", async () => {
    // Ohio's first session here opened on January 6, 2025: 2024 is not held, 2025 and 2026 are.
    const org = await one<{ id: string; was: number }>(
      `select p.org_id as id, p.bills as was from core.lobby_org_periods p join core.lobby_org_summaries s using (org_id)
        where p.jurisdiction_id = $1 and p.period_start = '2026-01-01' and p.bills > 0 and s.bill_count > 0
          and not exists (select 1 from core.lobby_org_periods o where o.org_id = p.org_id and o.period_start < p.period_start) order by p.name limit 1`, [OH]);
    const { key: filer } = await one<{ key: string }>(
      "select filer_key as key from core.lobby_filer_periods where jurisdiction_id = $1 and period_start = '2026-01-01' order by 1 limit 1", [OH]);
    const only = `${filer}9`;
    const year = (y: number) => ({ period_start: `${y}-01-01`, period_end: `${y}-12-31`, bills: 0 });
    const row = "p.jurisdiction_id = $2 and p.period_start = '2026-01-01'";
    try {
      await db.query("insert into core.orgs (id, name, normalized_name) values ($1, 'Only Before', 'only before')", [ORG]);
      await copy("lobby_jurisdiction_periods", { ...year(2024), orgs: 2 }, row, [OH]);
      for (const y of [2024, 2025]) await copy("lobby_org_periods", year(y), `${row} and p.org_id = $3`, [OH, org.id]);
      await copy("lobby_org_periods", { ...year(2024), org_id: ORG, name: "Only Before" }, `${row} and p.org_id = $3`, [OH, org.id]);
      await copy("lobby_org_summaries", { org_id: ORG, bill_count: 0, bill_counts: {} }, "p.org_id = $2", [org.id]);
      await copy("lobby_filer_periods", { ...year(2024), filer_key: only }, "p.filer_key = $2 and p.period_start = '2026-01-01'", [filer]);
      await copy("lobby_filer_summaries", { filer_key: only, bill_count: 0, bills: [] }, "p.filer_key = $2", [filer]);

      // The overview: no figure and no column for 2024; 2026 keeps both.
      const before = await overview({ j: "oh", period: "2024" });
      expect(section(before, "totals-h")).toContain(NOTE);
      expect(section(before, "totals-h")).not.toMatch(/Bills? named in reports/);
      expect(before).not.toContain('data-label="Bills"');
      const held = await overview({ j: "oh", period: "2026" });
      expect(section(held, "totals-h")).toMatch(/Bills? named in reports/);
      expect(held).not.toContain(NOTE);

      // An organization's years: not counted, a true 0, and a count.
      const years = (await orgPage(org.id)).split("<tr").filter((r) => r.includes('data-label="Bills"')).map((r) => text(`<tr${r.split("</tr>")[0]}`).trim());
      expect(years.map((r) => r.slice(0, 4))).toEqual(["2026", "2025", "2024"]);
      expect(years[0]).toMatch(new RegExp(` ${org.was}$`));
      expect(years[1]).toMatch(/ 0$/);
      expect(years[2]).toMatch(/Not counted$/);
      expect(text(await orgPage(org.id))).toContain(NOTE);

      // One whose every period is before: its page and a lobbyist's say so where the bills would be.
      for (const html of [await orgPage(ORG), await filerPage(only)]) {
        expect(section(html, "bills-h")).toContain(NOTE);
        expect(text(html)).not.toMatch(/\b0 bills|No report names a bill/);
      }

      const { readFiler, readSpendersCsv, spendersCsv } = await import("@/lib/data/lobbyingPublic");
      const { getOrganization } = await import("@/lib/mcp/ruleTools");
      expect((await readFiler(db, only))!.periods.map((p) => p.bills)).toEqual([null]);

      // The CSV of each year.
      const csv = async (y: number) => {
        const got = await readSpendersCsv(db, { place: "oh", period: `${y}-01-01`, q: null, issue: null, page: 1 }, "2026-12-23");
        return spendersCsv("oh", got.period!, got.rows, "https://x.example", got.amounts, got.namesBills).trim().split("\r\n").slice(1);
      };
      expect((await csv(2024)).map((r) => r.split(",").at(-1))).toEqual(["Not counted", "Not counted"]);
      expect((await csv(2026)).join()).not.toContain("Not counted");

      // The MCP and assistant answer.
      const told = (await getOrganization(db, org.id))!;
      expect(told.periods.map((p) => [p.period_start, p.bills])).toEqual([["2026-01-01", org.was], ["2025-01-01", 0], ["2024-01-01", null]]);
      expect(told.bills_note).toBe(`${NOTE}.`);
      expect((await getOrganization(db, ORG))!.summary).toMatchObject({ bill_count: null });

      // Nevada's reports name no bills, in a session Kestrel holds: another reason, and never a 0.
      const none = "Lobbying reports in Nevada do not name bills";
      const nv = await one<{ org: string; filer: string }>(
        `select p.org_id::text as org, f.filer_key as filer from core.lobby_org_periods p
           join core.lobby_filer_periods f on f.jurisdiction_id = p.jurisdiction_id
          where p.jurisdiction_id = 'ocd-jurisdiction/country:us/state:nv/government'
            and not exists (select 1 from core.lobby_org_periods o where o.org_id = p.org_id and o.jurisdiction_id <> p.jurisdiction_id)
          order by p.name, f.filer_key limit 1`);
      const nevada = await overview({ j: "nv", period: "2025" });
      expect(section(nevada, "totals-h")).toContain(none);
      expect(nevada).not.toMatch(/Bills? named in reports|data-label="Bills"/);
      for (const html of [await orgPage(nv.org), await filerPage(nv.filer)]) {
        expect(section(html, "bills-h")).toContain(none);
        expect(html).not.toContain('data-label="Bills"');
        expect(text(html)).not.toMatch(/\b0 bills|No report names a bill/);
      }
      const list = await readSpendersCsv(db, { place: "nv", period: "2025-01-01", q: null, issue: null, page: 1 }, "2026-12-23");
      expect(spendersCsv("nv", list.period!, list.rows, "https://x.example", list.amounts, list.namesBills)).not.toContain("Bills");
      const answer = (await getOrganization(db, nv.org))!;
      expect(answer.periods.map((p) => p.bills)).toEqual(answer.periods.map(() => null));
      expect(answer.summary).toMatchObject({ bill_count: null });
      expect(answer.bills_note).toBe(`${none}.`);

      // An organization in both: each reason once, and the page says it under Nevada's own table.
      await copy("lobby_org_periods", { org_id: org.id }, "p.org_id = $2 and p.jurisdiction_id = 'ocd-jurisdiction/country:us/state:nv/government'", [nv.org]);
      expect((await getOrganization(db, org.id))!.bills_note).toBe(`${none}. ${NOTE}.`);
      expect(section(await orgPage(org.id), "spend-h")).toContain(none);
    } finally {
      for (const t of ["lobby_org_periods", "lobby_org_summaries"]) await db.query(`delete from core.${t} where org_id = $1`, [ORG]);
      await db.query("delete from core.orgs where id = $1", [ORG]);
      for (const t of ["lobby_filer_periods", "lobby_filer_summaries"]) await db.query(`delete from core.${t} where filer_key = $1`, [only]);
      await db.query("delete from core.lobby_org_periods where org_id = $1 and (period_start in ('2024-01-01', '2025-01-01') or jurisdiction_id like '%state:nv/%')", [org.id]);
      await db.query("delete from core.lobby_jurisdiction_periods where jurisdiction_id = $1 and period_start = '2024-01-01'", [OH]);
    }
  });
});
