// K-940 item 2 (decision 0841): Undo for a bulk change of owner, position, or list, against the
// database. Exact to the earlier value of each bill; a bill someone else changed since is left as
// it is and counted; once only; the maker only; ten minutes; one workspace.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { asUser, inWorkspace, type WorkspaceTx } from "@/lib/db";
import { assignItems, copyItems, listItemsFor, setBulkPosition } from "@/lib/data/bills";
import { addBills, createList, removeItem } from "@/lib/data/lists";
import { markReviewed, setPosition, type PositionFields } from "@/lib/data/positions";
import { restoreBulkChange, type BulkRestored } from "@/lib/data/undoBulk";
import { bulkUndoneLine } from "@/lib/bulkUndo";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), requireUserId: async () => session.userId, currentUserId: async () => session.userId }));
vi.mock("next/cache", () => ({ revalidatePath: () => undefined, revalidateTag: () => undefined }));
vi.mock("next/navigation", () => ({
  redirect: (url: string) => {
    throw Object.assign(new Error("NEXT_REDIRECT"), { digest: `NEXT_REDIRECT;replace;${url};307;` });
  },
}));
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: "localhost:3000" }) }));
const { bulkListAction, undoBulkAction } = await import("@/lib/actions/workspace");
const { IN_PLACE } = await import("@/lib/inPlace");

const t = tag();
const slug = `k940u-${t}`;
const otherSlug = `k940x-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let outsider: { id: string };
let wsId: string;

const as = <T>(u: { id: string }, ws: string, fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(u.id, ws, fn);
const SUPPORT: PositionFields = { grade: "support", reason: "Helps tenants", condition: null, draftId: null, tags: ["housing"], notes: "Call Tuesday" };
let next = 1;
async function rows<T = Record<string, unknown>>(sql: string, params: unknown[] = []): Promise<T[]> {
  const c = await admin();
  try {
    return (await c.query(sql, params)).rows as T[];
  } finally {
    await c.end();
  }
}

/** A list of n of the three fixture bills' siblings: bills HB 101+ made below. */
async function listWith(n: number, user = owner) {
  const from = 100 + next;
  next += n;
  return as(user, slug, async (tx) => {
    const id = await createList(tx, `Bulk ${from} ${Math.random().toString(36).slice(2, 6)}`, null);
    await addBills(tx, id, core.jurisdictionId, Array.from({ length: n }, (_, i) => `HB ${from + i}`).join(", "));
    const { rows } = await tx.client.query<{ id: string; billId: string }>(
      `select wi.id, wi.bill_id as "billId" from app.watchlist_items wi join core.bills b on b.id = wi.bill_id where wi.watchlist_id = $1 order by b.base_number`,
      [id],
    );
    return { id, items: rows.map((r) => r.id), bills: rows.map((r) => r.billId) };
  });
}
const owners = (ids: string[]) => rows<{ id: string; assignee_id: string | null }>("select id, assignee_id from app.watchlist_items where id = any($1) order by id", [ids]);
const undo = (token: string, u = owner, ws = slug): Promise<BulkRestored> => as(u, ws, (tx) => restoreBulkChange(tx, token));

beforeAll(async () => {
  core = await makeCore(t);
  const a = await admin();
  try {
    const sess = await a.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId]);
    for (let n = 101; n <= 200; n++) {
      await a.query(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', $4, $5, $6, 'introduced', '2027-01-12', '2027-01-12', '\\x00', now())`,
        [core.jurisdictionId, sess.rows[0]!.id, core.lower, n, `HB ${n}`, `Concerning item ${n}`],
      );
    }
  } finally {
    await a.end();
  }
  owner = await makeUser(t, "Owen");
  editor = await makeUser(t, "Pat");
  viewer = await makeUser(t, "Vic");
  outsider = await makeUser(t, "Olga");
  wsId = await makeWorkspace(owner.id, slug, "K-940 undo");
  const otherId = await makeWorkspace(outsider.id, otherSlug, "K-940 other");
  await addMember(editor.id, wsId, "editor");
  await addMember(viewer.id, wsId, "viewer");
  await addMember(owner.id, otherId, "editor");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = any($1)", [[wsId, otherId]]);
  } finally {
    await c.end();
  }
});
afterAll(() => cleanup(t));

describe("Undo of a bulk owner change", () => {
  it("puts back each bill's own earlier owner, and says so once", async () => {
    const l = await listWith(3);
    // Bill 3 already belonged to the editor; bills 1 and 2 to nobody.
    await as(owner, slug, async (tx) => assignItems(tx, await listItemsFor(tx, l.id, [l.items[2]!]), editor.id));
    const token = crypto.randomUUID();
    const n = await as(owner, slug, async (tx) => assignItems(tx, await listItemsFor(tx, l.id, l.items), owner.id, token));
    expect(n).toBe(3);
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, kind: "assign", undone: 3, skipped: 0, again: false });
    const now = await owners(l.items);
    expect(Object.fromEntries(now.map((x) => [x.id, x.assignee_id]))).toEqual({ [l.items[0]!]: null, [l.items[1]!]: null, [l.items[2]!]: editor.id });
    expect(await undo(token)).toMatchObject({ ok: true, again: true, undone: 0 });
  });

  it("leaves a bill someone else changed since, and counts it", async () => {
    const l = await listWith(3);
    const token = crypto.randomUUID();
    await as(owner, slug, async (tx) => assignItems(tx, await listItemsFor(tx, l.id, l.items), owner.id, token));
    await as(editor, slug, async (tx) => assignItems(tx, await listItemsFor(tx, l.id, [l.items[1]!]), editor.id));
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, undone: 2, skipped: 1 });
    const now = Object.fromEntries((await owners(l.items)).map((x) => [x.id, x.assignee_id]));
    expect(now).toEqual({ [l.items[0]!]: null, [l.items[1]!]: editor.id, [l.items[2]!]: null });
    expect(bulkUndoneLine("assign", 2, 1)).toBe("Undid the owner change on 2 bills. 1 bill was left as it is because it was changed since.");
  });
});

describe("Undo of a bulk position change", () => {
  it("puts back each position exactly, and removes one the change made", async () => {
    const l = await listWith(2);
    await as(owner, slug, (tx) => setPosition(tx, l.bills[0]!, null, SUPPORT));
    const before = (await rows("select grade, reason, condition, tags, notes, set_by, set_at::text as set_at, bill_version_id from app.positions where bill_id = $1", [l.bills[0]!]))[0];
    const token = crypto.randomUUID();
    const r0 = await as(editor, slug, async (tx) => setBulkPosition(tx, await listItemsFor(tx, l.id, l.items), null, "oppose", token));
    expect(r0.saved).toBe(2);
    expect((await rows("select grade from app.positions where bill_id = $1", [l.bills[1]!]))[0]).toMatchObject({ grade: "oppose" });
    const r = await undo(token, editor);
    expect(r).toMatchObject({ ok: true, kind: "position", undone: 2, skipped: 0 });
    expect((await rows("select grade, reason, condition, tags, notes, set_by, set_at::text as set_at, bill_version_id from app.positions where bill_id = $1", [l.bills[0]!]))[0]).toEqual(before);
    expect(await rows("select 1 from app.positions where bill_id = $1", [l.bills[1]!])).toHaveLength(0);
  });

  it("leaves a position someone set since", async () => {
    const l = await listWith(2);
    const token = crypto.randomUUID();
    await as(owner, slug, async (tx) => setBulkPosition(tx, await listItemsFor(tx, l.id, l.items), null, "support", token));
    await as(editor, slug, (tx) => setPosition(tx, l.bills[0]!, null, { ...SUPPORT, grade: "monitor", reason: "Changed my mind" }));
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, undone: 1, skipped: 1 });
    expect((await rows("select grade, reason from app.positions where bill_id = $1", [l.bills[0]!]))[0]).toMatchObject({ grade: "monitor", reason: "Changed my mind" });
    expect(await rows("select 1 from app.positions where bill_id = $1", [l.bills[1]!])).toHaveLength(0);
  });

  it("leaves a position someone reviewed against a newer version alone, and counts it", async () => {
    const l = await listWith(2);
    await as(owner, slug, (tx) => setPosition(tx, l.bills[0]!, null, SUPPORT));
    const token = crypto.randomUUID();
    await as(owner, slug, async (tx) => setBulkPosition(tx, await listItemsFor(tx, l.id, l.items), null, "oppose", token));
    // A newer version arrives and another member reviews both positions against it.
    const a = await admin();
    try {
      for (const billId of l.bills) {
        await a.query(
          `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
           values ($1, 'rev', 'Substitute', 1, 'https://example.test/rev')`,
          [billId],
        );
      }
    } finally {
      await a.end();
    }
    for (const billId of l.bills) expect(await as(editor, slug, (tx) => markReviewed(tx, billId, null))).toBe(true);
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, kind: "position", undone: 0, skipped: 2 });
    const now = await rows<{ bill_id: string; grade: string }>("select bill_id, grade from app.positions where bill_id = any($1)", [l.bills]);
    expect(now).toHaveLength(2);
    expect(now.find((x) => x.bill_id === l.bills[0]!)?.grade).toBe("oppose");
    expect(now.find((x) => x.bill_id === l.bills[1]!)?.grade).toBe("oppose");
  });

  it("restores an earlier null version so a position stays due for review", async () => {
    const l = await listWith(1);
    await as(owner, slug, (tx) => setPosition(tx, l.bills[0]!, null, SUPPORT));
    expect((await rows<{ bill_version_id: string | null }>("select bill_version_id from app.positions where bill_id = $1", [l.bills[0]!]))[0]!.bill_version_id).toBeNull();
    const a = await admin();
    try {
      await a.query(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
         values ($1, 'rev', 'Substitute', 1, 'https://example.test/rev')`,
        [l.bills[0]!],
      );
    } finally {
      await a.end();
    }
    const token = crypto.randomUUID();
    await as(owner, slug, async (tx) => setBulkPosition(tx, await listItemsFor(tx, l.id, l.items), null, "oppose", token));
    expect((await rows<{ bill_version_id: string | null }>("select bill_version_id from app.positions where bill_id = $1", [l.bills[0]!]))[0]!.bill_version_id).not.toBeNull();
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, kind: "position", undone: 1, skipped: 0 });
    expect(await rows("select grade, bill_version_id from app.positions where bill_id = $1", [l.bills[0]!])).toEqual([
      { grade: "support", bill_version_id: null },
    ]);
  });
});

describe("Undo of Add to list", () => {
  it("takes the added bills off the other list, and spares one that was used since or is now only there", async () => {
    const from = await listWith(3);
    const to = await as(owner, slug, (tx) => createList(tx, `Dest ${Math.random().toString(36).slice(2, 6)}`, null));
    const token = crypto.randomUUID();
    const r0 = await as(owner, slug, async (tx) => copyItems(tx, await listItemsFor(tx, from.id, from.items), to, token));
    expect(r0.added).toHaveLength(3);
    // Bill 1: the copy was given an owner since. Bill 2: its first item was removed, so the copy is its only one.
    // Pick by bill id: copyItems returns ids in their UUID order, not the bills' order.
    const copies = await rows<{ id: string; bill_id: string }>("select id, bill_id from app.watchlist_items where watchlist_id = $1", [to]);
    const bill1Copy = copies.find((c) => c.bill_id === from.bills[0]!)!.id;
    await as(editor, slug, async (tx) => assignItems(tx, await listItemsFor(tx, to, [bill1Copy]), editor.id));
    await as(owner, slug, (tx) => removeItem(tx, from.items[1]!, { dropPositions: "0" }));
    const r = await undo(token);
    expect(r).toMatchObject({ ok: true, kind: "copy", undone: 1, skipped: 2 });
    const left = await rows<{ bill_id: string }>("select bill_id from app.watchlist_items where watchlist_id = $1 order by bill_id", [to]);
    expect(left.map((x) => x.bill_id).sort()).toEqual([from.bills[0]!, from.bills[1]!].sort());
  });
});

describe("who, when, and where", () => {
  it("refuses another member, a viewer, another workspace, and a made-up token", async () => {
    const l = await listWith(2);
    const token = crypto.randomUUID();
    await as(owner, slug, async (tx) => assignItems(tx, await listItemsFor(tx, l.id, l.items), owner.id, token));
    expect(await undo(token, editor)).toMatchObject({ ok: false, reason: "gone" });
    expect(await undo(token, viewer)).toMatchObject({ ok: false, reason: "viewer" });
    expect(await undo(token, owner, otherSlug)).toMatchObject({ ok: false, reason: "gone" });
    expect(await undo("not-a-token")).toMatchObject({ ok: false, reason: "gone" });
    expect(await undo(crypto.randomUUID())).toMatchObject({ ok: false, reason: "gone" });
    expect(await undo(token)).toMatchObject({ ok: true, undone: 2 });
  });

  it("expires after ten minutes", async () => {
    const l = await listWith(1);
    const token = crypto.randomUUID();
    await as(owner, slug, async (tx) => assignItems(tx, await listItemsFor(tx, l.id, l.items), owner.id, token));
    await rows("update app.audit_log set at = now() - interval '11 minutes' where after ->> 'undo' = $1", [token]);
    expect(await undo(token)).toMatchObject({ ok: false, reason: "expired" });
    expect((await owners(l.items))[0]!.assignee_id).toBe(owner.id);
  });

  it("lets an editor read only their own bulk undo rows, not ordinary individual edits", async () => {
    const l = await listWith(2);
    // Ordinary edits, with no Undo token.
    await as(editor, slug, (tx) => setPosition(tx, l.bills[0]!, null, SUPPORT));
    await as(editor, slug, async (tx) => assignItems(tx, await listItemsFor(tx, l.id, [l.items[0]!]), editor.id));
    const from = await listWith(1);
    const plainDest = await as(editor, slug, (tx) => createList(tx, `Plain dest ${Math.random().toString(36).slice(2, 6)}`, null));
    await as(editor, slug, async (tx) => copyItems(tx, await listItemsFor(tx, from.id, from.items), plainDest));
    // Bulk edits, each with its own Undo token.
    const assignToken = crypto.randomUUID();
    await as(editor, slug, async (tx) => assignItems(tx, await listItemsFor(tx, l.id, [l.items[1]!]), owner.id, assignToken));
    const posToken = crypto.randomUUID();
    await as(editor, slug, async (tx) => setBulkPosition(tx, await listItemsFor(tx, l.id, [l.items[1]!]), null, "oppose", posToken));
    const copyDest = await as(editor, slug, (tx) => createList(tx, `Bulk dest ${Math.random().toString(36).slice(2, 6)}`, null));
    const copyToken = crypto.randomUUID();
    await as(editor, slug, async (tx) => copyItems(tx, await listItemsFor(tx, from.id, from.items), copyDest, copyToken));
    const all = await rows<{ id: string; action: string; after: { undo?: unknown } | null }>(
      `select id, action, after from app.audit_log
        where workspace_id = $1 and actor_id = $2 and action in ('position.changed', 'item.assigned', 'item.added')`,
      [wsId, editor.id],
    );
    const withUndo = all.filter((r) => typeof r.after?.undo === "string");
    const withoutUndo = all.filter((r) => typeof r.after?.undo !== "string");
    expect(withoutUndo.length).toBeGreaterThanOrEqual(3);
    expect(withUndo.map((r) => r.after!.undo)).toEqual(expect.arrayContaining([assignToken, copyToken, posToken]));
    const seen = await asUser(editor.id, async (_db, client) => {
      const ids = all.map((r) => r.id);
      return (await client.query<{ id: string }>("select id from app.audit_log where id = any($1::bigint[])", [ids])).rows.map((r) => r.id);
    });
    expect(seen.sort()).toEqual(withUndo.map((r) => r.id).sort());
    // The undone marker is readable as well.
    expect(await undo(assignToken, editor)).toMatchObject({ ok: true, undone: 1 });
    const marker = await asUser(editor.id, async (_db, client) =>
      (await client.query("select 1 from app.audit_log where action = 'bulk.undone' and target_id = $1", [assignToken])).rowCount,
    );
    expect(marker).toBe(1);
  });

  it("keeps the log append-only: undo adds rows", async () => {
    const l = await listWith(1);
    const token = crypto.randomUUID();
    await as(owner, slug, async (tx) => assignItems(tx, await listItemsFor(tx, l.id, l.items), owner.id, token));
    const count = async () => Number((await rows<{ n: number }>("select count(*)::int as n from app.audit_log where workspace_id = $1", [wsId]))[0]!.n);
    const n = await count();
    await undo(token);
    expect(await count()).toBeGreaterThan(n);
    expect(await rows("select 1 from app.audit_log where action = 'bulk.undone' and target_id = $1", [token])).toHaveLength(1);
  });
});

describe("the bulk bar's toast", () => {
  it("offers Undo with the bulk kind for owner, position, and list, and Undo restores", async () => {
    session.userId = owner.id;
    const l = await listWith(2);
    const dest = await as(owner, slug, (tx) => createList(tx, `Toast dest ${Math.random().toString(36).slice(2, 6)}`, null));
    const send = async (fields: Record<string, string>) => {
      const form = new FormData();
      form.set(IN_PLACE, "1");
      for (const id of l.items) form.append("itemId", id);
      for (const [k, v] of Object.entries(fields)) form.set(k, v);
      return bulkListAction(slug, l.id, {}, form);
    };
    const a = await send({ op: "assign", assignee: "me" });
    expect(a.undo).toMatchObject({ slug, kind: "bulk" });
    const p = await send({ op: "position", grade: "support" });
    expect(p.undo).toMatchObject({ kind: "bulk" });
    const c = await send({ op: "copy", toList: dest });
    expect(c.undo).toMatchObject({ kind: "bulk" });
    for (const s of [c, p, a]) {
      const r = await undoBulkAction(slug, s.undo!.token);
      expect(r.ok).toBe(true);
      expect(r.message).toMatch(/^Undid /);
    }
    expect((await owners(l.items)).every((x) => x.assignee_id === null)).toBe(true);
    expect(await rows("select 1 from app.positions where bill_id = any($1)", [l.bills])).toHaveLength(0);
    expect(await rows("select 1 from app.watchlist_items where watchlist_id = $1", [dest])).toHaveLength(0);
    const nothing = await send({ op: "assign", assignee: "none" });
    expect(nothing.undo).toBeUndefined();
  });
  it("says nothing was done when nothing was undone", () => {
    expect(bulkUndoneLine("copy", 0, 0)).toBe("Nothing was undone.");
    expect(bulkUndoneLine("position", 1, 0)).toBe("Undid the position change on 1 bill.");
    expect(bulkUndoneLine("copy", 0, 3)).toBe("Nothing was undone. 3 bills were left as they are because they were changed since.");
  });
});
