// K-978 after its review (decision 0875): the counts, page reads, notes and labels that the review and
// the additions changed. The rows are k978-state-setup.ts's, through the real loader and rollup; "Busy
// Chart Client" is the organization with a very large report, years with missing amounts and 25 bills.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { Client, type ClientBase } from "pg";
import { STATES_DB } from "./k978-state-setup";

// The page asks who is reading, for its Follow button: here, nobody signed in (K-1225).
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined }), headers: async () => new Headers() }));

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${STATES_DB}`;
const WA = "ocd-jurisdiction/country:us/state:wa/government";
const US = "ocd-jurisdiction/country:us/government";
const TX = "ocd-jurisdiction/country:us/state:tx/government";
const IL = "ocd-jurisdiction/country:us/state:il/government";
const TODAY = "2026-12-23";

let db: Client;
let chart: string;
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");

/** Work on rows that are taken back afterwards. */
async function undone<T>(work: () => Promise<T>): Promise<T> {
  await db.query("begin");
  try {
    return await work();
  } finally {
    await db.query("rollback");
  }
}
/** `db`, noting each statement. */
function noting() {
  const asked: { sql: string; params: unknown[] }[] = [];
  const client = { query: (sql: string, params: unknown[] = []) => (asked.push({ sql, params }), db.query(sql, params)) } as unknown as ClientBase;
  return { client, asked };
}
async function orgPage(id: string): Promise<string> {
  const mod = (await import("@/app/(public)/lobbying/orgs/[id]/page")) as unknown as { default: (p: unknown) => Promise<React.ReactElement> };
  return renderToStaticMarkup(await mod.default({ params: Promise.resolve({ id }), searchParams: Promise.resolve({}) }));
}

beforeAll(async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-23T18:00:00Z") });
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${STATES_DB}` });
  await db.connect();
  chart = (await db.query<{ id: string }>("select id from core.orgs where normalized_name = 'busy chart client'")).rows[0]!.id;
}, 60_000);
afterAll(async () => {
  vi.useRealTimers();
  await db?.end();
});

describe("a list filtered by an issue", () => {
  const COUNTS = /count\(\*\)[\s\S]*lobby_org_periods/;
  const read = async (client: ClientBase, place: string, period: string, issue: string, q: string | null = null) =>
    (await import("@/lib/data/lobbyingPublic")).readOverview(client, { place, period, q, issue, page: 1 }, TODAY);
  const counted = async (jid: string, period: string, issue: string) =>
    (await db.query<{ n: number }>("select count(*)::int as n from core.lobby_org_periods where jurisdiction_id = $1 and period_start = $2 and $3 = any(issues)", [jid, period, issue])).rows[0]!.n;

  it("takes its count from the period's list and counts no row", async () => {
    const { readSpendersCsv } = await import("@/lib/data/lobbyingPublic");
    for (const [place, jid, period, issue, spelled] of [["wa", WA, "2025-01-01", "Health", "hEALTH"], ["us", US, "2025-01-01", "TAX", "TAX"]] as const) {
      const n = await counted(jid, period, issue);
      expect(n, place).toBeGreaterThan(1);
      const { client, asked } = noting();
      expect((await read(client, place, period, spelled))!.total, place).toBe(n);
      expect((await readSpendersCsv(client, { place, period, q: null, issue: spelled, page: 1 }, TODAY)).total, place).toBe(n);
      expect(asked.filter((a) => COUNTS.test(a.sql)), place).toEqual([]);
    }
  });

  it("counts as before with a name, for an issue outside the list, and before the period is refilled", async () => {
    const n = await counted(WA, "2025-01-01", "Health");
    const named = noting();
    expect((await read(named.client, "wa", "2025-01-01", "Health", "Evergreen"))!.total).toBe(1);
    expect(named.asked.some((a) => COUNTS.test(a.sql))).toBe(true);
    expect((await read(db, "wa", "2025-01-01", "No such issue"))!.total).toBe(0);
    await undone(async () => {
      await db.query("update core.lobby_jurisdiction_periods set issues = (select jsonb_agg(i - 'orgs') from jsonb_array_elements(issues) i) where jurisdiction_id = $1 and period_start = '2025-01-01'", [WA]);
      const old = noting();
      expect((await read(old.client, "wa", "2025-01-01", "Health"))!.total).toBe(n);
      expect(old.asked.some((a) => COUNTS.test(a.sql))).toBe(true);
    });
  });
});

describe("a page of a state with many organizations", () => {
  /** Rows every scan of a plan looked at, filtered ones included. */
  function scanned(plan: Record<string, unknown>): number {
    const loops = Number(plan["Actual Loops"] ?? 1);
    const own = "Relation Name" in plan ? loops * (Number(plan["Actual Rows"]) + Number(plan["Rows Removed by Filter"] ?? 0)) : 0;
    return own + ((plan.Plans as Record<string, unknown>[] | undefined) ?? []).reduce((n, p) => n + scanned(p), 0);
  }

  it("reads its own rows and not the whole year's, for ranges and for registrations", async () => {
    const { readOverview } = await import("@/lib/data/lobbyingPublic");
    await undone(async () => {
      // 8,000 organizations in a year of its own, most of them tied, as real ranges and counts are.
      await db.query(
        `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, basis, reports, filers, bills, spend_low, spend_high, reports_no_amount)
         select md5(j || n)::uuid, j, '2019-01-01', '2019-12-31', 'Plan ' || lpad(n::text, 5, '0'), 'state-reports', 1, 1 + n % 4, 0,
                case when j = $1 then 10000 * (n % 5) end, case when j = $1 and n % 5 < 4 then 10000 * (n % 5) + 9999.99 end, case when j = $1 then 0 else 1 end
           from unnest(array[$1, $2]) j, generate_series(1, 8000) n`,
        [TX, IL],
      );
      await db.query(
        `insert into core.lobby_jurisdiction_periods (jurisdiction_id, period_start, period_end, spend_low, reports, orgs, filers, bills, reports_no_amount)
         values ($1, '2019-01-01', '2019-12-31', 5, 8000, 8000, 4, 0, 0), ($2, '2019-01-01', '2019-12-31', null, 8000, 8000, 4, 0, 8000)`,
        [TX, IL],
      );
      await db.query("analyze core.lobby_org_periods");
      for (const place of ["tx", "il"]) {
        const { client, asked } = noting();
        const page = (await readOverview(client, { place, period: "2019-01-01", q: null, issue: null, page: 2 }, TODAY))!;
        expect(page.spenders, place).toHaveLength(50);
        const list = asked.find((a) => /limit \$\d+ offset \$\d+/.test(a.sql))!;
        const { rows } = await db.query<{ "QUERY PLAN": { Plan: Record<string, unknown> }[] }>(`explain (analyze, format json) ${list.sql}`, list.params);
        expect(scanned(rows[0]!["QUERY PLAN"][0]!.Plan), place).toBeLessThanOrEqual(100);
        // The same rows as sorting them all gives.
        await db.query("set local enable_indexscan = off");
        const sorted = await db.query(list.sql, list.params);
        await db.query("set local enable_indexscan = on");
        expect(page.spenders.map((s) => s.orgId), place).toEqual(sorted.rows.map((r) => r.orgId));
      }
    });
  }, 30_000);
});

describe("one report behind most of a total", () => {
  const read = async (client: ClientBase = db, at?: { jid: string; start: string }) => (await import("@/lib/data/lobbyingOneReport")).readOneReports(client, [chart], at);
  const key = `:${WA}:2026-01-01`;
  const september = "source_key = 'k978:chart:wa2026-09-01'";

  it("is said beside the total, with its link, on the organization's page and in the list", async () => {
    const html = await orgPage(chart);
    expect(text(html)).toContain("$10,006,286 $10,000,286 of this is one report, September 2026");
    expect(html).toContain('<a href="https://example.test/wa/2026-09-01" rel="noopener">one report, September 2026</a>');
    // In the bars too, where the year has one.
    expect(text(html)).toContain("$20,000 of this is one report, April 2024");
    const { readOverview } = await import("@/lib/data/lobbyingPublic");
    const list = (await readOverview(db, { place: "wa", period: "2026-01-01", q: null, issue: null, page: 1 }, TODAY))!.spenders;
    expect(list.find((s) => s.orgId === chart)).toMatchObject({ spend: 10_006_286, one: { amount: 10_000_286, start: "2026-09-01" } });
    expect(list.filter((s) => s.one)).toHaveLength(1);
  });

  it("is never a removed report, one changed since the totals, or the lobbyist's own funds", async () => {
    expect([...(await read()).keys()].some((k) => k.endsWith(key))).toBe(true);
    for (const change of ["removed_at = now()", "changed_at = now() + interval '1 day'", "own_funds = true"]) {
      await undone(async () => {
        await db.query(`update core.lobby_reports set ${change} where ${september}`);
        expect([...(await read()).keys()].some((k) => k.endsWith(key)), change).toBe(false);
      });
    }
  });

  it("needs more than half, three reports and $10,000, and an exact total", async () => {
    const says = async (sql: string) =>
      undone(async () => {
        await db.query(sql);
        return [...(await read()).keys()].some((k) => k.endsWith(key));
      });
    const row = `org_id = '${chart}' and jurisdiction_id = '${WA}'`;
    expect(await says("select 1")).toBe(true);
    expect(await says(`update core.lobby_org_periods set spend = 20000572 where ${row}`)).toBe(false); // exactly half
    expect(await says(`update core.lobby_org_periods set spend = 10000285 where ${row}`)).toBe(false); // more than the total: not of these rows
    expect(await says(`update core.lobby_reports set removed_at = now() where org_id = '${chart}' and period_start in ('2026-02-01', '2026-03-01')`)).toBe(false);
    expect(await says(`update core.lobby_org_periods set spend = 9999 where ${row}; update core.lobby_reports set compensation = 6000 where ${september}`)).toBe(false);
    expect(await says(`update core.lobby_org_periods set spend = null, spend_low = 10006286 where ${row}`)).toBe(false);
  });

  it("counts a report once however many rows it has, and follows a merged organization", async () => {
    await undone(async () => {
      await db.query(`insert into core.orgs (name, normalized_name, merged_into) values ('Old Chart Client', 'old chart client', $1)`, [chart]);
      await db.query(`update core.lobby_reports set org_id = (select id from core.orgs where normalized_name = 'old chart client') where ${september}`);
      expect([...(await read()).values()].find((o) => o.start === "2026-09-01")?.amount).toBe(10_000_286);
    });
  });

  it("cites a federal firm's newest filing, and nothing for an organization's own expenses", async () => {
    await undone(async () => {
      const { rows } = await db.query<{ org: string }>("select org_id as org from core.lda_clients where id = 9201");
      const org = rows[0]!.org;
      await db.query(
        `insert into core.lda_registrants (id, name, content_hash) values (97001, 'A', 'x'), (97002, 'B', 'x'), (97003, 'C', 'x')`,
      );
      await db.query(`insert into core.lda_clients (id, registrant_id, name, org_id, self_select, content_hash) select r + 1000, r, 'Beacon Energy', $1, false, 'x' from generate_series(97001, 97003) r`, [org]);
      await db.query(
        `with r as (
           insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name, period_start, period_end, compensation, source_key)
           select $1, $2, 'Beacon Energy', 'F', '2024-01-01', '2024-03-31', case when n = 97001 then 90000 else 5000 end, 'k978:lda:' || n from generate_series(97001, 97003) n
           returning id, source_key, compensation)
         insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity, filing_year, filing_period, period_start, period_end, registrant_id, client_id, income, posted_at, document_url, content_hash, report_id, changed_at)
         select gen_random_uuid(), v.t, 'report', v.t = 'Q1A', false, 2024, 'first_quarter', '2024-01-01', '2024-03-31', right(r.source_key, 5)::bigint, right(r.source_key, 5)::bigint + 1000,
                v.share * r.compensation, v.posted::timestamptz, 'https://lda.gov/' || right(r.source_key, 5) || v.t, 'x', r.id, '2024-05-01'
           from r cross join (values ('Q1', 2, '2024-04-10'), ('Q1A', 1, '2024-04-12')) v(t, share, posted)`,
        [US, org],
      );
      await db.query(
        `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, income, reports, filers, bills, filer_list)
         values ($1, $2, '2024-01-01', '2024-03-31', 'Beacon Energy', 100000, 'lda-income', 100000, 3, 3, 0, '[{"key": "lda-registrant-97001", "amount": 90000, "sub": false, "self": false}]')`,
        [org, US],
      );
      const { readOneReports } = await import("@/lib/data/lobbyingOneReport");
      const at = { jid: US, start: "2024-01-01" };
      expect([...(await readOneReports(db, [org], at)).values()]).toEqual([{ amount: 90_000, start: "2024-01-01", end: "2024-03-31", url: "https://lda.gov/97001Q1A" }]);
      await db.query("update core.lobby_org_periods set basis = 'lda-expenses' where org_id = $1 and period_start = '2024-01-01'", [org]);
      expect((await readOneReports(db, [org], at)).size).toBe(0);
    });
  });
});

describe("an organization's page", () => {
  it("explains a year with no figure beside its bar, and draws no bar for it", async () => {
    const html = await orgPage(chart);
    const bars = html.match(/<ol class="lobby-bars"[\s\S]*?<\/ol>/g)!;
    expect(bars).toHaveLength(1);
    const year = (y: number) => bars[0]!.match(new RegExp(`<li[^>]*><span class="lobby-bar-label"[^>]*>${y}</span>[\\s\\S]*?</li>`))![0];
    expect(text(year(2025))).toContain("Not reported 1 report gave no amount.");
    expect(year(2025)).not.toContain('class="lobby-bar"');
    expect(text(year(2026))).toContain("The pay is counted in the lobbying firm's own reports.");
    expect(year(2026)).not.toContain('class="lobby-bar"');
    expect(text(year(2023))).toContain("$4,000 1 report gave no amount.");
    expect(year(2023)).toContain('class="lobby-bar"');
    // No link is inside a part hidden from screen readers.
    expect(html).not.toMatch(/aria-hidden="true"[^>]*>(?:(?!<\/span>|<\/ol>)[\s\S])*<a /);
  });

  it("folds its two sources into one line in every section (K-1049), and names each place with its own years", async () => {
    const html = await orgPage(chart);
    expect(text(html)).toContain("Organization · Washington 2026 · Colorado 2023 to 2026");
    const heads = html.match(/<div class="section-head">[\s\S]*?<\/h2>[\s\S]*?(?=<dl|<p class="(?:empty|note)"|<div class="(?:lobby-place|scroll-x|lobby-two)")/g)!;
    const cited = heads.filter((h) => h.includes("Public Disclosure Commission") || h.includes("Colorado Secretary of State"));
    expect(cited.length).toBe(6);
    for (const h of cited) {
      expect(h.match(/As of /g)).toHaveLength(1);
      expect(h).toContain("View all 2 sources");
      const inside = [...h.matchAll(/<li>([^<]*)<\/li>/g)].map((m) => text(m[1]!));
      expect(inside).toEqual([expect.stringMatching(/^Washington: .*Public Disclosure Commission/), expect.stringMatching(/^Colorado: .*Secretary of State/)]);
    }
  });
});

describe("a bill's Lobbying table", () => {
  it("names each firm once with its count, and keeps the link to every report", async () => {
    const { BillLobbyingTable } = await import("@/components/lobbying/BillLobbying");
    const filing = (filer: string, month: number, url: string | null) => ({ start: `2026-0${month}-01`, end: `2026-0${month}-28`, filer, key: `co-${filer}`, url });
    const draw = (filings: ReturnType<typeof filing>[]) =>
      renderToStaticMarkup(
        <BillLobbyingTable
          place="co"
          data={{ place: "co", total: 1, page: 1, size: 25, readAt: null, version: "1", orgs: [{ orgId: chart, name: "Client", first: "2026-01-01", last: "2026-01-01", lastEnd: "2026-12-31", periods: 1, filingCount: filings.length, filings }] }}
        />,
      );
    const cell = (html: string) => text(html.match(/data-label="Filings">([\s\S]*?)<\/td>/)![1]!).trim();
    expect(cell(draw([filing("Busy Bill Firm", 3, null), filing("Busy Bill Firm", 2, null)]))).toBe("Busy Bill Firm, 2 reports");
    expect(cell(draw([filing("One", 3, null)]))).toBe("One");
    const linked = draw([filing("One", 4, "https://a.test/1"), filing("Two", 3, "https://a.test/2"), filing("One", 2, "https://a.test/3")]);
    for (const n of [1, 2, 3]) expect(linked.match(new RegExp(`href="https://a.test/${n}"`, "g"))).toHaveLength(1);
    expect(cell(linked)).toBe("One , 2 reports Two Show all 3 filings One , February 2026");
    expect(cell(draw(["A", "B", "C", "D"].map((f) => filing(f, 3, null))))).toBe("A B C Show all 4 filings D , March 2026");
  });
});

describe("a connection's words", () => {
  it("say earlier only of a position last reported in an earlier month", async () => {
    const { positionWords } = await import("@/lib/data/lobbyingLabels");
    const p = (position: string, last: string) => ({ position, last, words: [], reports: 1 });
    expect(positionWords([p("support", "2026-03-01"), p("oppose", "2026-03-01")])).toBe("supporting and opposing");
    expect(positionWords([p("support", "2026-03-01"), p("oppose", "2026-02-01")])).toBe("supporting, earlier opposing");
    expect(positionWords([p("amend", "2026-03-01"), p("support", "2026-03-01"), p("monitor", "2026-01-01")])).toBe("amending and supporting, earlier monitoring");
    expect(positionWords([p("support", "2026-03-01")])).toBe("supporting");
  });

  it("are in the graph: two positions of one month are joined by and", async () => {
    const { loadConnectionsGraph } = await import("@/lib/data/connections");
    const { rows } = await db.query<{ bill: string }>("select bill_id as bill from core.lobby_org_bills where org_id = $1 order by bill_id limit 1", [chart]);
    await undone(async () => {
      await db.query(
        `update core.lobby_org_bills set positions = '[{"position": "oppose", "words": ["a"], "last": "2026-02-01", "reports": 1}, {"position": "support", "words": ["b"], "last": "2026-02-01", "reports": 1}]'
          where org_id = $1 and bill_id = $2`,
        [chart, rows[0]!.bill],
      );
      const g = (await loadConnectionsGraph(db, "organization", chart))!;
      const edge = g.edges.find((e) => e.kind === "lobbied" && [e.from, e.to].includes(`bill:${rows[0]!.bill}`));
      if (edge) expect(edge).toMatchObject({ label: expect.stringMatching(/Reported as opposing and supporting$/), position: "mixed" });
      const all = g.edges.filter((e) => e.kind === "lobbied");
      expect(all.length).toBeGreaterThan(0);
      expect(all.every((e) => !e.label.includes("earlier"))).toBe(true);
    });
  });
});
