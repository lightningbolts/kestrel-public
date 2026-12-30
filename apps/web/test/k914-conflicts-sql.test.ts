import { randomUUID } from "node:crypto";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { acknowledgeConflict, conflicts, conflictsPage } from "@/lib/data/conflicts";
import { addClient } from "@/lib/data/members";
import { addMember, admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag } from "./fixtures";

const t = tag();
const slug = `conflicts-${t}`;
const [no, yes, other, ten, againstTen] = Array.from({ length: 5 }, () => randomUUID()).sort();
const same = `${no}:oppose|${yes}:support_if_amended`;
const linked = `${yes}:support_if_amended|${other}:strong_oppose`;
const close = `${other}:strong_oppose|${ten}:support`;
const last = `${ten}:support|${againstTen}:oppose`;
let owner: string;
let editor: string;
let guest: string;
let bills: string[];

beforeAll(async () => {
  const core = await makeCore(t);
  bills = core.bills.map((b) => b.id);
  owner = (await makeUser(t, "Owner")).id;
  editor = (await makeUser(t, "Editor")).id;
  guest = (await makeUser(t, "Guest")).id;
  const ws = await makeWorkspace(owner, slug, "Conflict paging");
  const [a, b] = await inWorkspace(owner, slug, async (tx) => {
    expect(await conflictsPage(tx, 1, 100)).toEqual({ rows: [], total: 0, waiting: 0 });
    return [await addClient(tx, "Alpha"), await addClient(tx, "Beta")] as const;
  });
  await addMember(editor, ws, "editor");
  await addMember(guest, ws, "guest", a);
  const c = await admin();
  try {
    await c.query("update core.bills set identifier = 'HB 10' where id = $1", [bills[0]]);
    await c.query(
      `insert into core.bill_relations (bill_id, related_bill_id, kind, source) values
       ($1,$2,'similar','source'), ($2,$1,'companion','source'), ($1,$2,'companion','source'),
       ($2,$3,'similar','source'), ($1,$1,'companion','source')`,
      [bills[1], bills[2], bills[0]],
    );
    await c.query(
      `insert into app.positions (workspace_id, set_by, id, bill_id, client_id, grade, tags) values
       ($1,$2,$3,$8,$12,'oppose','{}'), ($1,$2,$4,$8,$11,'support_if_amended','{}'),
       ($1,$2,$5,$9,$11,'strong_oppose','{}'), ($1,$2,$6,$10,$11,'support','{}'),
       ($1,$2,$7,$10,$12,'oppose','{}')`,
      [ws, owner, no, yes, other, ten, againstTen, bills[1], bills[2], bills[0], a, b],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.bill_relations where bill_id = any($1::uuid[])", [bills]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

it("returns one support-first row per key, in numeric bill and client order", async () => {
  await inWorkspace(editor, slug, async (tx) => {
    const all = await conflicts(tx);
    expect(all.map((f) => [f.key, f.kind])).toEqual([
      [linked, "companion"], [same, "same_bill"], [close, "close_match"], [last, "same_bill"],
    ]);
    expect(all[1]!.a.positionId).toBe(yes);
    expect(await conflictsPage(tx, 0, 2)).toEqual({ rows: all.slice(0, 2), total: 4, waiting: 4 });
    expect(await conflictsPage(tx, 2, 2)).toEqual({ rows: all.slice(2), total: 4, waiting: 4 });
    expect(await conflictsPage(tx, 999, 3)).toEqual({ rows: all.slice(3), total: 4, waiting: 4 });
  });
});

it("breaks ties by key when another link gives both clients the same display names", async () => {
  const c = await admin();
  try {
    await c.query(
      "insert into core.bill_relations (bill_id, related_bill_id, kind, source) values ($1,$2,'similar','source')",
      [bills[0], bills[1]],
    );
    await inWorkspace(editor, slug, async (tx) => {
      // HB 2 support against Beta on HB 2 and HB 10. Only the keys differ in the sort.
      const first = await conflictsPage(tx, 2, 1);
      const second = await conflictsPage(tx, 3, 1);
      expect(first.total).toBe(6);
      expect(first.rows.map((f) => f.key)).toEqual([same]);
      expect(second.rows.map((f) => f.key)).toEqual([`${yes}:support_if_amended|${againstTen}:oppose`]);
    });
  } finally {
    await c.query("delete from core.bill_relations where bill_id = $1 and related_bill_id = $2", [bills[0], bills[1]]);
    await c.end();
  }
});

it("checks just the named positions, rejects stale keys and counts across page boundaries", async () => {
  await inWorkspace(owner, slug, async (tx) => {
    const query = vi.spyOn(tx.client, "query");
    try {
      expect(await acknowledgeConflict(tx, linked.replace("strong_oppose", "oppose"))).toBe("gone");
      // The lock that makes a second admin wait (K-932), then the one read.
      expect(query).toHaveBeenCalledTimes(2);
      expect(query.mock.calls[0]![0]).toContain("pg_advisory_xact_lock");
      expect(query.mock.calls[1]![0]).toMatch(/p\.id = any\(/i);
      expect(query.mock.calls[1]![1]).toContainEqual([yes, other]);
    } finally {
      query.mockRestore();
    }
    expect(await acknowledgeConflict(tx, linked)).toBe("acknowledged");
    expect(await acknowledgeConflict(tx, linked)).toBe("already");
    const first = await conflictsPage(tx, 1, 1);
    expect(first).toMatchObject({ total: 4, waiting: 3, rows: [{ key: same }] });
    const end = await conflictsPage(tx, 4, 1);
    expect(end).toMatchObject({ total: 4, waiting: 3, rows: [{ key: linked, acknowledged: { byName: `Owner ${t}` } }] });
  });
  await inWorkspace(editor, slug, async (tx) => {
    expect(await conflictsPage(tx, 1, 1)).toMatchObject({ total: 4, waiting: 4, rows: [{ key: linked, acknowledged: null }] });
    expect(await acknowledgeConflict(tx, same)).toBe("not_admin");
  });
});

it("hides even the counts from a guest with conflicting positions", async () => {
  expect(await inWorkspace(guest, slug, (tx) => conflictsPage(tx, 1, 100))).toEqual({ rows: [], total: 0, waiting: 0 });
});

it("clamps offset to zero for empty results even with pageSize 1", async () => {
  const empty = `k914-empty-${t}`;
  const c = await admin();
  try {
    await c.query("insert into app.workspaces (slug, name, plan, created_by) values ($1, $2, 'firm', $3)", [empty, `Empty ${t}`, owner]);
    await c.query(
      "insert into app.memberships (workspace_id, user_id, role) select id, $2, 'owner' from app.workspaces where slug = $1",
      [empty, owner],
    );
    expect(await inWorkspace(owner, empty, (tx) => conflictsPage(tx, 1, 1))).toEqual({ rows: [], total: 0, waiting: 0 });
    expect(await inWorkspace(owner, empty, (tx) => conflictsPage(tx, 5, 1))).toEqual({ rows: [], total: 0, waiting: 0 });
  } finally {
    await c.query("delete from app.memberships where workspace_id in (select id from app.workspaces where slug = $1)", [empty]);
    await c.query("delete from app.workspaces where slug = $1", [empty]);
    await c.end();
  }
});
