// K-437 (decision 0495): times the workspace layout's loaders and the people feed on the
// production-sized local sample (test/k430-sample.sql, then test/k437-sample.sql). Skipped unless
// K437_BENCH_URL names the sample database as kestrel_web and K437_BENCH_ADMIN_URL as the
// superuser (to evict buffers); it never runs in `make test`.
//
//   K437_BENCH_URL=postgres://kestrel_web:kestrel_web@localhost:5432/kestrel_k437_perf \
//   K437_BENCH_ADMIN_URL=postgres://kestrel:kestrel@localhost:5432/kestrel_k437_perf \
//     npx vitest run test/k437-bench.test.ts
//
// Each read runs as kestrel_web inside inWorkspace, so row-level security applies as in
// production. "cold" is the first call after every shared buffer of the database is evicted
// (pg_buffercache_evict; the operating system's cache stays warm), "warm" the median of five
// calls after it. Then each statement of one more call runs under explain (analyze, buffers); the
// plans go to K437_BENCH_OUT (default /tmp/k437-bench.txt). K437_BENCH_ONLY=<name,...> runs some.
import { appendFileSync, writeFileSync } from "node:fs";
import { Client, type ClientBase } from "pg";
import { describe, expect, it } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { folderTree } from "@/lib/data/lists";
import { folderNews } from "@/lib/data/seen";
import { viewedCount } from "@/lib/data/views";
import { FEED_PAGE, followedPeople, peopleFeed, peopleNewCount } from "@/lib/data/follows";
import { workspaceMenu } from "@/lib/data/menu";
import { unreadCount } from "@/lib/data/inbox";
import { savedBillOpen } from "@/lib/data/billOpen";

const url = process.env.K437_BENCH_URL;
const adminUrl = process.env.K437_BENCH_ADMIN_URL;
const out = process.env.K437_BENCH_OUT ?? "/tmp/k437-bench.txt";
const only = process.env.K437_BENCH_ONLY?.split(",");

// The owner never marked the folder seen (floor: the follow date, 2026-09-15); the member did on
// 2026-12-02. The quiet workspace follows ten former members with no event at all since its
// floor (2026-01-01), the walk's worst case: it reads every event of the feed's three types.
const USERS = {
  owner: "00000000-0000-7000-8000-000000437001",
  member: "00000000-0000-7000-8000-000000437002",
  quiet: "00000000-0000-7000-8000-000000437003",
};
const slugOf = (user: string) => (user === USERS.quiet ? "k437-quiet" : "k437-platforms");

const inWs = <T>(c: ClientBase, user: string, fn: (tx: WorkspaceTx) => Promise<T>) =>
  inWorkspace(user, slugOf(user), fn, { client: c, readOnly: true });

/** The layout's data, in the order app/w/[ws]/layout.tsx reads it. */
async function layout(c: ClientBase, user: string) {
  const tree = await inWs(c, user, async (tx) => ({
    ...(await folderTree(tx)),
    news: await folderNews(tx),
    viewed: await viewedCount(tx),
    follows: { count: (await followedPeople(tx)).length, fresh: await peopleNewCount(tx, 1) },
  }));
  return { tree, menu: await workspaceMenu(user, { client: c }), unread: await unreadCount(user, { client: c }), open: await savedBillOpen(user, { client: c }) };
}

const CASES: Record<string, (c: ClientBase) => Promise<unknown>> = {
  folderTree: (c) => inWs(c, USERS.owner, folderTree),
  folderNews: (c) => inWs(c, USERS.owner, async (tx) => [...(await folderNews(tx)).lists]),
  viewedCount: (c) => inWs(c, USERS.owner, viewedCount),
  followedPeople: (c) => inWs(c, USERS.owner, followedPeople),
  peopleNewCountOwner: (c) => inWs(c, USERS.owner, (tx) => peopleNewCount(tx)),
  peopleNewCountMember: (c) => inWs(c, USERS.member, (tx) => peopleNewCount(tx)),
  peopleNewCountQuiet: (c) => inWs(c, USERS.quiet, (tx) => peopleNewCount(tx)),
  peopleFeedOnePerson: (c) => inWs(c, USERS.owner, async (tx) => peopleFeed(tx, null, FEED_PAGE + 1, (await followedPeople(tx))[0]!.personId)),
  peopleAnyNewOwner: (c) => inWs(c, USERS.owner, (tx) => peopleNewCount(tx, 1)),
  peopleAnyNewQuiet: (c) => inWs(c, USERS.quiet, (tx) => peopleNewCount(tx, 1)),
  workspaceMenu: (c) => workspaceMenu(USERS.owner, { client: c }),
  unreadCount: (c) => unreadCount(USERS.owner, { client: c }),
  savedBillOpen: (c) => savedBillOpen(USERS.owner, { client: c }),
  peopleFeedOwner: (c) => inWs(c, USERS.owner, (tx) => peopleFeed(tx, null, FEED_PAGE + 1)),
  peopleFeedOwnerPage2: async (c) => {
    const first = await inWs(c, USERS.owner, (tx) => peopleFeed(tx, null, FEED_PAGE + 1));
    const last = first[FEED_PAGE - 1];
    if (!last) return [];
    return inWs(c, USERS.owner, (tx) =>
      peopleFeed(tx, { at: last.cursor, eventId: last.eventId, personId: last.personId }, FEED_PAGE + 1),
    );
  },
  peopleFeedQuiet: (c) => inWs(c, USERS.quiet, (tx) => peopleFeed(tx, null, FEED_PAGE + 1)),
  layoutOwner: (c) => layout(c, USERS.owner),
  layoutMember: (c) => layout(c, USERS.member),
  layoutQuiet: (c) => layout(c, USERS.quiet),
};

async function evict(admin: ClientBase) {
  await admin.query(
    `select count(pg_buffercache_evict(bufferid)) from pg_buffercache
      where reldatabase = (select oid from pg_database where datname = current_database())`,
  );
}

/** A client whose queries run under explain (analyze, buffers) and are written to `log`. */
function explaining(c: Client, log: string[]): ClientBase {
  return new Proxy(c, {
    get(target, prop, receiver) {
      if (prop !== "query") return Reflect.get(target, prop, receiver);
      return async (text: unknown, params?: unknown[]) => {
        const sql = typeof text === "string" ? text : (text as { text?: string }).text ?? "";
        if (typeof text === "string" && !/^\s*(set|select set_config|begin|commit|rollback)/i.test(sql)) {
          const plan = await target.query<{ "QUERY PLAN": string }>(`explain (analyze, buffers) ${sql}`, params);
          log.push(plan.rows.map((r) => r["QUERY PLAN"]).join("\n"));
        }
        return (target.query as (t: unknown, p?: unknown[]) => Promise<unknown>)(text, params);
      };
    },
  }) as ClientBase;
}

describe.skipIf(!url || !adminUrl)("K-437 bench", () => {
  it("times each layout loader and the people feed cold and warm", async () => {
    const c = new Client({ connectionString: url });
    const admin = new Client({ connectionString: adminUrl });
    await c.connect();
    await admin.connect();
    await admin.query("create extension if not exists pg_buffercache");
    writeFileSync(out, `K-437 bench ${new Date().toISOString()}\n`);
    for (const [name, run] of Object.entries(CASES)) {
      if (only && !only.includes(name)) continue;
      await evict(admin);
      let t = performance.now();
      const result = await run(c);
      const cold = performance.now() - t;
      const warm: number[] = [];
      for (let i = 0; i < 5; i++) {
        t = performance.now();
        await run(c);
        warm.push(performance.now() - t);
      }
      warm.sort((a, b) => a - b);
      const log: string[] = [];
      if (!name.startsWith("layout")) await run(explaining(c, log));
      const size = Array.isArray(result) ? `${result.length} rows` : JSON.stringify(result).slice(0, 120);
      const line = `${name}: cold ${cold.toFixed(1)} ms, warm ${warm[2]!.toFixed(1)} ms, result ${size}`;
      console.log(line);
      appendFileSync(out, `\n=== ${line}\n${log.join("\n---\n")}\n`);
      expect(cold).toBeGreaterThan(0);
    }
    await c.end();
    await admin.end();
  }, 3_600_000);
});
