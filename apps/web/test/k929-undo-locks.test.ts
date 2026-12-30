// K-929 fix round: Undo against a second real connection (decision 0829).
// - Archive race: another editor archiving the list after Undo checked it must wait for Undo's
//   transaction, so Undo never restores items onto a list that is archived by the time it commits.
// - Lock order: on the Free plan Undo takes the bill's item locks before the bill-limit lock, the
//   order bulk copy uses, so the two never deadlock.
// Waits are bounded polls of pg_stat_activity, never fixed sleeps.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import type { Client } from "pg";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { bulkRemovalImpact, copyItems, listItemsFor, removeBulk } from "@/lib/data/bills";
import { addBills, createList } from "@/lib/data/lists";
import { restoreRemoval } from "@/lib/data/undo";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

vi.mock("next/cache", () => ({ revalidatePath: () => undefined, revalidateTag: () => undefined }));

vi.setConfig({ testTimeout: 20_000 });

const t = tag();
const freeSlug = `k929l-${t}`;
let core: Core;
let owner: { id: string };
let next = 101;

const free = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, freeSlug, fn);
const numbers = (from: number, n: number) => Array.from({ length: n }, (_, i) => `HB ${from + i}`).join(", ");

async function listWith(n: number) {
  const from = next;
  next += n;
  return free(async (tx) => {
    const id = await createList(tx, `Locks ${from}`, null);
    await addBills(tx, id, core.jurisdictionId, numbers(from, n));
    const { rows } = await tx.client.query<{ id: string }>("select id from app.watchlist_items where watchlist_id = $1 order by id", [id]);
    return { id, items: rows.map((r) => r.id) };
  });
}

async function removeWithUndo(listId: string, itemIds: string[]): Promise<string> {
  const token = crypto.randomUUID();
  await free(async (tx) => {
    const items = await listItemsFor(tx, listId, itemIds);
    const impact = await bulkRemovalImpact(tx, items);
    await removeBulk(tx, items, String(impact.positions), token);
  });
  return token;
}

/** This connection's backend pid. */
async function pidOf(client: Pick<Client, "query">): Promise<number> {
  return Number((await client.query("select pg_backend_pid() as pid")).rows[0].pid);
}

/**
 * Polls until `waiter` is waiting on a lock that `blocker` holds (pg_blocking_pids), so a lock
 * wait from another test file in the same database can never satisfy it. Fails after `ms`.
 */
async function waitUntilBlocked(
  probe: Client,
  waiter: () => number | undefined,
  blocker: () => number | undefined,
  ms = 3000,
): Promise<void> {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    const w = waiter();
    const b = blocker();
    if (w !== undefined && b !== undefined) {
      const { rows } = await probe.query(
        "select 1 from pg_stat_activity where pid = $1 and wait_event_type = 'Lock' and $2 = any(pg_blocking_pids($1))",
        [w, b],
      );
      if (rows.length) return;
    }
    await new Promise((r) => setTimeout(r, 25));
  }
  throw new Error(`backend ${waiter()} was not blocked by backend ${blocker()} within ${ms} ms`);
}

/** Runs `after` once, right after the first statement on `tx` whose text includes `marker`. */
function afterStatement(tx: WorkspaceTx, marker: string, after: () => Promise<void>): void {
  const client = tx.client as unknown as { query: (...a: unknown[]) => Promise<unknown> };
  const original = client.query.bind(client);
  let armed = true;
  client.query = async (...args: unknown[]) => {
    const out = await original(...args);
    if (armed && String(args[0]).includes(marker)) {
      armed = false;
      await after();
    }
    return out;
  };
}

beforeAll(async () => {
  core = await makeCore(t);
  const a = await admin();
  try {
    const session = await a.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId]);
    for (let n = 101; n <= 200; n++) {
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
  await makeWorkspace(owner.id, freeSlug, "K-929 locks");
});

afterAll(async () => {
  await cleanup(t);
});

describe("Undo and another editor", () => {
  it("holds the list open until it commits: an archive waits, and no item lands on an archived list", async () => {
    const list = await listWith(2);
    const token = await removeWithUndo(list.id, list.items);
    const other = await admin();
    const probe = await admin();
    try {
      let archive: Promise<unknown> | undefined;
      const otherPid = await pidOf(other);
      let undoPid: number | undefined;
      const result = await free(async (tx) => {
        undoPid = await pidOf(tx.client);
        // Right after Undo has checked that the list is open, another editor archives it.
        afterStatement(tx, "archived_at is null", async () => {
          archive = other.query("update app.watchlists set archived_at = now() where id = $1", [list.id]);
          archive.catch(() => undefined);
          await waitUntilBlocked(probe, () => otherPid, () => undoPid);
        });
        return restoreRemoval(tx, token);
      });
      expect(result).toMatchObject({ ok: true });
      await archive;
      const left = await probe.query("select 1 from app.watchlist_items where id = any($1)", [list.items]);
      expect(left.rows.length).toBe(2);
      const archived = await probe.query("select archived_at from app.watchlists where id = $1", [list.id]);
      expect(archived.rows[0].archived_at).not.toBeNull();
    } finally {
      await other.end();
      await probe.end();
    }
  });
});

describe("Undo and a client being deleted", () => {
  it("keeps the client until it commits: a delete waits, and the item and position come back with it", async () => {
    const list = await listWith(1);
    const other = await admin();
    const probe = await admin();
    try {
      const { rows: ws } = await probe.query<{ id: string }>("select id from app.workspaces where slug = $1", [freeSlug]);
      const clientId = (
        await probe.query<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, $2) returning id", [ws[0]!.id, `Held ${t}`])
      ).rows[0]!.id;
      const { rows: item } = await probe.query<{ bill_id: string }>("select bill_id from app.watchlist_items where id = $1", [list.items[0]]);
      await probe.query("update app.watchlist_items set client_id = $1 where id = $2", [clientId, list.items[0]]);
      await probe.query(
        `insert into app.positions (workspace_id, bill_id, client_id, grade, tags, set_by, set_at)
         values ($1, $2, $3, 'support', '{}', $4, now())`,
        [ws[0]!.id, item[0]!.bill_id, clientId, owner.id],
      );
      const token = await removeWithUndo(list.id, list.items);
      let deleting: Promise<unknown> | undefined;
      const otherPid = await pidOf(other);
      let undoPid: number | undefined;
      const result = await free(async (tx) => {
        undoPid = await pidOf(tx.client);
        // Right after Undo has locked the bill's items, another editor deletes the client.
        let hooked = false;
        afterStatement(tx, "order by id for update", async () => {
          hooked = true;
          deleting = other.query("delete from app.clients where id = $1", [clientId]);
          deleting.catch(() => undefined);
          await waitUntilBlocked(probe, () => otherPid, () => undoPid);
        });
        const out = await restoreRemoval(tx, token);
        expect(hooked).toBe(true);
        return out;
      });
      expect(result).toMatchObject({ ok: true, positions: 1, items: [{ id: list.items[0], clientId }] });
      // Undo's item now uses the client, so the waiting delete is refused rather than orphaning it.
      await expect(deleting).rejects.toThrow(/foreign key/);
      const back = await probe.query("select client_id from app.watchlist_items where id = $1", [list.items[0]]);
      expect(back.rows[0].client_id).toBe(clientId);
      const pos = await probe.query("select 1 from app.positions where client_id = $1", [clientId]);
      expect(pos.rows.length).toBe(1);
    } finally {
      await other.end();
      await probe.end();
    }
  });
});

describe("Undo and bulk copy on the Free plan", () => {
  it("take the bill's item locks before the limit lock, so they never deadlock", async () => {
    // Bill b sits on L1 (removed, to be undone) and on L2. A copies L2's item to L3; B undoes L1.
    const from = next;
    const l1 = await listWith(1);
    const l2 = await free(async (tx) => {
      const id = await createList(tx, `Locks other ${from}`, null);
      await addBills(tx, id, core.jurisdictionId, `HB ${from}`);
      return id;
    });
    const l3 = await free((tx) => createList(tx, `Locks dest ${from}`, null));
    const token = await removeWithUndo(l1.id, l1.items);
    const l2Items = (
      await free((tx) => tx.client.query<{ id: string }>("select id from app.watchlist_items where watchlist_id = $1", [l2]))
    ).rows.map((r) => r.id);
    const probe = await admin();
    try {
      let undoing: Promise<unknown> | undefined;
      let copyPid: number | undefined;
      let undoPid: number | undefined;
      const copy = free(async (tx) => {
        copyPid = await pidOf(tx.client);
        const items = await listItemsFor(tx, l2, l2Items);
        // A holds the item locks. B starts its Undo and is waiting on A before A goes on to the limit lock.
        undoing = free(async (tx2) => {
          undoPid = await pidOf(tx2.client);
          return restoreRemoval(tx2, token);
        });
        undoing.catch(() => undefined);
        await waitUntilBlocked(probe, () => undoPid, () => copyPid);
        return copyItems(tx, items, l3);
      });
      const copied = await copy;
      const undone = await undoing;
      expect(copied.added.length).toBe(1);
      expect(undone).toMatchObject({ ok: true });
    } finally {
      await probe.end();
    }
  });
});
