// K-949: "Mark all as seen" clears the new-actions mark on the pick-up cards too; the card reads
// the seen mark as well as the bill's last view.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { billNews, markSeen } from "@/lib/data/seen";
import { historyStats, recentBills, viewHistory } from "@/lib/data/views";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined }) }));

const t = tag();
const slug = `k949seen-${t}`;
let core: Core;
let owner: { id: string };
let wsId: string;
let listId: string;
let runId: string;
const keys: string[] = [];

async function event(billId: string, key: string, detectedAt: string): Promise<void> {
  const c = await admin();
  try {
    const k = await c.query<{ id: string }>(
      "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id",
      [billId, key],
    );
    keys.push(k.rows[0]!.id);
    await c.query(
      `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
       values ($1, $2, 'action.added', '2027-02-20', $3::timestamptz, '{"description": "Third reading, passed."}', $4)`,
      [k.rows[0]!.id, billId, detectedAt, runId],
    );
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive");
  wsId = await makeWorkspace(owner.id, slug, "K-949 seen");
  listId = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Housing", null));
  await inWorkspace(owner.id, slug, (tx) => addBills(tx, listId, core.jurisdictionId, "HB 1, HB 2"));
  const c = await admin();
  try {
    const r = await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
       values ('k949-seen', $1, 'live', 'succeeded', 'test') returning id`,
      [core.jurisdictionId],
    );
    runId = r.rows[0]!.id;
  } finally {
    await c.end();
  }
  // The reader looked at both bills before the events arrived.
  await inWorkspace(owner.id, slug, (tx) =>
    tx.client.query(
      `insert into app.bill_views (workspace_id, user_id, bill_id, surface, viewed_at)
       values ($1, $2, $3, 'workspace', now() - interval '1 hour'),
              ($1, $2, $4, 'workspace', now() - interval '1 hour')`,
      [tx.ws.id, owner.id, core.bills[0]!.id, core.bills[1]!.id],
    ),
  );
  const at = new Date(Date.now() + 300).toISOString();
  await event(core.bills[0]!.id, `k949-${t}-a`, at);
  await event(core.bills[1]!.id, `k949-${t}-b`, at);
});

afterAll(async () => {
  const c = await admin();
  try {
    if (keys.length) await c.query("delete from core.bill_events where event_id = any($1::bigint[])", [keys]);
    await c.query("delete from ingest.runs where adapter = 'k949-seen' and jurisdiction_id = $1", [core.jurisdictionId]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

async function waitPast(at: string): Promise<void> {
  const target = new Date(at).getTime() + 80;
  const wait = target - Date.now();
  if (wait > 0) await new Promise((r) => setTimeout(r, wait));
}

describe("the pick-up cards read seen marks", () => {
  it("shows new actions before any mark, and Mark all as seen clears them", async () => {
    const before = await inWorkspace(owner.id, slug, (tx) => recentBills(tx, 3));
    expect(before.map((r) => r.newSince).sort()).toEqual([1, 1]);
    const news = await inWorkspace(owner.id, slug, (tx) => billNews(tx));
    expect(news.get(core.bills[0]!.id)!.newCount).toBe(1);

    // Marking the workspace's list seen is what "Mark all as seen" writes for a list, and its
    // event time is after the event. Wait until now is past the event's timestamp.
    const at = new Date(Date.now() + 300).toISOString();
    await waitPast(at);
    await inWorkspace(owner.id, slug, (tx) => markSeen(tx, "list", listId));
    const after = await inWorkspace(owner.id, slug, (tx) => recentBills(tx, 3));
    expect(after.map((r) => r.newSince)).toEqual([0, 0]);
    // A bill's own view floor still reads the seen mark as well.
    const history = await inWorkspace(owner.id, slug, (tx) =>
      viewHistory(tx, { scope: "mine", filter: "all", q: "", member: null, before: null, limit: 10 }),
    );
    expect(history.every((r) => r.newSince === 0)).toBe(true);
    const stats = await inWorkspace(owner.id, slug, (tx) => historyStats(tx, { scope: "mine", member: null }));
    expect(stats.changed).toBe(0);
    expect(stats.bills).toBe(2);
  });

  it("clears the mark on All tracked bills for every bill there", async () => {
    // Add a fresh event after the list mark; both bills are new again.
    const at = new Date(Date.now() + 400).toISOString();
    await event(core.bills[0]!.id, `k949-${t}-c`, at);
    await event(core.bills[1]!.id, `k949-${t}-d`, at);
    const again = await inWorkspace(owner.id, slug, (tx) => recentBills(tx, 3));
    expect(again.map((r) => r.newSince).sort()).toEqual([1, 1]);
    await waitPast(at);
    await inWorkspace(owner.id, slug, (tx) => markSeen(tx, "workspace", wsId));
    const cleared = await inWorkspace(owner.id, slug, (tx) => recentBills(tx, 3));
    expect(cleared.map((r) => r.newSince)).toEqual([0, 0]);
  });

  it("does not treat an older seen mark as clearing a newer event", async () => {
    const at = new Date(Date.now() + 500).toISOString();
    await event(core.bills[0]!.id, `k949-${t}-e`, at);
    // The mark stays at now, before the event, so the event is still new.
    await inWorkspace(owner.id, slug, (tx) => markSeen(tx, "workspace", wsId));
    const rows = await inWorkspace(owner.id, slug, (tx) => recentBills(tx, 3));
    expect(rows.find((r) => r.billId === core.bills[0]!.id)!.newSince).toBeGreaterThan(0);
    await waitPast(at);
    await inWorkspace(owner.id, slug, (tx) => markSeen(tx, "workspace", wsId));
    expect((await inWorkspace(owner.id, slug, (tx) => recentBills(tx, 3))).every((r) => r.newSince === 0)).toBe(true);
  });
});
