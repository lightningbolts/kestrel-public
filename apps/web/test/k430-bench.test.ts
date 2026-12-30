// K-430 (decision 0500): times the web app's slowest reads on the production-sized local sample
// (test/k430-sample.sql). Skipped unless K430_BENCH_URL names the sample database; it never runs
// in `make test`.
//
//   K430_BENCH_URL=postgres://kestrel:kestrel@localhost:5432/kestrel_k430_perf \
//     npx vitest run test/k430-bench.test.ts
//
// For each read: "cold" is the first call after every shared buffer of the database is evicted
// (pg_buffercache_evict; the operating system's cache stays warm), "warm" the median of five
// calls after it. Then each statement of one more call runs under explain (analyze, buffers); the
// plans go to K430_BENCH_OUT (default /tmp/k430-bench.txt). K430_BENCH_ONLY=<name,...> runs some.
import { appendFileSync, writeFileSync } from "node:fs";
import { Client, type ClientBase } from "pg";
import { describe, expect, it } from "vitest";
import { floorVotePage } from "@/lib/data/floorVotes";
import { recentVotes } from "@/lib/data/people";
import {
  floorVoteCountNational,
  listBills,
  recentActions,
  recentActionsNational,
  recentFloorVotesNational,
  upcomingHearings,
} from "@/lib/data/public";
import { changedSides, type VoteHead } from "@/lib/data/votePage";
import { whoCouldOffer } from "@/lib/data/drafts";
import { voteRecord } from "@/lib/data/voteRecord";
import { TOOL_BY_NAME, type ToolContext } from "@/lib/mcp/tools";
import type { WorkspaceTx } from "@/lib/db";

const url = process.env.K430_BENCH_URL;
const out = process.env.K430_BENCH_OUT ?? "/tmp/k430-bench.txt";
const only = process.env.K430_BENCH_ONLY?.split(",");

type Ids = { current: string; former: string; caReps: string[]; billId: string; chamberId: string };

const person = async (c: ClientBase, sortName: string) =>
  (await c.query<{ id: string }>("select id from core.people where sort_name = $1", [sortName])).rows[0]!.id;

const mcp = (c: ClientBase, args: Record<string, unknown>) => {
  const ctx: ToolContext = {
    userId: "00000000-0000-0000-0000-000000000000",
    tier: "public",
    origin: "https://kestrel.test",
    shared: (_key, read) => read(c),
    cached: null,
  };
  return TOOL_BY_NAME.get("search_bills")!.run(ctx, args);
};

const CASES: Record<string, (c: ClientBase, ids: Ids) => Promise<unknown>> = {
  floorListUs: (c) => floorVotePage(c, "k430-us", { page: 1 }),
  floorListUsHousePage21: (c) => floorVotePage(c, "k430-us", { chamberId: "k430-us-lower", page: 21 }),
  floorListCa: (c) => floorVotePage(c, "k430-ca", { page: 1 }),
  recentVotesCurrent: (c, ids) => recentVotes(c, [ids.current], 15),
  recentVotesFormer: (c, ids) => recentVotes(c, [ids.former], 15),
  recentVotesReps: (c, ids) => recentVotes(c, ids.caReps, 3),
  mcpSearchNy: (c) => mcp(c, { query: "water", state: "ny" }),
  mcpSearchAll: (c) => mcp(c, { query: "housing" }),
  billListNy: (c) => listBills(c, { abbrs: ["ny"], limit: 51 }),
  changedSides: (c, ids) =>
    changedSides({ client: c } as never, { billId: ids.billId, chamberId: ids.chamberId } as VoteHead),
  whoCouldOffer: (c, ids) => whoCouldOffer({ client: c } as unknown as WorkspaceTx, ids.billId),
  recentActionsNational: (c) => recentActionsNational(c, { today: "2026-12-02" }),
  recentActionsNy: (c) => recentActions(c, "ny", { today: "2026-12-02" }),
  floorVotesNational: (c) => recentFloorVotesNational(c, 8),
  floorVoteCountNational: (c) => floorVoteCountNational(c),
  voteRecordCurrent: (c, ids) => voteRecord(c, ids.current, { session: null, filter: "all", q: "", before: null }),
  voteRecordFormerNay: (c, ids) => voteRecord(c, ids.former, { session: null, filter: "nay", q: "", before: null }),
  hearingsNational: (c) => upcomingHearings(c, { days: 7, wholeDays: true, now: new Date("2026-12-02T20:00Z") }),
  hearingsBill: (c, ids) => upcomingHearings(c, { billId: ids.billId, days: 60, now: new Date("2026-12-02T20:00Z") }),
  hearingsNy: (c) =>
    upcomingHearings(c, { abbr: "ny", days: 7, fromDay: "2026-11-30", wholeDays: true }),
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

describe.skipIf(!url)("K-430 bench", () => {
  it("times each read cold and warm", async () => {
    const c = new Client({ connectionString: url });
    await c.connect();
    const first = await c.query<{ bill_id: string; chamber_id: string }>(
      `select s.bill_id, s.chamber_id from core.vote_changed_sides s
        where s.bill_id = (select v.bill_id from core.votes v where v.chamber_id = 'k430-us-lower' and v.bill_id is not null
                            order by v.voted_on desc, v.id desc limit 1)
        limit 1`,
    );
    const ids: Ids = {
      current: await person(c, "k430-us-lower00011"),
      former: await person(c, "k430-us-lower00010"),
      caReps: [await person(c, "k430-ca-lower00011"), await person(c, "k430-ca-lower00021"), await person(c, "k430-ca-upper00011")],
      billId: first.rows[0]!.bill_id,
      chamberId: first.rows[0]!.chamber_id,
    };
    writeFileSync(out, `K-430 bench ${new Date().toISOString()}\n`);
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
      const rows = Array.isArray(result) ? result.length : JSON.stringify(result).length;
      const line = `${name}: cold ${cold.toFixed(1)} ms, warm ${warm[2]!.toFixed(1)} ms, result ${rows}`;
      console.log(line);
      appendFileSync(out, `\n=== ${line}\n${log.join("\n---\n")}\n`);
      if (process.env.K430_BENCH_SHOW) appendFileSync(out, `${JSON.stringify(result).slice(0, 2000)}\n`);
      expect(cold).toBeGreaterThan(0);
    }
    await c.end();
  }, 3_600_000);
});
