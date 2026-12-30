// K-303: the alert settings list of one-bill rules reads core.bills by its primary key, and a rule
// whose bill id is not a uuid matches no bill instead of failing the page.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { BILL_ALERTS_SQL, billAlerts, saveBillAlert } from "@/lib/data/billAlerts";
import { addBills, createList } from "@/lib/data/lists";
import { admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `alerts-key-${t}`;
let core: Core;
let owner: { id: string };
let wsId: string;

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Kira");
  wsId = await makeWorkspace(owner.id, slug, "Alerts by key");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'advocate' where id = $1", [wsId]);
  } finally {
    await c.end();
  }
  const listId = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Tracked", null));
  await inWorkspace(owner.id, slug, (tx) => addBills(tx, listId, core.jurisdictionId, core.bills[0]!.identifier));
  await inWorkspace(owner.id, slug, (tx) =>
    saveBillAlert(tx, { kind: "bill", id: core.bills[0]!.id }, { on: true, types: ["vote.recorded"], channels: ["email"] }),
  );
}, 30_000);

afterAll(async () => cleanup(t), 30_000);

describe("one-bill alert rules", () => {
  it("list the rule's bill, and skip a rule whose bill id is not a uuid", async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
         values ($1, $2, '{"bills": ["not-a-bill"]}', '{vote.recorded}', 'email', 'instant')`,
        [wsId, owner.id],
      );
    } finally {
      await c.end();
    }
    const listed = await inWorkspace(owner.id, slug, (tx) => billAlerts(tx));
    expect(listed).toEqual([expect.objectContaining({ billId: core.bills[0]!.id, tracked: true, on: true })]);
  });

  it("read core.bills by its primary key", async () => {
    const c = await admin();
    try {
      await c.query("begin");
      // The test database has a handful of bills, so the planner would hash them all; with hash and
      // merge joins off it must use a key lookup, which only an indexable join condition allows.
      await c.query("set local enable_seqscan = off");
      await c.query("set local enable_hashjoin = off");
      await c.query("set local enable_mergejoin = off");
      // A bitmap scan of bills_pkey is also a key lookup, but the planner picks between it and an
      // index scan by row estimates that move with the test data; pin the plain index scan.
      await c.query("set local enable_bitmapscan = off");
      // No index on app.alert_rules serves this read, so its sequential scan stays, at the 1e10 cost a
      // disabled scan carries. Plans within 1% of that look equal to the planner, and once other files
      // had made core.bills large enough for parallel workers it took a sort of every bill with a join
      // filter (K-1036). Without workers it compares the lookups again.
      await c.query("set local max_parallel_workers_per_gather = 0");
      const plan = (
        await c.query<{ "QUERY PLAN": string }>(`explain ${BILL_ALERTS_SQL}`, [wsId, owner.id, ["email"]])
      ).rows
        .map((r) => r["QUERY PLAN"])
        .join("\n");
      // A key lookup per rule, not a walk of the whole index or table with a join filter.
      expect(plan).toMatch(/Index Scan using bills_pkey on bills b\s+[^\n]*\n\s+Index Cond: \(id = CASE/);
      expect(plan).not.toMatch(/Seq Scan on bills|Join Filter: \(\(b\.id\)::text/);
    } finally {
      await c.query("rollback");
      await c.end();
    }
  });
});
