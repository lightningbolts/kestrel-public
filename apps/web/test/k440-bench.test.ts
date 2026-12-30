// K-440 (decision 0498): times the web reads K-440 speeds on the production-sized local sample
// (test/k430-sample.sql, then test/k440-sample.sql). Skipped unless K440_BENCH_URL names the sample
// database; it never runs in `make test`.
//
//   K440_BENCH_URL=postgres://kestrel:kestrel@localhost:5432/kestrel_k430_perf \
//     npx vitest run test/k440-bench.test.ts
//
// As in test/k430-bench.test.ts: "cold" is the first call after every shared buffer of the database
// is evicted (pg_buffercache_evict; the operating system's cache stays warm), "warm" the median of
// five calls after it. Then each statement of one more call runs under explain (analyze, buffers);
// the plans go to K440_BENCH_OUT (default /tmp/k440-bench.txt). K440_BENCH_ONLY=<name,...> runs some.
import { appendFileSync, writeFileSync } from "node:fs";
import { Client, type ClientBase } from "pg";
import { describe, expect, it } from "vitest";
import { directoryPage, type DirectoryQuery } from "@/lib/data/directory";
import { sessionVoteGrid } from "@/lib/data/people";
import { countBills, listBills, recentFloorVotesNational, type BillListFilters } from "@/lib/data/public";
import { filterMenus } from "@/lib/data/bill-filters";
import { searchAll } from "@/lib/data/search";
import { voteRecord, type VoteFilter } from "@/lib/data/voteRecord";

const url = process.env.K440_BENCH_URL;
const out = process.env.K440_BENCH_OUT ?? "/tmp/k440-bench.txt";
const only = process.env.K440_BENCH_ONLY ? process.env.K440_BENCH_ONLY.split(",") : null;

type Ids = { caReps: string[]; usReps: string[]; current: string; former: string; olderCursor: string | null };

const person = async (c: ClientBase, sortName: string) =>
  (await c.query<{ id: string }>("select id from core.people where sort_name = $1", [sortName])).rows[0]!.id;

const dir = (f: Partial<DirectoryQuery>): DirectoryQuery => ({
  leg: [],
  chamber: "all",
  party: "all",
  status: "current",
  committee: [],
  sort: "name",
  q: "",
  page: 1,
  ...f,
});

const jur = (abbr: string) => ({
  id: `k430-${abbr}`,
  abbr,
  name: abbr.toUpperCase(),
  legislatureName: `${abbr.toUpperCase()} Legislature`,
  timezone: "America/New_York",
});

// A filtered list's total and its first page, as the bill list reads them.
const billList = async (c: ClientBase, f: BillListFilters) => {
  const total = await countBills(c, f);
  const rows = await listBills(c, { ...f, limit: 51 });
  return { total, rows: rows.length };
};

export const CASES: Record<string, (c: ClientBase, ids: Ids) => Promise<unknown>> = {
  directoryAll: (c) => directoryPage(c, dir({})),
  directoryAllPage40: (c) => directoryPage(c, dir({ page: 40 })),
  directoryUs: (c) => directoryPage(c, dir({ leg: ["us"] })),
  directoryUsDistrict: (c) => directoryPage(c, dir({ leg: ["us"], sort: "district" })),
  directoryUsFormer: (c) => directoryPage(c, dir({ leg: ["us"], status: "former" })),
  directoryAllEveryone: (c) => directoryPage(c, dir({ status: "all" })),
  directoryCa: (c) => directoryPage(c, dir({ leg: ["ca"] })),
  directoryUsActivity: (c) => directoryPage(c, dir({ leg: ["us"], sort: "activity" })),
  floorVotesNational: (c) => recentFloorVotesNational(c, 8),
  billsLowerNational: (c) => billList(c, { chamber: "lower" }),
  billsNyLower: (c) => billList(c, { abbrs: ["ny"], chamber: "lower" }),
  billsUsUpper: (c) => billList(c, { abbrs: ["us"], chamber: "upper" }),
  billsNyEnacted: (c) => billList(c, { abbrs: ["ny"], stages: ["enacted"] }),
  billsUsWater: (c) => billList(c, { abbrs: ["us"], q: "water" }),
  billsCaFrom: (c) => billList(c, { abbrs: ["ca"], from: "2026-06-01" }),
  subjectsNy: (c) => filterMenus(c, jur("ny")),
  subjectsUs: (c) => filterMenus(c, jur("us")),
  gridCa: (c, ids) => sessionVoteGrid(c, ids.caReps),
  gridUs: (c, ids) => sessionVoteGrid(c, ids.usReps),
  searchWater: (c) => searchAll(c, "water"),
  searchNumber: (c) => searchAll(c, "hb 1200"),
  searchName: (c) => searchAll(c, "member"),
  // The vote record's variants (K-430's rewrite), for a current and a former U.S. House member.
  ...Object.fromEntries(
    (["all", "voted", "aye", "nay", "nv", "broke"] as VoteFilter[]).flatMap((filter) => [
      [`record_${filter}`, (c: ClientBase, ids: Ids) => voteRecord(c, ids.current, { session: null, filter, q: "", before: null })],
      [`recordFormer_${filter}`, (c: ClientBase, ids: Ids) => voteRecord(c, ids.former, { session: null, filter, q: "", before: null })],
    ]),
  ),
  recordSearch: (c, ids) => voteRecord(c, ids.current, { session: null, filter: "all", q: "water", before: null }),
  recordPage2: (c, ids) => voteRecord(c, ids.current, { session: null, filter: "all", q: "", before: ids.olderCursor }),
  recordOldSession: (c, ids) => voteRecord(c, ids.former, { session: "117", filter: "all", q: "", before: null }),
};

async function evict(c: ClientBase) {
  await c.query(
    `select count(pg_buffercache_evict(bufferid)) from pg_buffercache
      where reldatabase = (select oid from pg_database where datname = current_database())`,
  );
}

/** A client whose queries run under explain (analyze, buffers) and are written to `log`. */
function explaining(c: Client, log: string[]): ClientBase {
  return new Proxy(c, {
    get(target, prop, receiver) {
      if (prop !== "query") return Reflect.get(target, prop, receiver);
      return async (text: string, params?: unknown[]) => {
        if (/^\s*(set|select set_config|begin|commit)/i.test(text)) return target.query(text, params);
        const plan = await target.query<{ "QUERY PLAN": string }>(`explain (analyze, buffers) ${text}`, params);
        log.push(plan.rows.map((r) => r["QUERY PLAN"]).join("\n"));
        return target.query(text, params);
      };
    },
  }) as ClientBase;
}

describe.skipIf(!url)("K-440 bench", () => {
  it("times each read cold and warm", async () => {
    const c = new Client({ connectionString: url });
    await c.connect();
    // searchAll sets a local statement timeout, which needs a transaction.
    await c.query("begin");
    const ids: Ids = {
      caReps: [await person(c, "k430-ca-lower00111"), await person(c, "k430-ca-lower00211"), await person(c, "k430-ca-upper00111")],
      usReps: [await person(c, "k430-us-lower00111"), await person(c, "k430-us-upper00111"), await person(c, "k430-us-upper00121")],
      current: await person(c, "k430-us-lower00111"),
      former: await person(c, "k430-us-lower00100"),
      olderCursor: null,
    };
    ids.olderCursor = (await voteRecord(c, ids.current, { session: null, filter: "all", q: "", before: null })).older;
    writeFileSync(out, `K-440 bench ${new Date().toISOString()}\n`);
    for (const [name, run] of Object.entries(CASES)) {
      if (only && !only.includes(name)) continue;
      await evict(c);
      let t = performance.now();
      const result = await run(c, ids);
      const cold = performance.now() - t;
      const warm: number[] = [];
      for (let i = 0; i < 5; i++) {
        t = performance.now();
        await run(c, ids);
        warm.push(performance.now() - t);
      }
      warm.sort((a, b) => a - b);
      const log: string[] = [];
      await run(explaining(c, log), ids);
      const size = JSON.stringify(result, (_k, v) => (v instanceof Map ? [...v] : v)).length;
      const line = `${name}: cold ${cold.toFixed(1)} ms, warm ${warm[2]!.toFixed(1)} ms, result ${size} chars`;
      console.log(line);
      appendFileSync(out, `\n=== ${line}\n${log.join("\n---\n")}\n`);
      expect(cold).toBeGreaterThan(0);
    }
    await c.query("rollback");
    await c.end();
  }, 3_600_000);
});
