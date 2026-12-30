// K-1049 (decision 0918): what the first open of a place's lobbying overview reads. A place just loaded has
// nothing in memory, so every page a statement touches is a read from disk: Maryland took 5 s because it
// went through two years of raw reports for one date, and Maryland and Nevada, whose reports name no
// bill, looked up the first session with bills once for each year. The rows are the real loaders' and
// rollup's (k1005-state-setup.ts); the counts are the database's own.
import { Client } from "pg";
import { afterAll, beforeAll, expect, it } from "vitest";
import { readFiler, readOverview } from "@/lib/data/lobbyingPublic";
import { K1005_DB } from "./k1005-state-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const MD = "ocd-jurisdiction/country:us/state:md/government";
const FILLER = 4_000;
let db: Client;

type Plan = { "Relation Name"?: string; "Actual Loops": number; "Shared Hit Blocks": number; "Shared Read Blocks": number; Plans?: Plan[] };

/** A client that runs each statement and keeps the pages it touched and the tables it really read. */
function counted() {
  const seen: { sql: string; pages: number; tables: Set<string> }[] = [];
  const query = async (sql: string, params: unknown[] = []) => {
    const { rows } = await db.query<{ "QUERY PLAN": { Plan: Plan }[] }>(`explain (analyze, buffers, format json) ${sql}`, params);
    const top = rows[0]!["QUERY PLAN"][0]!.Plan;
    const tables = new Set<string>();
    const walk = (p: Plan) => {
      if (p["Relation Name"] && p["Actual Loops"] > 0) tables.add(p["Relation Name"]);
      p.Plans?.forEach(walk);
    };
    walk(top);
    seen.push({ sql, pages: top["Shared Hit Blocks"] + top["Shared Read Blocks"], tables });
    return db.query(sql, params);
  };
  return { client: { query } as never, seen };
}
const open = (client: never, place: string, period: string | null = null) => readOverview(client, { place, period, q: null, issue: null, page: 1 }, "2026-12-24");

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${K1005_DB}` });
  await db.connect();
  // A whole year's registrations, as production has, in this test's own transaction.
  await db.query("begin");
  // Production's tables have statistics, though none yet of the rows a first load has just added.
  await db.query("analyze core.lobby_reports, core.lobby_org_periods, core.orgs");
  await db.query(
    `insert into core.lobby_reports (jurisdiction_id, client_name_raw, lobbyist_name, period_start, period_end, source_key, filer_key, content_hash)
     select $1, 'Client ' || g, 'Lobbyist ' || g, make_date(2025 + g % 2, 1, 1), make_date(2025 + g % 2, 10, 31), 'k1049:' || g, 'md-k1049-' || g, 'x' from generate_series(1, $2::int) g`,
    [MD, FILLER],
  );
}, 60_000);
afterAll(async () => {
  await db?.query("rollback");
  await db?.end();
});

it("finds how far Maryland's totals reach without reading its registrations", async () => {
  const { client, seen } = counted();
  const years = (await open(client, "md"))!.periods.filter((p) => p.spend !== null).map((p) => p.start);
  expect(years.length).toBeGreaterThan(0);
  for (const start of years) {
    const data = await open(client, "md", start);
    // The same answer the raw reports give.
    const { rows } = await db.query<{ now: string | null; before: string | null }>(
      `select max(period_end) filter (where period_start = $2::date)::text as now, max(period_end) filter (where period_start < $2::date)::text as before
         from core.lobby_reports where jurisdiction_id = $1 and removed_at is null and expenses is not null
          and period_start in ($2::date, ($2::date - interval '1 year')::date)`,
      [MD, start],
    );
    expect([start, data!.period!.spendThrough, data!.period!.priorThrough]).toEqual([start, rows[0]!.now, rows[0]!.before]);
  }
  const most = seen.reduce((a, b) => (b.pages > a.pages ? b : a));
  expect(most.pages, most.sql).toBeLessThan(120);
});

it("finds the same for a Maryland filer whose newest amount is half a year or a whole one", async () => {
  const { rows } = await db.query<{ key: string; start: string }>(
    "select filer_key as key, max(period_start)::text as start from core.lobby_filer_periods where jurisdiction_id = $1 and expenses is not null group by 1 order by 1 limit 3",
    [MD],
  );
  expect(rows.length).toBeGreaterThan(0);
  for (const r of rows) {
    const { client, seen } = counted();
    const end = (await db.query<{ e: string }>("select max(period_end)::text as e from core.lobby_reports where jurisdiction_id = $1 and period_start = $2 and expenses is not null and removed_at is null", [MD, r.start])).rows[0]!.e;
    expect((await readFiler(client, r.key))!.halfYear).toBe(end.endsWith("-10-31") ? undefined : r.start);
    expect(Math.max(...seen.map((s) => s.pages))).toBeLessThan(120);
  }
});

it.each(["md", "nv"])("reads no bill and no session for %s, whose reports name none", async (place) => {
  const { client, seen } = counted();
  const data = await open(client, place);
  expect(data!.namesBills).toBe(false);
  expect(data!.periods.length).toBeGreaterThan(0);
  const read = new Set(seen.flatMap((s) => [...s.tables]));
  expect([...read].filter((t) => t === "bills" || t === "sessions")).toEqual([]);
});

it("still says that a period is not counted where Kestrel holds no session of it", async () => {
  // Ohio's reports name bills; with none counted, one look at the sessions answers for every period.
  const { client, seen } = counted();
  await db.query("savepoint s");
  try {
    await db.query("update core.lobby_jurisdiction_periods set bills = 0 where jurisdiction_id like '%state:oh/%' and period_start < (select max(period_start) from core.lobby_jurisdiction_periods where jurisdiction_id like '%state:oh/%')");
    const data = await open(client, "oh");
    const old = data!.periods.slice(1);
    const { rows } = await db.query<{ first: string | null }>("select min(s.start_date)::text as first from core.sessions s where s.jurisdiction_id like '%state:oh/%' and exists (select 1 from core.bills b where b.session_id = s.id)");
    for (const p of old) expect(p.bills).toBe(rows[0]!.first && `${p.start.slice(0, 4)}-07-02` >= rows[0]!.first ? 0 : null);
    expect(seen[0]!.pages).toBeLessThan(120);
  } finally {
    await db.query("rollback to s");
  }
});
