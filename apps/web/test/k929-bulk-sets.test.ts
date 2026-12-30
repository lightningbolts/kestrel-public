// K-929 (decision 0829), part A: the bulk edits of the list table run a fixed number of statements
// whatever the selection size, and keep what they did before.
// - Statement counts: assign, set position, add to list, remove, and mark seen run the same number
//   of statements for 2 bills as for 50 (each count is also small).
// - Behavior: one audit row per changed item in the same shape, the return counts, the refusals,
//   the confirm count of a removal that deletes positions, kept position fields, the Free plan's
//   lock on Add to list, and workspace isolation of every write.
// No trigger on an app table reads a row at a time (checked against packages/schema/schema.sql).
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import {
  assignItems,
  BulkRefused,
  copyItems,
  listItemsFor,
  markItemsSeen,
  removeBulk,
  setBulkPosition,
  type BulkItem,
} from "@/lib/data/bills";
import { addBills, createList, removeItem, removeItems } from "@/lib/data/lists";
import { setPosition, type PositionFields } from "@/lib/data/positions";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k929a-${t}`;
const freeSlug = `k929b-${t}`;
const otherSlug = `k929c-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let outsider: { id: string };
let wsId: string;
let otherWsId: string;

const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);
const SUPPORT: PositionFields = { grade: "support", reason: "Good for members", condition: null, draftId: null, tags: ["priority"], notes: "Call the sponsor" };

/** Runs `fn` and returns how many statements it sent on the transaction's connection. */
async function counted<T>(tx: WorkspaceTx, fn: () => Promise<T>): Promise<{ result: T; statements: number }> {
  const client = tx.client as unknown as { query: (...args: unknown[]) => unknown };
  const original = client.query.bind(client);
  let statements = 0;
  client.query = (...args: unknown[]) => {
    statements += 1;
    return original(...args);
  };
  try {
    return { result: await fn(), statements };
  } finally {
    client.query = original;
  }
}

/** Bills no earlier list in this file tracks, so a position on them goes when their list does. */
let nextFresh = 161;
const fresh = (n: number): number => {
  const from = nextFresh;
  nextFresh += n;
  return from;
};

const numbers = (from: number, n: number) => Array.from({ length: n }, (_, i) => `HB ${from + i}`).join(", ");

/** A list of the n bills HB 101, HB 102, and so on, made in the workspace `as` names. */
async function listOf(n: number, as: <T>(fn: (tx: WorkspaceTx) => Promise<T>) => Promise<T> = asOwner, from = 101): Promise<string> {
  return as(async (tx) => {
    const id = await createList(tx, `List of ${n} ${Math.random().toString(36).slice(2, 7)}`, null);
    await addBills(tx, id, core.jurisdictionId, numbers(from, n));
    return id;
  });
}

async function selection(tx: WorkspaceTx, listId: string): Promise<BulkItem[]> {
  const { rows } = await tx.client.query<{ id: string }>("select id from app.watchlist_items where workspace_id = $1 and watchlist_id = $2", [tx.ws.id, listId]);
  return listItemsFor(tx, listId, rows.map((r) => r.id));
}

async function auditRows(action: string, since: number): Promise<{ target_id: string; before: unknown; after: unknown; actor_id: string }[]> {
  const c = await admin();
  try {
    return (
      await c.query("select target_id, before, after, actor_id from app.audit_log where workspace_id = $1 and action = $2 and id > $3 order by id", [wsId, action, since])
    ).rows;
  } finally {
    await c.end();
  }
}

async function auditMark(): Promise<number> {
  const c = await admin();
  try {
    return Number((await c.query("select coalesce(max(id), 0) as m from app.audit_log")).rows[0].m);
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  const a = await admin();
  try {
    const session = await a.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId]);
    for (let n = 101; n <= 600; n++) {
      await a.query(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', $4, $5, $6, 'introduced', '2027-01-12', '2027-01-12', '\\x00', now())`,
        [core.jurisdictionId, session.rows[0]!.id, core.lower, n, `HB ${n}`, `Concerning item ${n}`],
      );
    }
  } finally {
    await a.end();
  }
  owner = await makeUser(t, "Owen");
  editor = await makeUser(t, "Pat");
  outsider = await makeUser(t, "Olga");
  wsId = await makeWorkspace(owner.id, slug, "K-929 sets");
  await makeWorkspace(owner.id, freeSlug, "K-929 free");
  otherWsId = await makeWorkspace(outsider.id, otherSlug, "K-929 other");
  await addMember(editor.id, wsId, "editor");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = any($1)", [[wsId, otherWsId]]);
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

describe("statement counts do not grow with the selection", () => {
  it("assignItems", async () => {
    const counts: number[] = [];
    for (const n of [2, 50]) {
      const list = await listOf(n);
      counts.push(
        await asOwner(async (tx) => {
          const items = await selection(tx, list);
          return (await counted(tx, () => assignItems(tx, items, editor.id))).statements;
        }),
      );
    }
    expect(counts[1]).toBe(counts[0]);
    expect(counts[0]).toBeLessThanOrEqual(4);
  });

  it("setBulkPosition", async () => {
    const counts: number[] = [];
    for (const n of [2, 50]) {
      const list = await listOf(n);
      counts.push(
        await asOwner(async (tx) => {
          const items = await selection(tx, list);
          return (await counted(tx, () => setBulkPosition(tx, items, null, "oppose"))).statements;
        }),
      );
    }
    expect(counts[1]).toBe(counts[0]);
    expect(counts[0]).toBeLessThanOrEqual(5);
  });

  it("copyItems", async () => {
    const counts: number[] = [];
    for (const n of [2, 50]) {
      const list = await listOf(n);
      const dest = await asOwner((tx) => createList(tx, `Dest ${n} ${Math.random().toString(36).slice(2, 7)}`, null));
      counts.push(
        await asOwner(async (tx) => {
          const items = await selection(tx, list);
          return (await counted(tx, () => copyItems(tx, items, dest))).statements;
        }),
      );
    }
    expect(counts[1]).toBe(counts[0]);
    expect(counts[0]).toBeLessThanOrEqual(5);
  });

  it("removeBulk, with and without positions to delete", async () => {
    const counts: number[] = [];
    for (const n of [2, 50]) {
      const list = await listOf(n);
      counts.push(
        await asOwner(async (tx) => {
          const items = await selection(tx, list);
          return (await counted(tx, () => removeBulk(tx, items, ""))).statements;
        }),
      );
    }
    expect(counts[1]).toBe(counts[0]);
    const withPositions: number[] = [];
    for (const n of [2, 50]) {
      const list = await listOf(n, asOwner, fresh(n));
      withPositions.push(
        await asOwner(async (tx) => {
          const items = await selection(tx, list);
          for (const i of items) expect(await setPosition(tx, i.billId, null, SUPPORT)).toBe("saved");
          return (await counted(tx, () => removeBulk(tx, items, String(n)))).statements;
        }),
      );
    }
    expect(withPositions[1]).toBe(withPositions[0]);
    expect(withPositions[0]).toBeLessThanOrEqual(8);
  });

  it("markItemsSeen", async () => {
    const counts: number[] = [];
    for (const n of [2, 50]) {
      const list = await listOf(n);
      counts.push(
        await asOwner(async (tx) => {
          const items = await selection(tx, list);
          return (await counted(tx, () => markItemsSeen(tx, items))).statements;
        }),
      );
    }
    expect(counts[1]).toBe(counts[0]);
    expect(counts[0]).toBeLessThanOrEqual(2);
  });
});

describe("assignItems", () => {
  it("changes only items that differ, audits each, and refuses a viewer-like or foreign owner", async () => {
    const list = await listOf(3);
    const mark = await auditMark();
    const { items, first } = await asOwner(async (tx) => {
      const items = await selection(tx, list);
      const first = await assignItems(tx, items, editor.id);
      return { items, first };
    });
    expect(first).toBe(3);
    // The same owner again changes nothing and audits nothing more.
    expect(await asOwner(async (tx) => assignItems(tx, items, editor.id))).toBe(0);
    const rows = await auditRows("item.assigned", mark);
    expect(rows).toHaveLength(3);
    expect(rows.map((r) => r.target_id).sort()).toEqual(items.map((i) => i.itemId).sort());
    for (const r of rows) {
      expect(r.before).toEqual({ assigneeId: null });
      expect(r.after).toEqual({ assigneeId: editor.id });
      expect(r.actor_id).toBe(owner.id);
    }
    // Clearing the owner records the old one.
    expect(await asOwner(async (tx) => assignItems(tx, items, null))).toBe(3);
    const cleared = (await auditRows("item.assigned", mark)).slice(3);
    expect(cleared.map((r) => r.before)).toEqual([{ assigneeId: editor.id }, { assigneeId: editor.id }, { assigneeId: editor.id }]);
    expect(cleared.map((r) => r.after)).toEqual([{ assigneeId: null }, { assigneeId: null }, { assigneeId: null }]);
    await expect(asOwner((tx) => assignItems(tx, items, outsider.id))).rejects.toThrow("Choose a member of this workspace who can edit bills.");
    await expect(asOwner((tx) => assignItems(tx, items, "nope"))).rejects.toThrow("Choose a member of this workspace.");
  });
});

describe("setBulkPosition", () => {
  it("keeps reason, tags and notes, saves new grades, counts unchanged ones, and audits each change", async () => {
    const list = await listOf(3, asOwner, fresh(3));
    const mark = await auditMark();
    const items = await asOwner((tx) => selection(tx, list));
    // The first bill already holds a position; the others hold none.
    await asOwner((tx) => setPosition(tx, items[0]!.billId, null, SUPPORT));
    const first = await asOwner((tx) => setBulkPosition(tx, items, null, "oppose"));
    expect(first).toEqual({ saved: 3, unchanged: 0 });
    const again = await asOwner((tx) => setBulkPosition(tx, items, null, "oppose"));
    expect(again).toEqual({ saved: 0, unchanged: 3 });
    const c = await admin();
    try {
      const { rows } = await c.query("select bill_id, grade, reason, tags, notes, set_by, bill_version_id from app.positions where workspace_id = $1 and bill_id = any($2) order by bill_id", [
        wsId,
        items.map((i) => i.billId),
      ]);
      expect(rows).toHaveLength(3);
      const kept = rows.find((r) => r.bill_id === items[0]!.billId)!;
      expect(kept).toMatchObject({ grade: "oppose", reason: "Good for members", tags: ["priority"], notes: "Call the sponsor", set_by: owner.id });
      expect(rows.filter((r) => r.reason === null)).toHaveLength(2);
    } finally {
      await c.end();
    }
    const audit = await auditRows("position.changed", mark);
    // One for the seeded position, then one per bill of the bulk change.
    expect(audit).toHaveLength(4);
    const bulk = audit.slice(1);
    const byTarget = new Map(bulk.map((r) => [(r.after as { billId: string }).billId, r]));
    expect(byTarget.get(items[0]!.billId)!.before).toEqual({ grade: "support", reason: "Good for members", condition: null, draftId: null, tags: ["priority"], notes: "Call the sponsor" });
    expect(byTarget.get(items[1]!.billId)!.before).toEqual({ grade: "monitor" });
    for (const i of items) {
      expect(byTarget.get(i.billId)!.after).toMatchObject({ grade: "oppose", billId: i.billId, clientId: null });
      expect(byTarget.get(i.billId)!.after).toHaveProperty("billVersionId");
    }
  });

  it("saves the default grade 'monitor' on a bill with no position exactly as setPosition does", async () => {
    const list = await listOf(2, asOwner, fresh(2));
    const mark = await auditMark();
    const [single, bulk] = await asOwner((tx) => selection(tx, list));
    const monitor: PositionFields = { grade: "monitor", reason: null, condition: null, draftId: null, tags: [], notes: null };
    // As on origin/main: no row yet, so the first save writes one (and an audit row), the second is unchanged.
    expect(await asOwner((tx) => setPosition(tx, single!.billId, null, monitor))).toBe("saved");
    expect(await asOwner((tx) => setBulkPosition(tx, [bulk!], null, "monitor"))).toEqual({ saved: 1, unchanged: 0 });
    expect(await asOwner((tx) => setPosition(tx, single!.billId, null, monitor))).toBe("unchanged");
    expect(await asOwner((tx) => setBulkPosition(tx, [bulk!], null, "monitor"))).toEqual({ saved: 0, unchanged: 1 });
    const c = await admin();
    try {
      const { rows } = await c.query(
        "select bill_id, grade, reason, condition, draft_id, tags, notes from app.positions where workspace_id = $1 and bill_id = any($2) order by bill_id",
        [wsId, [single!.billId, bulk!.billId]],
      );
      expect(rows).toHaveLength(2);
      const shape = (r: Record<string, unknown>) => Object.fromEntries(Object.entries(r).filter(([k]) => k !== "bill_id"));
      expect(shape(rows[0])).toEqual(shape(rows[1]));
      expect(shape(rows[0])).toEqual({ grade: "monitor", reason: null, condition: null, draft_id: null, tags: [], notes: null });
    } finally {
      await c.end();
    }
    const audit = (await auditRows("position.changed", mark)).filter((r) => [single!.billId, bulk!.billId].includes((r.after as { billId: string }).billId));
    expect(audit).toHaveLength(2);
    for (const r of audit) {
      expect(r.before).toEqual({ grade: "monitor" });
      expect(r.after).toMatchObject({ grade: "monitor", clientId: null });
    }
  });

  it("refuses a holder that is not a current client of this workspace", async () => {
    const list = await listOf(2);
    const items = await asOwner((tx) => selection(tx, list));
    for (const holder of ["not-an-id", "0190a4b2-0000-7000-8000-000000000009"]) {
      await expect(asOwner((tx) => setBulkPosition(tx, items, holder, "support"))).rejects.toThrow("Choose the workspace or one of its current clients.");
    }
  });

  it("keeps a condition while the grade stays conditional and clears it otherwise", async () => {
    const list = await listOf(2);
    const items = await asOwner((tx) => selection(tx, list));
    const conditional: PositionFields = { ...SUPPORT, grade: "support_if_amended", condition: "If the fiscal note is fixed" };
    await asOwner((tx) => setPosition(tx, items[0]!.billId, null, conditional));
    const condition = async () => {
      const c = await admin();
      try {
        return (await c.query("select grade, condition from app.positions where workspace_id = $1 and bill_id = $2 and client_id is null", [wsId, items[0]!.billId])).rows[0];
      } finally {
        await c.end();
      }
    };
    expect(await asOwner((tx) => setBulkPosition(tx, items, null, "support_if_amended"))).toEqual({ saved: 1, unchanged: 1 });
    expect(await condition()).toEqual({ grade: "support_if_amended", condition: "If the fiscal note is fixed" });
    await asOwner((tx) => setBulkPosition(tx, items, null, "neutral"));
    expect(await condition()).toEqual({ grade: "neutral", condition: null });
  });
});

describe("copyItems", () => {
  it("adds the bills the list lacks, in bill order, one audit row each, and counts those already there", async () => {
    const list = await listOf(4, asOwner, 121);
    const dest = await asOwner((tx) => createList(tx, `Dest ${t} a`, null));
    await asOwner((tx) => addBills(tx, dest, core.jurisdictionId, "HB 122"));
    const mark = await auditMark();
    const items = await asOwner((tx) => selection(tx, list));
    const r = await asOwner((tx) => copyItems(tx, items, dest));
    expect(r.added).toHaveLength(3);
    expect(r.already).toBe(1);
    expect(r.clientId).toBeNull();
    const rows = await auditRows("item.added", mark);
    expect(rows.map((x) => x.target_id)).toEqual(r.added);
    for (const x of rows) expect(x.after).toMatchObject({ watchlistId: dest });
    expect(rows.map((x) => (x.after as { billId: string }).billId)).toEqual(
      [...rows.map((x) => (x.after as { billId: string }).billId)].sort(),
    );
    expect((await asOwner((tx) => copyItems(tx, items, dest))).added).toEqual([]);
  });

  it("refuses a destination that is another workspace's", async () => {
    const list = await listOf(2);
    const foreign = await inWorkspace(outsider.id, otherSlug, (tx) => createList(tx, "Theirs", null));
    const items = await asOwner((tx) => selection(tx, list));
    await expect(asOwner((tx) => copyItems(tx, items, foreign))).rejects.toThrow("Choose one of this workspace's lists.");
  });

  it("takes the Free plan's bill limit lock, and a firm workspace does not", async () => {
    const locks = async (tx: WorkspaceTx) =>
      Number((await tx.client.query("select count(*)::int as n from pg_locks where locktype = 'advisory' and pid = pg_backend_pid()")).rows[0].n);
    const free = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, freeSlug, fn);
    const list = await listOf(2, free);
    // createList itself is not checked against the Free plan's list limit (decision 0040).
    const dest = await free((tx) => createList(tx, "Second", null));
    const held = await free(async (tx) => {
      const items = await selection(tx, list);
      await copyItems(tx, items, dest);
      return locks(tx);
    });
    expect(held).toBeGreaterThan(0);
    const dest2 = await asOwner((tx) => createList(tx, `Dest ${t} b`, null));
    const list2 = await listOf(2);
    const none = await asOwner(async (tx) => {
      const items = await selection(tx, list2);
      await copyItems(tx, items, dest2);
      return locks(tx);
    });
    expect(none).toBe(0);
  });
});

describe("removeBulk", () => {
  it("holds a removal that would delete positions until the exact count is confirmed", async () => {
    const list = await listOf(3, asOwner, fresh(3));
    const items = await asOwner((tx) => selection(tx, list));
    for (const i of items) expect(await asOwner((tx) => setPosition(tx, i.billId, null, SUPPORT))).toBe("saved");
    for (const wrong of ["", "2", "4", "three"]) {
      await expect(asOwner((tx) => removeBulk(tx, items, wrong))).rejects.toThrow(/^Nothing was removed\. 3 selected bills are on their last list, so removing them deletes 3 positions\. Remove them again and confirm 3 to delete them\.$/);
    }
    expect((await asOwner((tx) => selection(tx, list))).length).toBe(3);
    const mark = await auditMark();
    expect(await asOwner((tx) => removeBulk(tx, items, "3"))).toBe(3);
    const removed = await auditRows("item.removed", mark);
    expect(removed).toHaveLength(3);
    expect(removed.map((r) => r.target_id)).toEqual(items.map((i) => i.itemId));
    for (const r of removed) expect(r.before).toMatchObject({ watchlistId: list, position: "support" });
    const dropped = await auditRows("position.removed", mark);
    expect(dropped).toHaveLength(3);
    for (const r of dropped) expect(r.before).toMatchObject({ clientId: null, grade: "support" });
    const c = await admin();
    try {
      const left = await c.query("select count(*)::int as n from app.positions where workspace_id = $1 and bill_id = any($2)", [wsId, items.map((i) => i.billId)]);
      expect(left.rows[0].n).toBe(0);
    } finally {
      await c.end();
    }
  });

  it("deletes no position when one is added between the count and the delete", async () => {
    const list = await listOf(3, asOwner, fresh(3));
    const items = await asOwner((tx) => selection(tx, list));
    for (const i of items.slice(0, 2)) await asOwner((tx) => setPosition(tx, i.billId, null, SUPPORT));
    const c = await admin();
    const positions = async () =>
      Number((await c.query("select count(*)::int as n from app.positions where workspace_id = $1 and bill_id = any($2)", [wsId, items.map((i) => i.billId)])).rows[0].n);
    try {
      expect(await positions()).toBe(2);
      const clientId = (await c.query("insert into app.clients (workspace_id, name) values ($1, $2) returning id", [wsId, `Race ${t}`])).rows[0].id as string;
      // The reader confirmed 2. A client's position appears on the third bill right after the count.
      await expect(
        asOwner(async (tx) => {
          const client = tx.client as unknown as { query: (...a: unknown[]) => Promise<unknown> };
          const original = client.query.bind(client);
          let armed = true;
          client.query = async (...args: unknown[]) => {
            const out = await original(...args);
            if (armed && String(args[0]).includes('"lastList"')) {
              armed = false;
              await original(
                `insert into app.positions (workspace_id, bill_id, client_id, grade, tags, set_by, set_at)
                 values ($1, $2, $3, 'support', '{}', $4, now())`,
                [tx.ws.id, items[2]!.billId, clientId, tx.ws.userId],
              );
            }
            return out;
          };
          return removeBulk(tx, items, "2");
        }),
      ).rejects.toThrow(/^Nothing was removed\. /);
      expect(await positions()).toBe(2);
      expect((await asOwner((tx) => selection(tx, list))).length).toBe(3);
    } finally {
      await c.end();
    }
  });

  it("keeps a bill's positions while another list still tracks it, and needs no confirm then", async () => {
    const list = await listOf(2, asOwner, 141);
    const other = await listOf(2, asOwner, 141);
    const items = await asOwner((tx) => selection(tx, list));
    for (const i of items) await asOwner((tx) => setPosition(tx, i.billId, null, SUPPORT));
    expect(await asOwner((tx) => removeBulk(tx, items, ""))).toBe(2);
    const c = await admin();
    try {
      const left = await c.query("select count(*)::int as n from app.positions where workspace_id = $1 and bill_id = any($2)", [wsId, items.map((i) => i.billId)]);
      expect(left.rows[0].n).toBe(2);
    } finally {
      await c.end();
    }
    expect((await asOwner((tx) => selection(tx, other))).length).toBe(2);
  });

  it("returns 0 for an item someone else already removed, even with a count to confirm", async () => {
    const list = await listOf(1, asOwner, 149);
    const items = await asOwner((tx) => selection(tx, list));
    await asOwner((tx) => setPosition(tx, items[0]!.billId, null, SUPPORT));
    expect(await asOwner((tx) => removeBulk(tx, items, "1"))).toBe(1);
    // The same removal again: nothing is deleted, so there is no count to compare. It is not an error.
    expect(await asOwner((tx) => removeItems(tx, [items[0]!.itemId], undefined, 1))).toBe(0);
    expect(await asOwner((tx) => removeItem(tx, items[0]!.itemId, { dropPositions: "1" }))).toBe(false);
  });

  it("removes nothing of another workspace's items", async () => {
    const theirs = await inWorkspace(outsider.id, otherSlug, async (tx) => {
      const id = await createList(tx, "Theirs two", null);
      await addBills(tx, id, core.jurisdictionId, "HB 150");
      return (await tx.client.query<{ id: string }>("select id from app.watchlist_items where watchlist_id = $1", [id])).rows[0]!.id;
    });
    const list = await listOf(1, asOwner, 150);
    await expect(asOwner((tx) => listItemsFor(tx, list, [theirs]))).rejects.toThrow(BulkRefused);
    const c = await admin();
    try {
      const n = await c.query("select count(*)::int as n from app.watchlist_items where id = $1", [theirs]);
      expect(n.rows[0].n).toBe(1);
    } finally {
      await c.end();
    }
  });
});

describe("markItemsSeen", () => {
  it("marks each bill seen for this user only, never moving a mark backward", async () => {
    const list = await listOf(3, asOwner, 151);
    const items = await asOwner((tx) => selection(tx, list));
    const billIds = await asOwner((tx) => markItemsSeen(tx, items));
    expect([...billIds].sort()).toEqual(items.map((i) => i.billId).sort());
    const c = await admin();
    try {
      const marks = await c.query("select user_id, kind, target_id, seen_at from app.seen_marks where workspace_id = $1 and target_id = any($2)", [wsId, billIds]);
      expect(marks.rows).toHaveLength(3);
      for (const m of marks.rows) expect(m).toMatchObject({ user_id: owner.id, kind: "bill" });
      // A mark in the future (set by RETURNING, so the test holds the exact value) must not move back.
      const future = (
        await c.query(
          "update app.seen_marks set seen_at = now() + interval '1 day' where workspace_id = $1 and target_id = $2 returning seen_at",
          [wsId, marks.rows[0].target_id],
        )
      ).rows[0].seen_at as Date;
      expect(future.getTime()).toBeGreaterThan(Date.now());
      await asOwner((tx) => markItemsSeen(tx, items));
      const after = await c.query("select seen_at from app.seen_marks where workspace_id = $1 and target_id = $2", [wsId, marks.rows[0].target_id]);
      expect((after.rows[0].seen_at as Date).getTime()).toBe(future.getTime());
    } finally {
      await c.end();
    }
  });
});
