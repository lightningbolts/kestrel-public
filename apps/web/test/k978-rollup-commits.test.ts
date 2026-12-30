// K-978 (decision 0875), point 8: what the lobbying pages show while a rollup is being written. The
// real rollup runs in another process and waits after each of its commits; between them the pages'
// own reads run. A reader may see older figures, or a list ahead of its totals that says so. They
// may never see a list and a total that disagree silently, an empty list, or a "not ready" message
// for a place that had data.
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { Client } from "pg";
import { STEPS_DB } from "./k978-state-setup";
import { readBillLobbying, readFiler, readOrg, readOverview, type Overview } from "@/lib/data/lobbyingPublic";

// The page asks who is reading, for its Follow button: here, nobody signed in (K-1225).
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined }), headers: async () => new Headers() }));

const host = process.env.KESTREL_DB_HOST ?? "localhost";
// The loaders open their own connections: to this test's database.
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${STEPS_DB}`;
const TODAY = "2026-12-23";
const PLACES = [
  { place: "wa", period: "2026-01-01" },
  { place: "us", period: "2025-01-01" },
  { place: "co", period: "2026-01-01" },
  { place: "il", period: "2026-01-01" },
  { place: "tx", period: "2026-01-01" },
];
let db: Client;
let web: Client;

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${STEPS_DB}` });
  web = new Client({ connectionString: `postgres://kestrel_web:kestrel_web@${host}:5432/${STEPS_DB}` });
  await Promise.all([db.connect(), web.connect()]);
});
afterAll(async () => {
  await Promise.all([db?.end(), web?.end()]);
});

/** Run the rollup with `batch` keys to a commit, calling `look` after each; `stopAfter` ends it early. */
async function rollup(batch: number, look: (step: string) => Promise<void>, stopAfter = Infinity): Promise<string[]> {
  const child = spawn("uv", ["run", "--frozen", "python", "tests/k978_stepped_rollup.py", String(batch)], {
    cwd: fileURLToPath(new URL("../../../services/ingest", import.meta.url)),
    env: { ...process.env, KESTREL_NORMALIZER_DATABASE_URL: `postgres://kestrel_normalizer:kestrel_normalizer@${host}:5432/${STEPS_DB}` },
    stdio: ["pipe", "pipe", "inherit"],
  });
  const steps: string[] = [];
  try {
    for await (const line of createInterface({ input: child.stdout })) {
      if (line === "done") break;
      if (!line.startsWith("step ")) continue;
      steps.push(line.slice(5));
      await look(line.slice(5));
      child.stdin.write(steps.length >= stopAfter ? "stop\n" : "\n");
      if (steps.length >= stopAfter) break;
    }
  } finally {
    child.stdin.end();
    await new Promise((resolve) => (child.exitCode === null ? child.once("exit", resolve) : resolve(null)));
  }
  return steps;
}

/** Every report's money changes, as a load that corrects a whole place writes it. */
const moveAll = () =>
  db.query(
    `update core.lobby_reports set compensation = compensation + 100, compensation_low = compensation_low + 100,
            compensation_high = compensation_high + 100, issues = issues,
            client_name_raw = client_name_raw || case when compensation is null and compensation_low is null then '.' else '' end,
            content_hash = decode(md5(content_hash::text || clock_timestamp()::text), 'hex'), changed_at = now()
      where removed_at is null`,
  );
const overview = (p: (typeof PLACES)[number]) => readOverview(web, { ...p, q: null, issue: null, page: 1 }, TODAY);
const cents = (list: (number | null)[]) => Math.round(list.reduce<number>((n, v) => n + (v ?? 0), 0) * 100);

/** The list's sum and the total over it, for a place where every report belongs to an organization. */
function agrees(o: Overview): boolean {
  const p = o.period!;
  return cents(o.spenders.map((s) => s.spendLow)) === cents([p.spendLow]) && (p.spendLow !== null || cents(o.spenders.map((s) => s.spend)) <= cents([p.spend]));
}

describe("while a rollup is being written", () => {
  it("never shows an empty list, a missing period, or a list and total that disagree without saying so", async () => {
    await moveAll();
    const before = new Map((await Promise.all(PLACES.map(async (p) => [p.place, await overview(p)] as const))));
    let said = 0;
    const seen = new Set<string>();
    const steps = await rollup(3, async (step) => {
      for (const p of PLACES) {
        const o = (await overview(p))!;
        const where = `${p.place} after ${step}`;
        expect(o.period, where).not.toBeNull();
        expect(o.spenders.length, where).toBeGreaterThan(0);
        expect(o.total, where).toBe(before.get(p.place)!.total);
        if (o.period!.updating) said += 1;
        else expect(agrees(o), where).toBe(true);
        if (p.place === "tx" && !agrees(o)) seen.add("tx list ahead of its total");
      }
      // An organization's page is whole: its summary and its periods are of one commit.
      const { rows } = await web.query<{ id: string }>("select org_id as id from core.lobby_org_summaries order by org_id limit 12");
      for (const { id } of rows) {
        const org = await readOrg(web, id);
        if (!org || "redirect" in org) throw new Error("no organization");
        expect(org.preparing, id).toEqual([]);
        expect(org.periods.reduce((n, x) => n + x.reports, 0), id).toBe(org.summary!.reports);
        expect(Object.keys(org.summary!.billCounts).length === 0, id).toBe(org.bills.length === 0);
      }
    });
    // More than one organization batch ran, and the list really was ahead of its total at some step.
    expect(steps.filter((s) => s.startsWith("org ")).length).toBeGreaterThan(3);
    expect(said).toBeGreaterThan(0);
    expect(seen.size).toBe(1);
    for (const p of PLACES) {
      const o = (await overview(p))!;
      expect(o.period!.updating, p.place).toBe(false);
      expect(agrees(o), p.place).toBe(true);
    }
  }, 60_000);

  it("commits the totals with the list when there is one batch, as on an ordinary day", async () => {
    await moveAll();
    const steps = await rollup(1500, async (step) => {
      if (!step.startsWith("org ")) return;
      for (const p of PLACES) {
        const o = (await overview(p))!;
        expect(o.period!.updating, `${p.place} after ${step}`).toBe(false);
        expect(agrees(o), `${p.place} after ${step}`).toBe(true);
      }
    });
    expect(steps.filter((s) => s.startsWith("org "))).toContain("org 0");
    const { rows } = await db.query("select 1 from core.lobby_rollup_digests where digest = '\\x00'::bytea");
    expect(rows).toEqual([]);
  }, 60_000);

  it("keeps saying so after a run that stopped half way, until the next one finishes", async () => {
    await moveAll();
    await rollup(3, async () => undefined, 1);
    const marked = (await Promise.all(PLACES.map(overview))).filter((o) => o!.period!.updating);
    expect(marked.length).toBe(1);
    await rollup(3, async () => undefined);
    for (const p of PLACES) expect((await overview(p))!.period!.updating, p.place).toBe(false);
  }, 60_000);

  it("shows a bill and a lobbyist whole at every commit", async () => {
    await moveAll();
    const bill = (await web.query<{ id: string }>("select bill_id as id from core.lobby_bill_summaries order by orgs desc, bill_id limit 1")).rows[0]!.id;
    const filer = (await web.query<{ key: string }>("select filer_key as key from core.lobby_filer_summaries where filer_key like 'tx-%' order by reports desc, filer_key limit 1")).rows[0]!.key;
    const orgs = (await readBillLobbying(web, bill))!.total;
    await rollup(3, async (step) => {
      expect((await readBillLobbying(web, bill))!.total, step).toBe(orgs);
      const f = (await readFiler(web, filer))!;
      expect(f.periods.reduce((n, p) => n + p.reports, 0), step).toBe(f.reports);
      for (const p of f.periods) expect(cents(p.clientList.map((c) => c.low ?? null)), step).toBe(cents([p.compensationLow]));
    });
  }, 60_000);
});

const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");
async function orgPage(id: string): Promise<string> {
  const mod = (await import("@/app/(public)/lobbying/orgs/[id]/page")) as unknown as { default: (p: unknown) => Promise<React.ReactElement> };
  return text(renderToStaticMarkup(await mod.default({ params: Promise.resolve({ id }), searchParams: Promise.resolve({}) })));
}

describe("a commit between two statements of one page", () => {
  /** Run `load`; the first statement that matches `at` waits until `commit` is done on another connection. */
  async function during<T>(at: RegExp, commit: () => Promise<unknown>, load: () => Promise<T>): Promise<{ value: T; begins: string[]; ran: boolean }> {
    const real = Client.prototype.query as (...a: unknown[]) => unknown;
    const begins: string[] = [];
    let ran = false;
    const spy = vi.spyOn(Client.prototype, "query").mockImplementation(function (this: Client, ...args: unknown[]) {
      const sql = typeof args[0] === "string" ? args[0] : ((args[0] as { text?: string })?.text ?? "");
      if ((this as unknown) !== db && /^begin/.test(sql)) begins.push(sql);
      if ((this as unknown) === db || ran || !at.test(sql)) return real.apply(this, args) as never;
      ran = true;
      return commit().then(() => real.apply(this, args)) as never;
    });
    try {
      return { value: await load(), begins, ran };
    } finally {
      spy.mockRestore();
    }
  }

  it("never puts an older total over a newer list", async () => {
    const { loadLobbyOverview } = await import("@/lib/data/lobbyingLoads");
    const add = async (n: number) => {
      const row = "jurisdiction_id = 'ocd-jurisdiction/country:us/state:or/government' and period_start = '2025-01-01'";
      await db.query("begin");
      await db.query(`update core.lobby_org_periods set spend = spend + ${n} where ${row} and org_id = (select org_id from core.lobby_org_periods where ${row} order by spend desc limit 1)`);
      await db.query(`update core.lobby_jurisdiction_periods set spend = spend + ${n} where ${row}`);
      await db.query("commit");
    };
    const f = { place: "or", period: "2025-01-01", q: null, issue: null, page: 1 };
    const before = (await overview({ place: "or", period: "2025-01-01" }))!.period!.spend;
    try {
      const { value, ran } = await during(/order by[\s\S]*limit \$\d+ offset \$\d+/, () => add(1000), () => loadLobbyOverview(JSON.stringify(f)));
      expect(ran).toBe(true);
      expect(value!.period!.spend).toBe(before);
      expect(cents(value!.spenders.map((s) => s.spend))).toBe(cents([value!.period!.spend]));
    } finally {
      await add(-1000);
    }
  }, 30_000);

  it("reads every lobbying entry of several statements in one snapshot", async () => {
    const loads = await import("@/lib/data/lobbyingLoads");
    const { rows } = await db.query<{ org: string; bill: string; filer: string }>(
      `select ob.org_id as org, ob.bill_id as bill, ob.filings->0->>'key' as filer from core.lobby_org_bills ob order by ob.bill_id, ob.org_id limit 1`,
    );
    const id = rows[0]!;
    const f = { place: "wa", period: null, q: null, issue: null, page: 1 };
    for (const [name, load] of Object.entries({
      overview: () => loads.loadLobbyOverview(JSON.stringify(f)),
      csv: () => loads.loadSpendersCsv(f),
      org: () => loads.loadLobbyOrg(id.org),
      filer: () => loads.loadLobbyFiler(id.filer),
      bill: () => loads.loadBillLobbying(id.bill),
    })) {
      const { value, begins } = await during(/^never$/, async () => undefined, load as () => Promise<unknown>);
      expect(value, name).toBeTruthy();
      expect(begins, name).toEqual([expect.stringMatching(/^begin isolation level repeatable read read only;/)]);
    }
  }, 30_000);
});

describe("stated positions between a load and its rollup", () => {
  it("stay those of the filings beside them, in every read, until the rollup writes both", async () => {
    const { rows } = await db.query<{ org: string; bill: string }>(
      `select ob.org_id as org, ob.bill_id as bill from core.lobby_org_bills ob join core.orgs o on o.id = ob.org_id
         join core.bills b on b.id = ob.bill_id where b.identifier = 'HB 9780' and o.name = 'Busy Bill Client 04'`,
    );
    const { org, bill } = rows[0]!;
    const read = async () => {
      const page = (await readOrg(web, org)) as { bills: { billId: string; filingCount: number; positions?: { position: string }[] }[] };
      const mine = page.bills.find((b) => b.billId === bill)!;
      let list: string[] = [];
      for (let n = 1; n <= 3; n++) {
        const found = (await readBillLobbying(web, bill, n))!.orgs.find((o) => o.orgId === org);
        if (found) list = found.positions!.map((p) => p.position);
      }
      return { filings: mine.filingCount, page: mine.positions!.map((p) => p.position), list };
    };
    const before = await read();
    expect(before).toEqual({ filings: 2, page: ["support"], list: ["support"] });
    // The March report is amended to oppose, and February's is removed.
    const change = (sql: string) => db.query(`update core.lobby_reports set ${sql}, changed_at = now() where org_id = $1 and period_start = $2`, [org, sql.startsWith("removed") ? "2026-02-01" : "2026-03-01"]);
    await change(`positions = jsonb_set(positions, '{0,position}', '"oppose"')`);
    await change("removed_at = now()");
    expect(await read()).toEqual(before);
    await rollup(1500, async () => undefined);
    expect(await read()).toEqual({ filings: 1, page: ["oppose"], list: ["oppose"] });
  }, 60_000);

  it("are read from the stored rows, however many clients a firm has", async () => {
    const asked: string[] = [];
    const spy = { query: (...a: unknown[]) => (asked.push(String(a[0])), (web.query as (...b: unknown[]) => unknown)(...a)) } as never;
    const firm = (await readFiler(spy, "co-9780"))!;
    expect(firm.periods[0]!.clients).toBe(60);
    expect(firm.bills[0]!.positions!.length).toBeGreaterThan(2);
    expect(asked.filter((sql) => /lobby_reports|lobby_bill_links/.test(sql))).toEqual([]);
  });
});

describe("a place's first rollup", () => {
  it("never says a source gives no amounts, gives them, or names no bill before its totals say so", async () => {
    // As a new state is: read by its loader, and rolled up never.
    const ids = PLACES.filter((p) => ["co", "il"].includes(p.place)).map((p) => `ocd-jurisdiction/country:us/state:${p.place}/government`);
    for (const table of ["org_periods", "org_bills", "filer_periods", "filer_summaries", "bill_summaries", "jurisdiction_periods", "rollup_digests"]) {
      await db.query(`delete from core.lobby_${table} where jurisdiction_id = any($1)`, [ids]);
    }
    await db.query("delete from ingest.cursors where adapter = 'lobby-rollups' and jurisdiction_id = any($1)", [ids]);
    await db.query("update core.lobby_sources set read_at = null where jurisdiction_id = any($1)", [ids]);
    // Illinois has a session and a bill here, as in production: with none, its bills are not counted at all (K-1005).
    await db.query(
      `with r as (insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version) values ('openstates', $1, 'backfill', 'succeeded', 't') returning id),
            s as (insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date) values ($1, '2978', '2978', 'regular', true, '2025-01-08') returning id)
       insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at, last_run_id)
       select $1, s.id, 'HB', 978, 'HB 978', 'A bill', 'introduced', 'x', now(), r.id from r, s`,
      [ids.find((id) => id.includes("state:il"))],
    );
    const seen = new Set<string>();
    await rollup(3, async (step) => {
      if (!step.startsWith("org ")) return;
      const { rows } = await db.query<{ id: string; abbr: string }>(
        `select distinct on (j.abbr) p.org_id as id, j.abbr from core.lobby_org_periods p join core.jurisdictions j on j.id = p.jurisdiction_id
          where p.jurisdiction_id = any($1) and p.bills = 0 and not exists (select 1 from core.lobby_jurisdiction_periods t where t.jurisdiction_id = p.jurisdiction_id)
            and not exists (select 1 from core.lobby_org_periods o where o.org_id = p.org_id and o.jurisdiction_id <> p.jurisdiction_id)
          order by j.abbr, p.spend desc nulls last, p.org_id`,
        [ids],
      );
      for (const { id, abbr } of rows) {
        if (seen.has(abbr)) continue;
        seen.add(abbr);
        const words = await orgPage(id);
        expect(words, abbr).not.toMatch(/do not name bills|Registrations only|Registrations over time/);
        expect(words, abbr).toContain("No report names a bill Kestrel holds");
        if (abbr === "il") {
          expect(words).toContain("None of these reports gives an amount.");
          expect(words).not.toMatch(/Spending|Not reported|Counted from/);
        } else expect(words).toContain("Spending over time");
      }
    });
    expect([...seen].sort()).toEqual(["co", "il"]);
    const il = (await db.query<{ id: string }>("select org_id as id from core.lobby_org_periods where jurisdiction_id = $1 order by org_id limit 1", [ids[1]])).rows[0]!.id;
    expect(await orgPage(il)).toContain("Registrations only");
  }, 90_000);
});
