// K-929 (decision 0829), part B: Undo for list removals, against the database.
// Restores from the audit rows the removal wrote, never from values the browser sends:
// - what comes back: the same items (id, list, client, owner, priority, added date) and the
//   positions deleted with them, in full;
// - who and when: the same user, the same workspace, within 10 minutes, while they can edit;
// - once only: a replay (or two at once) changes nothing more;
// - what it never does: restore onto an archived list, pass the Free plan's limit, duplicate an
//   item added back since, or overwrite a position set since;
// - app.audit_log stays append-only: undo adds rows.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { bulkRemovalImpact, listItemsFor, removeBulk } from "@/lib/data/bills";
import { addBills, createList, removeItem } from "@/lib/data/lists";
import { setPosition, type PositionFields } from "@/lib/data/positions";
import { restoreRemoval, type Restored } from "@/lib/data/undo";
import { addClient } from "@/lib/data/members";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  requireUserId: async () => session.userId,
  currentUserId: async () => session.userId,
}));
vi.mock("next/cache", () => ({ revalidatePath: () => undefined, revalidateTag: () => undefined }));
vi.mock("next/navigation", () => ({
  redirect: (url: string) => {
    throw Object.assign(new Error("NEXT_REDIRECT"), { digest: `NEXT_REDIRECT;replace;${url};307;` });
  },
}));
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: "localhost:3000" }) }));

const { bulkListAction, undoRemovalAction } = await import("@/lib/actions/workspace");
const { IN_PLACE } = await import("@/lib/inPlace");

const t = tag();
const slug = `k929u-${t}`;
const freeSlug = `k929v-${t}`;
const otherSlug = `k929w-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let outsider: { id: string };
let wsId: string;
let acme: string;

const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);
const as = <T>(userId: string, workspace: string, fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(userId, workspace, fn);
const POSITION: PositionFields = { grade: "oppose_unless_amended", reason: "Costs counties", condition: "If the fee is capped", draftId: null, tags: ["priority", "fiscal"], notes: "Hearing Tuesday" };

const numbers = (from: number, n: number) => Array.from({ length: n }, (_, i) => `HB ${from + i}`).join(", ");
let next = 101;

/** A list of n fresh bills (a block of numbers no other test here uses), and its item ids in order. */
async function listWith(n: number, opts: { workspace?: string; user?: string; clientId?: string | null } = {}) {
  const from = next;
  next += n;
  const user = opts.user ?? owner.id;
  const workspace = opts.workspace ?? slug;
  return as(user, workspace, async (tx) => {
    const id = await createList(tx, `Undo ${from} ${Math.random().toString(36).slice(2, 6)}`, opts.clientId ?? null);
    await addBills(tx, id, core.jurisdictionId, numbers(from, n));
    const { rows } = await tx.client.query<{ id: string; billId: string }>(
      "select wi.id, wi.bill_id as \"billId\" from app.watchlist_items wi join core.bills b on b.id = wi.bill_id where wi.watchlist_id = $1 order by b.base_number",
      [id],
    );
    return { id, items: rows.map((r) => r.id), bills: rows.map((r) => r.billId) };
  });
}

/** Removes `itemIds` the way the bulk bar does, returning the token the toast's Undo would send. */
async function removeWithUndo(listId: string, itemIds: string[], user = owner.id, workspace = slug): Promise<string> {
  const token = crypto.randomUUID();
  await as(user, workspace, async (tx) => {
    const items = await listItemsFor(tx, listId, itemIds);
    const impact = await bulkRemovalImpact(tx, items);
    await removeBulk(tx, items, String(impact.positions), token);
  });
  return token;
}

const undo = (token: string, user = owner.id, workspace = slug): Promise<Restored> => as(user, workspace, (tx) => restoreRemoval(tx, token));

async function rows<T = Record<string, unknown>>(sql: string, params: unknown[] = []): Promise<T[]> {
  const c = await admin();
  try {
    return (await c.query(sql, params)).rows as T[];
  } finally {
    await c.end();
  }
}

const itemsOf = (ids: string[]) => rows<{ id: string; watchlist_id: string; client_id: string | null; assignee_id: string | null; priority: number; added_at: Date; added_by: string }>(
  "select id, watchlist_id, client_id, assignee_id, priority, added_at, added_by from app.watchlist_items where id = any($1) order by id",
  [ids],
);
const auditCount = async (action: string, target?: string) =>
  Number((await rows<{ n: number }>("select count(*)::int as n from app.audit_log where workspace_id = $1 and action = $2 and ($3::text is null or target_id = $3)", [wsId, action, target ?? null]))[0]!.n);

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
  editor = await makeUser(t, "Pat");
  viewer = await makeUser(t, "Vic");
  outsider = await makeUser(t, "Olga");
  wsId = await makeWorkspace(owner.id, slug, "K-929 undo");
  await makeWorkspace(owner.id, freeSlug, "K-929 free");
  const otherId = await makeWorkspace(outsider.id, otherSlug, "K-929 other");
  await addMember(editor.id, wsId, "editor");
  await addMember(viewer.id, wsId, "viewer");
  // The owner is also an editor of the other workspace, so a token can be tried across two workspaces.
  await addMember(owner.id, otherId, "editor");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = any($1)", [[wsId, otherId]]);
  } finally {
    await c.end();
  }
  await asOwner(async (tx) => {
    acme = await addClient(tx, "Acme Health");
  });
});

afterAll(async () => {
  await cleanup(t);
});

describe("what comes back", () => {
  it("restores the same items with their list, client, owner, priority, and added date", async () => {
    const list = await listWith(3, { clientId: acme });
    await rows("update app.watchlist_items set assignee_id = $2, priority = 1 where id = $1", [list.items[0], editor.id]);
    await rows("update app.watchlist_items set priority = 3, added_at = '2026-11-02 09:30:15.123456+00' where id = $1", [list.items[1]]);
    const before = await itemsOf(list.items);
    const token = await removeWithUndo(list.id, list.items);
    expect(await itemsOf(list.items)).toEqual([]);
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, again: false, skipped: 0, positions: 0, listId: list.id });
    const after = await itemsOf(list.items);
    expect(after).toEqual(before);
    expect(after.find((i) => i.id === list.items[0])).toMatchObject({ assignee_id: editor.id, priority: 1, client_id: acme });
    expect(after.find((i) => i.id === list.items[1])!.added_at.toISOString()).toBe("2026-11-02T09:30:15.123Z");
  });

  it("restores a single removal made with removeItem", async () => {
    const list = await listWith(2);
    const token = crypto.randomUUID();
    expect(await asOwner((tx) => removeItem(tx, list.items[0]!, { undo: token }))).toBe(true);
    expect(await undo(token)).toMatchObject({ ok: true, items: [{ id: list.items[0] }] });
    expect((await itemsOf(list.items)).length).toBe(2);
  });

  it("restores the positions deleted with the last items, field for field", async () => {
    const list = await listWith(3, { clientId: acme });
    await asOwner(async (tx) => {
      await setPosition(tx, list.bills[0]!, acme, POSITION);
      await setPosition(tx, list.bills[0]!, null, { ...POSITION, grade: "support", condition: null, reason: "Workspace view" });
      await setPosition(tx, list.bills[1]!, acme, { ...POSITION, grade: "neutral", condition: null, tags: [], notes: null, reason: null });
    });
    const keys = "bill_id, client_id, grade, reason, condition, draft_id, tags, notes, bill_version_id, set_by, set_at";
    const heldBefore = await rows(`select id, ${keys} from app.positions where workspace_id = $1 and bill_id = any($2) order by id`, [wsId, list.bills]);
    expect(heldBefore).toHaveLength(3);
    const token = await removeWithUndo(list.id, list.items);
    expect(await rows("select 1 from app.positions where workspace_id = $1 and bill_id = any($2)", [wsId, list.bills])).toEqual([]);
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, positions: 3 });
    expect(await rows(`select id, ${keys} from app.positions where workspace_id = $1 and bill_id = any($2) order by id`, [wsId, list.bills])).toEqual(heldBefore);
  });

  it("keeps positions another list still protected, and puts back nothing extra", async () => {
    const list = await listWith(2);
    await asOwner(async (tx) => {
      const other = await createList(tx, `Keeper ${t}`, null);
      await addBills(tx, other, core.jurisdictionId, numbers(next - 2, 1));
      await setPosition(tx, list.bills[0]!, null, POSITION);
    });
    const token = await removeWithUndo(list.id, [list.items[0]!], owner.id);
    // The other list still tracks the first bill, so its position stayed and nothing is to restore.
    expect(await rows("select 1 from app.positions where workspace_id = $1 and bill_id = $2", [wsId, list.bills[0]])).toHaveLength(1);
    expect(await undo(token)).toMatchObject({ ok: true, positions: 0 });
  });

  it("adds audit rows for the undo and changes none that exist", async () => {
    const list = await listWith(2);
    await asOwner((tx) => setPosition(tx, list.bills[0]!, null, POSITION));
    const removedRows = async () =>
      (await rows<{ n: number }>("select count(*)::int as n from app.audit_log where workspace_id = $1 and action in ('item.removed', 'position.removed')", [wsId]))[0]!.n;
    const removedBefore = await removedRows();
    const token = await removeWithUndo(list.id, list.items);
    await undo(token);
    const removedAfter = await removedRows();
    expect(removedAfter - removedBefore).toBe(3);
    expect(await auditCount("item.restored", list.items[0])).toBe(1);
    expect(await auditCount("removal.undone", token)).toBe(1);
    const mark = (await rows<{ after: unknown; actor_id: string }>("select after, actor_id from app.audit_log where action = 'removal.undone' and target_id = $1", [token]))[0]!;
    expect(mark).toEqual({ after: { items: 2, skipped: 0, positions: 1 }, actor_id: owner.id });
  });
});

describe("who can undo, and when", () => {
  it("refuses another member of the workspace, and restores nothing", async () => {
    const list = await listWith(2);
    const token = await removeWithUndo(list.id, list.items);
    for (const user of [editor.id, outsider.id]) {
      const workspace = user === outsider.id ? otherSlug : slug;
      expect(await undo(token, user, workspace)).toMatchObject({ ok: false, reason: "gone" });
    }
    expect(await itemsOf(list.items)).toEqual([]);
    // The owner still can.
    expect(await undo(token)).toMatchObject({ ok: true });
  });

  it("is not reachable from another workspace the same user belongs to", async () => {
    const list = await listWith(2);
    const token = await removeWithUndo(list.id, list.items);
    expect(await undo(token, owner.id, otherSlug)).toMatchObject({ ok: false, reason: "gone" });
    expect(await rows("select 1 from app.watchlist_items where watchlist_id = $1", [list.id])).toEqual([]);
    expect(await rows("select 1 from app.audit_log where target_id = $1", [token])).toEqual([]);
  });

  it("is refused for a viewer, and for an editor who was demoted since", async () => {
    const list = await listWith(2);
    const token = await removeWithUndo(list.id, list.items);
    expect(await undo(token, viewer.id)).toMatchObject({ ok: false, reason: "viewer", message: "Viewers cannot change lists." });
    const own = await listWith(2, { user: editor.id });
    const mine = await removeWithUndo(own.id, own.items, editor.id);
    await rows("update app.memberships set role = 'viewer' where workspace_id = $1 and user_id = $2", [wsId, editor.id]);
    try {
      expect(await undo(mine, editor.id)).toMatchObject({ ok: false, reason: "viewer" });
    } finally {
      await rows("update app.memberships set role = 'editor' where workspace_id = $1 and user_id = $2", [wsId, editor.id]);
    }
    expect(await itemsOf(own.items)).toEqual([]);
    expect(await undo(mine, editor.id)).toMatchObject({ ok: true });
  });

  it("is refused for a client guest", async () => {
    const guest = await makeUser(t, "Gail");
    await addMember(guest.id, wsId, "guest", acme);
    const list = await listWith(1, { clientId: acme });
    const token = await removeWithUndo(list.id, list.items);
    expect(await undo(token, guest.id)).toMatchObject({ ok: false, reason: "viewer" });
    expect(await itemsOf(list.items)).toEqual([]);
  });

  it("expires after 10 minutes, restoring nothing", async () => {
    const list = await listWith(2);
    const token = await removeWithUndo(list.id, list.items);
    await rows("update app.audit_log set at = now() - interval '11 minutes' where workspace_id = $1 and before ->> 'undo' = $2", [wsId, token]);
    expect(await undo(token)).toMatchObject({ ok: false, reason: "expired", message: "Undo is only available for 10 minutes after a removal." });
    expect(await itemsOf(list.items)).toEqual([]);
    // Just inside the window it still works.
    const fresh = await listWith(1);
    const again = await removeWithUndo(fresh.id, fresh.items);
    await rows("update app.audit_log set at = now() - interval '9 minutes' where workspace_id = $1 and before ->> 'undo' = $2", [wsId, again]);
    expect(await undo(again)).toMatchObject({ ok: true });
  });

  it("knows nothing of a made-up or malformed token", async () => {
    for (const token of [crypto.randomUUID(), "not-a-token", "", "' or 1=1 --"]) {
      expect(await undo(token)).toMatchObject({ ok: false, reason: "gone", message: "Nothing to undo." });
    }
  });
});

describe("once only", () => {
  it("a replay changes nothing more", async () => {
    const list = await listWith(3);
    await asOwner((tx) => setPosition(tx, list.bills[0]!, null, POSITION));
    const token = await removeWithUndo(list.id, list.items);
    const first = await undo(token);
    expect(first).toMatchObject({ ok: true, again: false });
    // The reader removes one again; the old token must not bring it back a second time.
    const second = await removeWithUndo(list.id, [list.items[0]!]);
    expect(second).not.toBe(token);
    const replay = await undo(token);
    expect(replay).toMatchObject({ ok: true, again: true, items: [] });
    expect((await itemsOf(list.items)).map((i) => i.id).sort()).toEqual([list.items[1], list.items[2]].sort());
    expect(await auditCount("removal.undone", token)).toBe(1);
  });

  it("two undos at once restore once", async () => {
    const list = await listWith(4);
    const token = await removeWithUndo(list.id, list.items);
    const [a, b] = await Promise.all([undo(token), undo(token)]);
    const restored = [a, b].map((r) => (r.ok ? r.items.length : -1));
    expect(restored.sort()).toEqual([0, 4]);
    expect(await auditCount("removal.undone", token)).toBe(1);
    expect((await itemsOf(list.items)).length).toBe(4);
  });
});

describe("what it never does", () => {
  it("does not restore onto an archived list", async () => {
    const list = await listWith(2);
    const token = await removeWithUndo(list.id, list.items);
    await rows("update app.watchlists set archived_at = now() where id = $1", [list.id]);
    expect(await undo(token)).toMatchObject({ ok: false, reason: "archived", message: "That list is archived, so the bills were not restored." });
    expect(await itemsOf(list.items)).toEqual([]);
    expect(await auditCount("removal.undone", token)).toBe(0);
  });

  it("keeps the Free plan's bill limit", async () => {
    const free = (fn: (tx: WorkspaceTx) => Promise<unknown>) => inWorkspace(owner.id, freeSlug, fn);
    const from = next;
    next += 26;
    const listId = (await free(async (tx) => {
      const id = await createList(tx, "Free list", null);
      await addBills(tx, id, core.jurisdictionId, numbers(from, 25));
      return id;
    })) as string;
    const first = (await rows<{ id: string }>("select wi.id from app.watchlist_items wi join core.bills b on b.id = wi.bill_id where wi.watchlist_id = $1 and b.identifier = $2", [listId, `HB ${from}`]))[0]!.id;
    const token = await removeWithUndo(listId, [first], owner.id, freeSlug);
    // The freed room is used by another bill, so restoring the first would make 26.
    await free((tx) => addBills(tx, listId, core.jurisdictionId, `HB ${from + 25}`));
    const r = await undo(token, owner.id, freeSlug);
    expect(r).toMatchObject({ ok: false, reason: "limit" });
    expect((r as { message: string }).message).toMatch(/^The Free plan tracks up to 25 bills/);
    expect(await rows("select 1 from app.watchlist_items where id = $1", [first])).toEqual([]);
    // With room again it restores.
    const other = (await rows<{ id: string }>("select wi.id from app.watchlist_items wi join core.bills b on b.id = wi.bill_id where wi.watchlist_id = $1 and b.identifier = $2", [listId, `HB ${from + 25}`]))[0]!.id;
    await removeWithUndo(listId, [other], owner.id, freeSlug);
    expect(await undo(token, owner.id, freeSlug)).toMatchObject({ ok: true });
  });

  it("restores without a client that was deleted since, and without a server error", async () => {
    const list = await listWith(2);
    const gone = (await rows<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, $2) returning id", [wsId, `Gone ${t}`]))[0]!.id;
    await rows("update app.watchlist_items set client_id = $1 where id = any($2)", [gone, list.items]);
    // A position held for that client goes with the second item's bill.
    await asOwner((tx) => setPosition(tx, list.bills[1]!, gone, POSITION));
    const token = await removeWithUndo(list.id, list.items);
    await rows("delete from app.positions where client_id = $1", [gone]);
    await rows("delete from app.clients where id = $1", [gone]);
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, positions: 0 });
    const back = await itemsOf(list.items);
    expect(back.map((i) => i.id).sort()).toEqual([...list.items].sort());
    expect(back.every((i) => i.client_id === null)).toBe(true);
  });

  it("skips an item the bill gained again since", async () => {
    const list = await listWith(3);
    const token = await removeWithUndo(list.id, list.items);
    await asOwner((tx) => addBills(tx, list.id, core.jurisdictionId, `HB ${next - 3}`));
    const readded = (await rows<{ id: string }>("select id from app.watchlist_items where watchlist_id = $1", [list.id]))[0]!.id;
    expect(list.items).not.toContain(readded);
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, skipped: 1 });
    expect((r as { items: unknown[] }).items).toHaveLength(2);
    const now = await rows<{ id: string }>("select id from app.watchlist_items where watchlist_id = $1 order by id", [list.id]);
    expect(now).toHaveLength(3);
    expect(now.map((x) => x.id)).toContain(readded);
  });

  it("never overwrites a position set since", async () => {
    const list = await listWith(2);
    await asOwner((tx) => setPosition(tx, list.bills[0]!, null, POSITION));
    const token = await removeWithUndo(list.id, list.items);
    // A newer position, made on the bill from another list after the removal.
    await asOwner(async (tx) => {
      const other = await createList(tx, `Newer ${t}`, null);
      await addBills(tx, other, core.jurisdictionId, `HB ${next - 2}`);
      await setPosition(tx, list.bills[0]!, null, { ...POSITION, grade: "support", condition: null, reason: "Changed my mind", notes: null, tags: [] });
    });
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, positions: 0 });
    const held = await rows<{ grade: string; reason: string }>("select grade, reason from app.positions where workspace_id = $1 and bill_id = $2 and client_id is null", [wsId, list.bills[0]]);
    expect(held).toEqual([{ grade: "support", reason: "Changed my mind" }]);
  });
});

describe("the list's Undo button, through the actions", () => {
  const form = (fields: Record<string, string | string[]>) => {
    const f = new FormData();
    for (const [k, v] of Object.entries(fields)) for (const one of [v].flat()) f.append(k, one);
    f.set(IN_PLACE, "1");
    return f;
  };

  it("removes with the words and token the toast needs, then undoes with the token alone", async () => {
    const list = await listWith(2);
    await asOwner((tx) => setPosition(tx, list.bills[0]!, null, POSITION));
    session.userId = owner.id;
    const removed = await bulkListAction(slug, list.id, {}, form({ op: "remove-confirmed", itemId: list.items, dropPositions: "1" }));
    expect(removed).toMatchObject({ ok: true, message: "Removed 2 bills from the list.", undo: { slug } });
    const token = removed!.undo!.token;
    // Another signed-in member cannot use it; the owner can.
    session.userId = editor.id;
    expect(await undoRemovalAction(slug, token)).toEqual({ ok: false, message: "Nothing to undo." });
    session.userId = owner.id;
    expect(await undoRemovalAction(slug, token)).toEqual({ ok: true, message: "Restored 2 bills." });
    expect(await undoRemovalAction(slug, token)).toEqual({ ok: true, message: "Already restored." });
    expect((await itemsOf(list.items)).length).toBe(2);
    expect(await rows("select 1 from app.positions where workspace_id = $1 and bill_id = $2", [wsId, list.bills[0]])).toHaveLength(1);
  });

  it("says 'Removed 1 bill from the list.' for one", async () => {
    const list = await listWith(2);
    session.userId = owner.id;
    const removed = await bulkListAction(slug, list.id, {}, form({ op: "remove-confirmed", itemId: [list.items[0]!], dropPositions: "" }));
    expect(removed).toMatchObject({ ok: true, message: "Removed 1 bill from the list." });
  });
});
