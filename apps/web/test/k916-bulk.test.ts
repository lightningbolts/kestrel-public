// K-916 (plan T4, decision 0817): the list table's bulk bar, through its server actions, against
// the database.
// - Every bulk action takes only this list's items in this workspace: a forged id from another
//   workspace, another list, or a made-up one refuses the whole selection and writes nothing.
// - Viewers and client guests are refused; an owner must be a member who can edit; a position's
//   holder must be named when the workspace has clients, and must be one of its own clients.
// - Set position keeps each position's reason, tags, and notes.
// - Add to list keeps to the Free plan's bill limit.
// - Remove holds a selection whose bills are on their last list with positions until the reader
//   confirms that exact count (K-912), with scripts or through the no-script confirm step.
// - Two editors acting on one bill from different lists wait in turn: no deadlock, and a bulk
//   position keeps the notes another editor saved a moment before.
// - Add to list names who each list is for, so two clients' same-named lists can be told apart.
// - Live notices go to each audience that can read the change, in runs of at most 50 ids.
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { billItems, billRows, listItemsFor, listOptions, otherLists, removalStep, removeBulk } from "@/lib/data/bills";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { billPositions, readFields, setPosition } from "@/lib/data/positions";
import type { Envelope } from "@/lib/live/notice";
import { IN_PLACE } from "@/lib/inPlace";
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

const { bulkListAction, bulkRemovalImpactAction } = await import("@/lib/actions/workspace");
const { setLiveSender } = await import("@/lib/live/notify");

const t = tag();
const slug = `k916b-${t}`;
const freeSlug = `k916c-${t}`;
const otherSlug = `k916d-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let guest: { id: string };
let outsider: { id: string };
let wsId: string;
let acme: string;
let beta: string;
let foreignClient: string;
let foreignItem: string;
/** Every bill in the test legislature: HB 1 to HB 3 from makeCore, then HB 101 to HB 163 (the last three are the two-editor tests'). */
let bills: { id: string; identifier: string }[];

const sent: { workspaceId: string; envelope: Envelope }[] = [];
const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);
/** A bulk action's undo token: the workspace's slug, the bulk kind, and a fresh v4 UUID. */
const undoOf = (workspaceSlug: string) => ({
  kind: "bulk",
  slug: workspaceSlug,
  token: expect.stringMatching(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/),
});

function form(fields: Record<string, string | string[]>, inPlace = true): FormData {
  const f = new FormData();
  for (const [k, v] of Object.entries(fields)) for (const one of [v].flat()) f.append(k, one);
  if (inPlace) f.set(IN_PLACE, "1");
  return f;
}

async function run(listId: string, fields: Record<string, string | string[]>, as = owner.id, inPlace = true) {
  session.userId = as;
  try {
    return await bulkListAction(slug, listId, { view: "table", q: "HB" }, form(fields, inPlace));
  } catch (error) {
    const digest = (error as { digest?: string }).digest;
    if (digest?.startsWith("NEXT_REDIRECT")) return { redirect: digest.split(";")[2]! };
    throw error;
  }
}

/** A list holding these bills (by identifier) and its item ids in the same order. */
async function listWith(name: string, clientId: string | null, numbers: string[]): Promise<{ id: string; items: string[] }> {
  const id = await asOwner((tx) => createList(tx, name, clientId));
  await asOwner((tx) => addBills(tx, id, core.jurisdictionId, numbers.join(", ")));
  const rows = await asOwner((tx) => billRows(tx, { watchlistId: id }));
  const byNumber = new Map(rows.map((r) => [r.identifier, r.itemId]));
  return { id, items: numbers.map((n) => byNumber.get(n)!) };
}

async function itemCount(listId: string): Promise<number> {
  return (await asOwner((tx) => billRows(tx, { watchlistId: listId }))).length;
}

const pidOf = async (tx: WorkspaceTx) =>
  (await tx.client.query<{ pid: number }>("select pg_backend_pid() as pid")).rows[0]!.pid;

/** Resolves once another connection waits on a lock that connection `pid` holds. */
async function someoneWaitsOn(pid: number): Promise<void> {
  const a = await admin();
  try {
    for (let i = 0; i < 150; i++) {
      const r = await a.query("select 1 from pg_stat_activity where $1::int = any(pg_blocking_pids(pid))", [pid]);
      if (r.rows.length) return;
      await new Promise((done) => setTimeout(done, 20));
    }
    throw new Error("nobody waited on the open transaction");
  } finally {
    await a.end();
  }
}

async function assignees(listId: string): Promise<(string | null)[]> {
  return (await asOwner((tx) => billRows(tx, { watchlistId: listId }))).map((r) => r.assigneeId ?? null);
}

beforeAll(async () => {
  core = await makeCore(t);
  const a = await admin();
  try {
    const session = await a.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId]);
    for (let n = 101; n <= 163; n++) {
      await a.query(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', $4, $5, $6, 'introduced', '2027-01-12', '2027-01-12', '\\x00', now())`,
        [core.jurisdictionId, session.rows[0]!.id, core.lower, n, `HB ${n}`, `Concerning item ${n}`],
      );
    }
    bills = (
      await a.query<{ id: string; identifier: string }>(
        "select id, identifier from core.bills where jurisdiction_id = $1 order by base_number",
        [core.jurisdictionId],
      )
    ).rows;
  } finally {
    await a.end();
  }
  owner = await makeUser(t, "Owen");
  editor = await makeUser(t, "Pat");
  viewer = await makeUser(t, "Vic");
  guest = await makeUser(t, "Gail");
  outsider = await makeUser(t, "Olga");
  wsId = await makeWorkspace(owner.id, slug, "K-916 bulk");
  await makeWorkspace(owner.id, freeSlug, "K-916 free");
  await makeWorkspace(outsider.id, otherSlug, "K-916 other");
  await addMember(editor.id, wsId, "editor");
  await addMember(viewer.id, wsId, "viewer");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
    await c.query("update app.workspaces set plan = 'firm' where slug = $1", [otherSlug]);
  } finally {
    await c.end();
  }
  await asOwner(async (tx) => {
    acme = await addClient(tx, "Acme Health");
    beta = await addClient(tx, "Beta Water");
  });
  await addMember(guest.id, wsId, "guest", acme);
  await inWorkspace(outsider.id, otherSlug, async (tx) => {
    foreignClient = await addClient(tx, "Foreign Co");
    const list = await createList(tx, "Theirs", null);
    await addBills(tx, list, core.jurisdictionId, "HB 1");
    foreignItem = (await tx.client.query<{ id: string }>("select id from app.watchlist_items where watchlist_id = $1", [list])).rows[0]!.id;
  });
  setLiveSender(async (workspaceId, envelope) => {
    sent.push({ workspaceId, envelope });
  });
});

beforeEach(() => {
  sent.length = 0;
});

afterAll(async () => {
  setLiveSender(null);
  await cleanup(t);
});

describe("which items a bulk action takes", () => {
  it("refuses the whole selection when one id is another workspace's, another list's, or made up", async () => {
    const list = await listWith("Scope", null, ["HB 1", "HB 2"]);
    const elsewhere = await listWith("Elsewhere", null, ["HB 3"]);
    for (const stray of [foreignItem, elsewhere.items[0]!, "0190a4b2-0000-7000-8000-000000000009", "not-an-id"]) {
      const r = await run(list.id, { op: "assign", assignee: "me", itemId: [...list.items, stray] });
      expect(r).toMatchObject({ ok: false });
      expect(await assignees(list.id)).toEqual([null, null]);
    }
    // The outsider cannot name this workspace's list from their own, nor act in this one.
    session.userId = outsider.id;
    expect(
      await bulkListAction(otherSlug, list.id, {}, form({ op: "assign", assignee: "me", itemId: list.items })),
    ).toMatchObject({ ok: false });
    expect(await run(list.id, { op: "assign", assignee: "me", itemId: list.items }, outsider.id)).toMatchObject({ ok: false });
    // The outsider's own item, named from their workspace on this workspace's list, is refused too.
    session.userId = outsider.id;
    expect(await bulkListAction(otherSlug, list.id, {}, form({ op: "seen", itemId: [foreignItem] }))).toMatchObject({ ok: false });
    expect(sent).toEqual([]);
  });

  it("refuses viewers and client guests, and an empty or unknown action", async () => {
    const list = await listWith("Roles", acme, ["HB 1"]);
    for (const who of [viewer.id, guest.id]) {
      for (const op of ["assign", "position", "copy", "seen", "remove-confirmed"]) {
        const r = await run(list.id, { op, assignee: "me", grade: "support", holder: acme, itemId: list.items }, who);
        expect(r).toMatchObject({ ok: false });
      }
    }
    expect(await assignees(list.id)).toEqual([null]);
    expect(await run(list.id, { op: "assign", assignee: "me" })).toEqual({ ok: false, message: "Select at least one bill." });
    expect(await run(list.id, { op: "explode", itemId: list.items })).toEqual({ ok: false, message: "Choose an action." });
  });
});

describe("Assign owner", () => {
  it("assigns to me, to a teammate who can edit, and clears, with an audit row each", async () => {
    const list = await listWith("Owners", null, ["HB 1", "HB 2"]);
    expect(await run(list.id, { op: "assign", assignee: "me", itemId: list.items })).toEqual({
      ok: true,
      message: "Owner set on 2 bills",
      undo: undoOf(slug),
    });
    expect(await assignees(list.id)).toEqual([owner.id, owner.id]);
    expect(await run(list.id, { op: "assign", assignee: editor.id, itemId: [list.items[0]!] })).toMatchObject({ ok: true });
    expect(await run(list.id, { op: "assign", assignee: editor.id, itemId: [list.items[0]!] })).toEqual({
      ok: true,
      message: "No change to the owners",
    });
    expect(await run(list.id, { op: "assign", assignee: "none", itemId: [list.items[1]!] })).toEqual({
      ok: true,
      message: "Owner cleared on 1 bill",
      undo: undoOf(slug),
    });
    const rows = await asOwner((tx) => billRows(tx, { watchlistId: list.id }));
    expect(Object.fromEntries(rows.map((r) => [r.identifier, r.assigneeId]))).toEqual({ "HB 1": editor.id, "HB 2": null });
    const audit = await asOwner(async (tx) =>
      (await tx.client.query("select 1 from app.audit_log where workspace_id = $1 and action = 'item.assigned' and target_id = any($2::text[])", [
        tx.ws.id,
        list.items,
      ])).rowCount,
    );
    expect(audit).toBe(4);
  });

  it("refuses an owner who is a viewer, a guest, or another workspace's member", async () => {
    const list = await listWith("Bad owners", null, ["HB 1"]);
    for (const who of [viewer.id, guest.id, outsider.id, "0190a4b2-0000-7000-8000-000000000009"]) {
      expect(await run(list.id, { op: "assign", assignee: who, itemId: list.items })).toEqual({
        ok: false,
        message: "Choose a member of this workspace who can edit bills.",
      });
    }
    expect(await assignees(list.id)).toEqual([null]);
  });
});

describe("Set position", () => {
  it("needs the holder named when the workspace has clients, and only one of its own clients", async () => {
    const list = await listWith("Holders", null, ["HB 2"]);
    expect(await run(list.id, { op: "position", grade: "support", itemId: list.items })).toEqual({
      ok: false,
      message: "Choose who holds the position: the workspace or one client.",
    });
    expect(await run(list.id, { op: "position", grade: "support", holder: foreignClient, itemId: list.items })).toEqual({
      ok: false,
      message: "Choose the workspace or one of its current clients.",
    });
    expect(await run(list.id, { op: "position", grade: "loud", holder: "workspace", itemId: list.items })).toEqual({
      ok: false,
      message: "Choose a position.",
    });
    expect(await asOwner((tx) => billPositions(tx, bills[1]!.id))).toSatisfy((ps: { setAt: string | null }[]) =>
      ps.every((p) => p.setAt === null),
    );
  });

  it("sets one holder's grade and keeps each position's reason, tags, and notes", async () => {
    const list = await listWith("Grades", null, ["HB 2", "HB 3"]);
    await asOwner((tx) =>
      setPosition(tx, bills[1]!.id, beta, readFields({ grade: "oppose", reason: "Costs", tags: "water, rates", notes: "Call Tuesday" })!),
    );
    const r = await run(list.id, { op: "position", grade: "support_if_amended", holder: beta, itemId: list.items });
    expect(r).toEqual({
      ok: true,
      message: "Position set to support if amended on 2 bills",
      undo: undoOf(slug),
    });
    const hb2 = (await asOwner((tx) => billPositions(tx, bills[1]!.id))).find((p) => p.clientId === beta)!;
    expect([hb2.grade, hb2.reason, hb2.tags, hb2.notes]).toEqual(["support_if_amended", "Costs", ["water", "rates"], "Call Tuesday"]);
    // The workspace's own position is untouched, and the notice goes to Beta's audience only.
    expect((await asOwner((tx) => billPositions(tx, bills[1]!.id))).find((p) => p.clientId === null)?.setAt ?? null).toBeNull();
    expect(sent.map((s) => [s.envelope.kind, s.envelope.audience])).toEqual([["position", { to: "client", client: beta }]]);
    expect([...sent[0]!.envelope.ids].sort()).toEqual([bills[1]!.id, bills[2]!.id].sort());
    // "workspace" names the workspace's own position.
    expect(await run(list.id, { op: "position", grade: "neutral", holder: "workspace", itemId: [list.items[0]!] })).toMatchObject({ ok: true });
    expect(sent.at(-1)!.envelope.audience).toEqual({ to: "members" });
  });
});

describe("Add to list", () => {
  it("adds to another list for that list's client and tells that client's audience", async () => {
    const from = await listWith("Copy from", null, ["HB 1", "HB 2"]);
    const to = await listWith("Copy to", acme, ["HB 1"]);
    expect(await run(from.id, { op: "copy", toList: to.id, itemId: from.items })).toEqual({
      ok: true,
      message: "1 bill added to the list; 1 was already there",
      undo: undoOf(slug),
    });
    const rows = await asOwner((tx) => billRows(tx, { watchlistId: to.id }));
    expect(rows.map((r) => [r.identifier, r.clientName]).sort()).toEqual([
      ["HB 1", "Acme Health"],
      ["HB 2", "Acme Health"],
    ]);
    expect(sent.map((s) => s.envelope.audience)).toEqual([{ to: "client", client: acme }]);
    expect(sent[0]!.envelope.ids[0]).toBe(to.id);
    // Another workspace's list, or this one, is refused.
    session.userId = owner.id;
    expect(await run(from.id, { op: "copy", toList: from.id, itemId: from.items })).toMatchObject({ ok: false });
    const theirs = await inWorkspace(outsider.id, otherSlug, (tx) => createList(tx, "Their target", null));
    expect(await run(from.id, { op: "copy", toList: theirs, itemId: from.items })).toEqual({
      ok: false,
      message: "Choose one of this workspace's lists.",
    });
    expect((await inWorkspace(outsider.id, otherSlug, (tx) => billRows(tx, { watchlistId: theirs }))).length).toBe(0);
  });

  it("keeps to the Free plan's bill limit: a copy adds items, never a 26th bill", async () => {
    const asFree = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, freeSlug, fn);
    const first = await asFree((tx) => createList(tx, "Free one", null));
    const second = await asFree((tx) => createList(tx, "Free two", null));
    // 25 bills on the first list: the Free plan's limit. A new bill on the second is refused.
    await asFree((tx) => addBills(tx, first, core.jurisdictionId, bills.slice(3, 28).map((b) => b.identifier).join(", ")));
    expect((await asFree((tx) => addBills(tx, second, core.jurisdictionId, "HB 1"))).overLimit).toEqual(["HB 1"]);
    const tracked = async () =>
      asFree(async (tx) => (await tx.client.query<{ n: number }>(
        "select count(distinct bill_id)::int as n from app.watchlist_items where workspace_id = $1",
        [tx.ws.id],
      )).rows[0]!.n);
    expect(await tracked()).toBe(25);
    // Copying bills the workspace already tracks passes the limit check inside the transaction.
    const pick = (await asFree((tx) => billRows(tx, { watchlistId: first }))).slice(0, 3).map((r) => r.itemId);
    session.userId = owner.id;
    expect(await bulkListAction(freeSlug, first, {}, form({ op: "copy", toList: second, itemId: pick }))).toEqual({
      ok: true,
      message: "3 bills added to the list",
      undo: undoOf(freeSlug),
    });
    expect([await itemCount2(asFree, second), await tracked()]).toEqual([3, 25]);
  });
});

async function itemCount2(as: <T>(fn: (tx: WorkspaceTx) => Promise<T>) => Promise<T>, listId: string): Promise<number> {
  return (await as((tx) => billRows(tx, { watchlistId: listId }))).length;
}

describe("Remove from list", () => {
  it("holds a selection with last-list bills until the exact count is confirmed", async () => {
    // HB 2 is also on another list; HB 101 is only here and holds two positions.
    const list = await listWith("Remove", null, ["HB 2", "HB 101"]);
    const keep = await listWith("Keeps HB 2", null, ["HB 2"]);
    await asOwner((tx) => setPosition(tx, bills[3]!.id, null, readFields({ grade: "oppose" })!));
    await asOwner((tx) => setPosition(tx, bills[3]!.id, acme, readFields({ grade: "support" })!));
    const line = "1 selected bill is on its last list, so removing it deletes 2 positions.";
    session.userId = owner.id;
    expect(await bulkRemovalImpactAction(slug, list.id, list.items)).toEqual({ detail: line, fields: { dropPositions: "2" } });
    // Only HB 2 selected: not its last list, so it needs no count.
    expect(await bulkRemovalImpactAction(slug, list.id, [list.items[0]!])).toEqual({ detail: null, fields: { dropPositions: "0" } });

    for (const drop of [undefined, "1", "all", "0"]) {
      const r = await run(list.id, { op: "remove-confirmed", itemId: list.items, ...(drop === undefined ? {} : { dropPositions: drop }) });
      expect(r).toEqual({ ok: false, message: `Nothing was removed. ${line} Remove them again and confirm 2 to delete them.` });
    }
    expect(await itemCount(list.id)).toBe(2);
    // The scripted first step never removes: it must be confirmed.
    expect(await run(list.id, { op: "remove", itemId: list.items })).toEqual({ ok: false, message: "Confirm the removal first." });

    expect(await run(list.id, { op: "remove-confirmed", itemId: list.items, dropPositions: "2" })).toEqual({
      ok: true,
      message: "Removed 2 bills from the list.",
      undo: { slug, token: expect.stringMatching(/^[0-9a-f-]{36}$/) },
    });
    expect(await itemCount(list.id)).toBe(0);
    expect(await asOwner((tx) => billItems(tx, bills[3]!.id))).toEqual([]);
    expect(
      await asOwner(async (tx) => (await tx.client.query("select 1 from app.positions where workspace_id = $1 and bill_id = $2", [tx.ws.id, bills[3]!.id])).rowCount),
    ).toBe(0);
    expect(await itemCount(keep.id)).toBe(1);
  });

  it("without scripts, lands on a confirm step that names the bills, and keeps the filters", async () => {
    const list = await listWith("No script", null, ["HB 102"]);
    await asOwner((tx) => setPosition(tx, bills[4]!.id, null, readFields({ grade: "support" })!));
    const r = (await run(list.id, { op: "remove", itemId: list.items }, owner.id, false)) as { redirect: string };
    const url = new URL(r.redirect, "http://x");
    expect(url.pathname).toBe(`/w/${slug}/lists/${list.id}`);
    expect(Object.fromEntries(url.searchParams)).toEqual({ view: "table", q: "HB", remove: list.items[0]! });
    expect(await itemCount(list.id)).toBe(1);
    const step = await asOwner((tx) => removalStep(tx, list.id, url.searchParams.get("remove")!.split(".")));
    expect(step).toEqual({
      items: [{ itemId: list.items[0], billId: bills[4]!.id, clientId: null, identifier: "HB 102" }],
      impact: { lastList: 1, positions: 1 },
    });
    // A forged id in the address shows no step.
    expect(await asOwner((tx) => removalStep(tx, list.id, [foreignItem]))).toBeNull();
    const done = (await run(list.id, { op: "remove-confirmed", itemId: list.items, dropPositions: "1" }, owner.id, false)) as {
      redirect: string;
    };
    expect(done.redirect).toBe(`/w/${slug}/lists/${list.id}?view=table&q=HB&done=Removed+1+bill+from+the+list.`);
    expect(await itemCount(list.id)).toBe(0);
  });
});

describe("two editors at once", () => {
  it("removes one bill from two lists in turn, without a deadlock, and the second counts again", async () => {
    const one = await listWith("Race one", null, ["HB 161", "HB 162"]);
    const two = await listWith("Race two", null, ["HB 162", "HB 161"]);
    await asOwner((tx) => setPosition(tx, bills[63]!.id, null, readFields({ grade: "support" })!));
    let second: ReturnType<typeof run> | undefined;
    const removed = await asOwner(async (tx) => {
      const items = await listItemsFor(tx, one.id, one.items);
      second = run(two.id, { op: "remove-confirmed", itemId: two.items, dropPositions: "0" }, editor.id);
      await someoneWaitsOn(await pidOf(tx));
      return removeBulk(tx, items, "0");
    });
    expect(removed).toBe(2);
    // The bills are now on their last list, so the count the second editor was shown is out of date.
    expect(await second).toEqual({
      ok: false,
      message:
        "Nothing was removed. 2 selected bills are on their last list, so removing them deletes 1 position. Remove them again and confirm 1 to delete them.",
    });
    expect([await itemCount(one.id), await itemCount(two.id)]).toEqual([0, 2]);
  });

  it("keeps the reason and notes another editor saves while a bulk position from another list waits", async () => {
    // The first list's item is the one setPosition locks; the bulk action selects the second's.
    await listWith("Edit here", null, ["HB 163"]);
    const there = await listWith("Bulk there", null, ["HB 163"]);
    const bill = bills[65]!.id;
    const save = (tx: WorkspaceTx, reason: string, notes: string) =>
      setPosition(tx, bill, null, readFields({ grade: "oppose", reason, notes, tags: "new" })!);
    await asOwner((tx) => save(tx, "Old reason", "Old notes"));
    let bulk: ReturnType<typeof run> | undefined;
    await asOwner(async (tx) => {
      expect(await save(tx, "New reason", "New notes")).toBe("saved");
      bulk = run(there.id, { op: "position", grade: "support", holder: "workspace", itemId: there.items }, editor.id);
      await someoneWaitsOn(await pidOf(tx));
    });
    expect(await bulk).toMatchObject({ ok: true });
    const [p] = await asOwner((tx) => billPositions(tx, bill));
    expect([p!.grade, p!.reason, p!.notes]).toEqual(["support", "New reason", "New notes"]);
  });
});

describe("the Add to list menu", () => {
  it("tells apart two clients' lists of the same name, and the workspace's own", async () => {
    const from = await listWith("Menu from", null, ["HB 1"]);
    const [forAcme, forBeta, own] = await asOwner(async (tx) => [
      await createList(tx, "Priority bills", acme),
      await createList(tx, "Priority bills", beta),
      await createList(tx, "Priority bills", null),
    ]);
    const labels = new Map(listOptions(await asOwner((tx) => otherLists(tx, from.id)), "K-916 bulk").map((o) => [o.value, o.label]));
    expect(labels.get(forAcme!)).toBe("Priority bills, for Acme Health");
    expect(labels.get(forBeta!)).toBe("Priority bills, for Beta Water");
    expect(labels.get(own!)).toBe("Priority bills, for K-916 bulk (the workspace)");
    expect(labels.has(from.id)).toBe(false);
    // With no client lists there is one holder, so the names stand alone.
    expect(listOptions([{ id: "x", name: "Water", clientName: null }], "Solo")).toEqual([{ value: "x", label: "Water" }]);
  });
});

describe("Mark selected as seen", () => {
  it("marks each bill seen for this user only and tells only their tabs", async () => {
    const list = await listWith("Seen", null, ["HB 1", "HB 2"]);
    expect(await run(list.id, { op: "seen", itemId: list.items })).toEqual({ ok: true, message: "Marked 2 bills as seen" });
    const marks = await asOwner(async (tx) =>
      (await tx.client.query<{ user_id: string }>(
        "select user_id from app.seen_marks where workspace_id = $1 and kind = 'bill' and target_id = any($2::uuid[])",
        [tx.ws.id, [bills[0]!.id, bills[1]!.id]],
      )).rows.map((r) => r.user_id),
    );
    expect(marks).toEqual([owner.id, owner.id]);
    expect(sent.map((s) => [s.envelope.kind, s.envelope.audience])).toEqual([["seen", { to: "self", user: owner.id }]]);
  });
});

describe("live notices for a large selection", () => {
  it("sends runs of at most 50 ids per audience, every id once, and the list first on a removal", async () => {
    const numbers = bills.slice(3, 63).map((b) => b.identifier);
    expect(numbers).toHaveLength(60);
    const list = await listWith("Sixty", acme, numbers);
    expect(await run(list.id, { op: "assign", assignee: "me", itemId: list.items })).toEqual({
      ok: true,
      message: "Owner set on 60 bills",
      undo: undoOf(slug),
    });
    expect(sent.every((s) => s.workspaceId === wsId && s.envelope.kind === "track")).toBe(true);
    expect(sent.map((s) => s.envelope.ids.length)).toEqual([50, 10]);
    expect(sent.every((s) => JSON.stringify(s.envelope.audience) === JSON.stringify({ to: "client", client: acme }))).toBe(true);
    expect(sent.flatMap((s) => s.envelope.ids).sort()).toEqual([...list.items].sort());

    sent.length = 0;
    expect(await run(list.id, { op: "position", grade: "support", holder: acme, itemId: list.items })).toMatchObject({ ok: true });
    expect(sent.map((s) => s.envelope.ids.length)).toEqual([50, 10]);
    expect(new Set(sent.flatMap((s) => s.envelope.ids)).size).toBe(60);

    sent.length = 0;
    expect(await run(list.id, { op: "remove-confirmed", itemId: list.items, dropPositions: "60" })).toMatchObject({ ok: true });
    expect(sent.map((s) => s.envelope.ids.length)).toEqual([50, 12]);
    expect(sent.every((s) => s.envelope.ids[0] === list.id)).toBe(true);
    expect(sent.flatMap((s) => s.envelope.ids.slice(1)).sort()).toEqual([...list.items].sort());
  });

  it("refuses more than one page of items at once", async () => {
    const list = await listWith("Too many", null, ["HB 1"]);
    const many = Array.from({ length: 101 }, (_, i) => `0190a4b2-0000-7000-8000-${String(i).padStart(12, "0")}`);
    expect(await run(list.id, { op: "seen", itemId: many })).toEqual({ ok: false, message: "Select up to 100 bills at a time." });
  });
});
