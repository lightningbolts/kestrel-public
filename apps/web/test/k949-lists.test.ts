// K-949: rename, archive, undo, and put back a list from its own page, with role refusals,
// workspace isolation, audit rows, untouched bills/positions/history, and the Free plan's list
// limit on restore.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { addBills, archiveList, createList, folderTree, renameList, restoreList } from "@/lib/data/lists";
import { readFields, setPosition } from "@/lib/data/positions";
import { recordView } from "@/lib/data/views";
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

const { archiveListAction, renameListAction, restoreListAction } = await import("@/lib/actions/workspace");

const t = tag();
const slug = `k949f-${t}`;
const freeSlug = `k949p-${t}`;
const otherSlug = `k949o-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let guest: { id: string };
let outsider: { id: string };
let wsId: string;
let freeId: string;
let otherId: string;
let clientId: string;
let listId: string;
let positionId: string | null = null;
let viewBefore: { visits: number; first: string | null } = { visits: 0, first: null };

const IN_PLACE = "_inplace";
function form(fields: Record<string, string>, inPlace = true): FormData {
  const f = new FormData();
  for (const [k, v] of Object.entries(fields)) f.set(k, v);
  if (inPlace) f.set(IN_PLACE, "1");
  return f;
}
async function audit(action: string, workspaceId = wsId): Promise<number> {
  const c = await admin();
  try {
    return (
      await c.query<{ n: number }>("select count(*)::int as n from app.audit_log where workspace_id = $1 and action = $2", [
        workspaceId,
        action,
      ])
    ).rows[0]!.n;
  } finally {
    await c.end();
  }
}
async function count(sql: string, params: unknown[]): Promise<number> {
  const c = await admin();
  try {
    return (await c.query<{ n: number }>(sql, params)).rows[0]!.n;
  } finally {
    await c.end();
  }
}
const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Owen");
  editor = await makeUser(t, "Edie");
  viewer = await makeUser(t, "Vera");
  guest = await makeUser(t, "Gail");
  outsider = await makeUser(t, "Otto");
  wsId = await makeWorkspace(owner.id, slug, "K-949 firm");
  freeId = await makeWorkspace(owner.id, freeSlug, "K-949 free");
  otherId = await makeWorkspace(outsider.id, otherSlug, "K-949 other");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
    await c.query("update app.workspaces set plan = 'firm' where id = $1", [otherId]);
  } finally {
    await c.end();
  }
  await addMember(editor.id, wsId, "editor");
  await addMember(viewer.id, wsId, "viewer");
  clientId = await asOwner(async (tx) => {
    const r = await tx.client.query<{ id: string }>(
      `insert into app.clients (workspace_id, name) values ($1, 'Acme Health') returning id`,
      [tx.ws.id],
    );
    return r.rows[0]!.id;
  });
  await addMember(guest.id, wsId, "guest", clientId);
  listId = await asOwner((tx) => createList(tx, "Housing", clientId));
  await asOwner(async (tx) => {
    await addBills(tx, listId, core.jurisdictionId, "HB 1, HB 2");
    await setPosition(tx, core.bills[0]!.id, clientId, readFields({ grade: "support", reason: "Keep it" })!);
    await recordView(tx, core.bills[0]!.id, "workspace");
    const pr = await tx.client.query<{ id: string }>(
      "select id from app.positions where workspace_id = $1 and bill_id = $2",
      [tx.ws.id, core.bills[0]!.id],
    );
    positionId = pr.rows[0]?.id ?? null;
    const vr = await tx.client.query<{ n: number; first: string | null }>(
      "select count(*)::int as n, min(viewed_at::text) as first from app.bill_views where workspace_id = $1",
      [tx.ws.id],
    );
    viewBefore = { visits: vr.rows[0]!.n, first: vr.rows[0]!.first };
  });
});

afterAll(async () => {
  await cleanup(t);
});

describe("renaming a list", () => {
  it("renames it from its own page, trims the name, and writes the audit log", async () => {
    session.userId = owner.id;
    const before = await audit("list.renamed");
    const out = await renameListAction(slug, listId, form({ name: "  Housing and rents  " }));
    expect(out.ok).toBe(true);
    expect(out.message).toContain("Housing and rents");
    const c2 = await admin();
    let renamed = "";
    try {
      renamed = (await c2.query<{ name: string }>("select name from app.watchlists where id = $1", [listId])).rows[0]!.name;
    } finally {
      await c2.end();
    }
    expect(renamed).toBe("Housing and rents");
    expect(await audit("list.renamed")).toBe(before + 1);
    const c = await admin();
    try {
      const row = (
        await c.query<{ before: { name: string }; after: { name: string } }>(
          "select before, after from app.audit_log where workspace_id = $1 and action = 'list.renamed' order by id desc limit 1",
          [wsId],
        )
      ).rows[0]!;
      expect(row.before.name).toBe("Housing");
      expect(row.after.name).toBe("Housing and rents");
    } finally {
      await c.end();
    }
    // Rename back so later tests start from Housing.
    await renameListAction(slug, listId, form({ name: "Housing" }));
  });

  it("refuses an empty or too-long name with the same checks as New list", async () => {
    session.userId = owner.id;
    const before = await audit("list.renamed");
    expect(await renameListAction(slug, listId, form({ name: "   " }))).toEqual({
      ok: false,
      message: "Enter a name for the list",
    });
    const long = await renameListAction(slug, listId, form({ name: "x".repeat(121) }));
    expect(long.ok).toBe(false);
    expect(long.message).toMatch(/120 characters/);
    expect(await audit("list.renamed")).toBe(before);
    expect((await asOwner((tx) => folderTree(tx))).lists.find((l) => l.id === listId)!.name).toBe("Housing");
  });

  it("refuses a viewer and a client guest, and leaves the name alone", async () => {
    for (const who of [viewer.id, guest.id]) {
      session.userId = who;
      const out = await renameListAction(slug, listId, form({ name: "Nope" }));
      expect(out.ok).toBe(false);
      expect((await asOwner((tx) => folderTree(tx))).lists.find((l) => l.id === listId)!.name).toBe("Housing");
    }
    await expect(inWorkspace(viewer.id, slug, (tx) => renameList(tx, listId, "Nope"))).rejects.toThrow(/role|Viewers/);
  });
});

describe("archiving, undo, and putting a list back", () => {
  it("archives without asking, shows an Undo token, keeps bills, positions, and history, and audits it", async () => {
    session.userId = owner.id;
    const itemsBefore = await count("select count(*)::int as n from app.watchlist_items where workspace_id = $1", [wsId]);
    const posBefore = await count("select count(*)::int as n from app.positions where workspace_id = $1", [wsId]);
    const viewsBefore = await count("select count(*)::int as n from app.bill_views where workspace_id = $1", [wsId]);
    const before = await audit("list.archived");
    const out = await archiveListAction(slug, listId, form({}));
    expect(out.ok).toBe(true);
    expect(out.message).toMatch(/Archived the list Housing/);
    expect(out.undo).toEqual({ slug, token: listId, kind: "list" });
    expect((out as { to?: string }).to).toBe(`/w/${slug}`);
    const c = await admin();
    try {
      const row = (
        await c.query<{ archived_at: string | null }>("select archived_at::text as archived_at from app.watchlists where id = $1", [listId])
      ).rows[0]!;
      expect(row.archived_at).not.toBeNull();
    } finally {
      await c.end();
    }
    expect(await count("select count(*)::int as n from app.watchlist_items where workspace_id = $1", [wsId])).toBe(itemsBefore);
    expect(await count("select count(*)::int as n from app.positions where workspace_id = $1", [wsId])).toBe(posBefore);
    expect(await count("select count(*)::int as n from app.bill_views where workspace_id = $1", [wsId])).toBe(viewsBefore);
    const tree = await asOwner((tx) => folderTree(tx));
    expect(tree.lists.map((l) => l.id)).not.toContain(listId);
    expect(tree.archived.map((l) => l.id)).toContain(listId);
    expect(await audit("list.archived")).toBe(before + 1);
  });

  it("puts it back from the workspace's archived lists and from Undo, with everything still there", async () => {
    session.userId = owner.id;
    const before = await audit("list.restored");
    const out = await restoreListAction(slug, listId, form({}));
    expect(out.ok).toBe(true);
    expect(out.message).toMatch(/Put back the list Housing/);
    const tree = await asOwner((tx) => folderTree(tx));
    expect(tree.lists.map((l) => l.id)).toContain(listId);
    expect(tree.archived.map((l) => l.id)).not.toContain(listId);
    expect(await audit("list.restored")).toBe(before + 1);
    expect(
      (await count("select count(*)::int as n from app.watchlist_items where workspace_id = $1 and watchlist_id = $2", [wsId, listId])),
    ).toBe(2);
    expect(positionId).toBeTruthy();
    expect(await count("select count(*)::int as n from app.positions where workspace_id = $1 and id = $2", [wsId, positionId])).toBe(1);
    expect(viewBefore.visits).toBeGreaterThan(0);
    expect(await count("select count(*)::int as n from app.bill_views where workspace_id = $1", [wsId])).toBe(viewBefore.visits);

    // Archive again, then Undo with no form (the toast's Undo sends only slug and token).
    await archiveListAction(slug, listId, form({}));
    const undo = await restoreListAction(slug, listId);
    expect(undo.ok).toBe(true);
    expect(undo.message).toMatch(/Put back the list Housing/);
    expect((await asOwner((tx) => folderTree(tx))).lists.map((l) => l.id)).toContain(listId);
  });

  it("refuses archive and restore for a viewer and a client guest", async () => {
    for (const who of [viewer.id, guest.id]) {
      session.userId = who;
      const a = await archiveListAction(slug, listId, form({}));
      expect(a.ok).toBe(false);
      const archived = await asOwner((tx) => folderTree(tx));
      expect(archived.lists.map((l) => l.id)).toContain(listId);
      expect(archived.archived.map((l) => l.id)).not.toContain(listId);
    }
    // An editor can archive, and a viewer cannot restore it.
    session.userId = editor.id;
    expect((await archiveListAction(slug, listId, form({}))).ok).toBe(true);
    for (const who of [viewer.id, guest.id]) {
      session.userId = who;
      expect((await restoreListAction(slug, listId, form({}))).ok).toBe(false);
      expect((await asOwner((tx) => folderTree(tx))).archived.map((l) => l.id)).toContain(listId);
    }
    session.userId = owner.id;
    expect((await restoreListAction(slug, listId, form({}))).ok).toBe(true);
  });

  it("keeps another workspace's list out of reach for every change", async () => {
    // Through the wrong workspace the actions refuse; direct data calls also return null.
    session.userId = owner.id;
    const wrong = await renameListAction(otherSlug, listId, form({ name: "Stolen" }));
    expect(wrong.ok).toBe(false);
    expect((await archiveListAction(otherSlug, listId, form({}))).ok).toBe(false);
    expect((await restoreListAction(otherSlug, listId, form({}))).ok).toBe(false);
    const other = await inWorkspace(outsider.id, otherSlug, (tx) => renameList(tx, listId, "Stolen"));
    expect(other).toBeNull();
    expect(await inWorkspace(outsider.id, otherSlug, (tx) => archiveList(tx, listId))).toBeNull();
    expect(await inWorkspace(outsider.id, otherSlug, (tx) => restoreList(tx, listId))).toBeNull();
    expect((await asOwner((tx) => folderTree(tx))).lists.find((l) => l.id === listId)!.name).toBe("Housing");
  });

  it("refuses to put a Free plan list back past its one-list limit, with the same refusal", async () => {
    session.userId = owner.id;
    // The free workspace already has its one open list; create and archive a second directly
    // (a superuser-style fixture) to put it back past the limit.
    const first = await inWorkspace(owner.id, freeSlug, (tx) => createList(tx, "Open list", null));
    const second = await inWorkspace(owner.id, freeSlug, (tx) => createList(tx, "Archived list", null));
    await inWorkspace(owner.id, freeSlug, (tx) => archiveList(tx, second));
    const out = await restoreListAction(freeSlug, second, form({}));
    expect(out.ok).toBe(false);
    expect(out.message).toMatch(/^The Free plan has one list/);
    expect(await audit("list.restored", freeId)).toBe(0);
    const c = await admin();
    try {
      const row = (
        await c.query<{ archived_at: string | null }>("select archived_at::text as archived_at from app.watchlists where id = $1", [second])
      ).rows[0]!;
      expect(row.archived_at).not.toBeNull();
      const open = await c.query("select 1 from app.watchlists where workspace_id = $1 and archived_at is null", [freeId]);
      expect(open.rowCount).toBe(1);
    } finally {
      await c.end();
    }
    // Archive the open one and the archived one can come back.
    await inWorkspace(owner.id, freeSlug, (tx) => archiveList(tx, first));
    expect((await restoreListAction(freeSlug, second, form({}))).ok).toBe(true);
  });
});
