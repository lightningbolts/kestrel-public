// K-940 item 1 (decision 0841): saved views. Pure cleaning of what is stored, then the database:
// private until shared, who may share, rename and delete, workspace isolation, client guests, and
// a pooled connection that never carries one user's rows to the next.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { createList } from "@/lib/data/lists";
import { changeView, deleteView, listViews, saveView, ViewRefused } from "@/lib/data/savedViews";
import { cleanViewName, cleanViewQuery, fieldsOf, sameView, viewHref } from "@/lib/savedViews";
import { addMember, cleanup, makeUser, makeWorkspace, tag, webClient } from "./fixtures";
import { addClient } from "@/lib/data/members";
import { readFileSync } from "node:fs";
import { join } from "node:path";
const src = (...p: string[]) => readFileSync(join(__dirname, "..", ...p), "utf8");

describe("what a saved view stores", () => {
  it("keeps only filters the list page accepts", () => {
    const q = cleanViewQuery("list", { q: " hb  2 ", pos: "support", assignee: "me", review: "due", view: "board", sort: "stage", page: "4", done: "x", remove: "a.b", pos2: "x", chamber: "lower", density: "compact" });
    expect(Object.fromEntries(new URLSearchParams(q))).toEqual({ view: "board", q: "hb 2", pos: "support", assignee: "me", review: "due", chamber: "lower", sort: "stage", density: "compact" });
  });
  it("drops malformed values and never keeps page, done, or error", () => {
    expect(cleanViewQuery("list", { pos: "everything", assignee: "not-an-id", client: "zzz", view: "../x", page: "2", error: "boom" })).toBe("");
  });
  it("keeps the bills index's own folder filters and drops visit-only fields", () => {
    const q = cleanViewQuery("bills", {
      q: " water ",
      pos: "support",
      assignee: "me",
      review: "due",
      view: "board",
      chamber: "lower",
      sort: "stage",
      density: "compact",
      client: "not-an-id",
      state: "wa",
      page: "3",
      before: "abc",
      evil: "1",
    });
    expect(Object.fromEntries(new URLSearchParams(q))).toEqual({
      view: "board",
      q: "water",
      pos: "support",
      assignee: "me",
      review: "due",
      chamber: "lower",
      sort: "stage",
      density: "compact",
    });
  });
  it("draws the same saved views fold on a bill list and on the bills index", () => {
    const counter = expect(src("app", "w", "[ws]", "(home)", "page.tsx"));
    counter.toContain("<SavedViews");
    counter.toContain('saveViewAction.bind(null, ws.slug, "bills", null');
    expect(src("app", "w", "[ws]", "lists", "[id]", "page.tsx")).toContain("<SavedViews");
  });
  it("reads the saved views inside each page's own transaction, not a separate round trip", () => {
    const home = src("app", "w", "[ws]", "(home)", "page.tsx");
    expect(home).not.toMatch(/await\s+listViews\(/);
    expect(home).toMatch(/Promise\.all\(\[[\s\S]*?listViews\(tx,/);
    // The list page's reads go together on its one pipelined connection (decision 0824, K-1078).
    const list = src("app", "w", "[ws]", "lists", "[id]", "page.tsx");
    expect(list).not.toContain("Promise.all");
    expect(list).toMatch(/loadWorkspace\(slug, [\s\S]*?await together\(\[[\s\S]*?listViews\(tx, "list", id\)[\s\S]*?\}, \{ pipeline: true \}\)\]\);\s*if \(!list\) notFound\(\)/);
  });
  it("cleans names and reopens as a plain link", () => {
    expect(cleanViewName("  My\n  bills  ")).toBe("My bills");
    expect(cleanViewName("   ")).toBeNull();
    expect(cleanViewName("x".repeat(90))).toHaveLength(60);
    expect(viewHref("/w/a/lists/1", "pos=support")).toBe("/w/a/lists/1?pos=support");
    expect(viewHref("/w/a/lists/1", "")).toBe("/w/a/lists/1");
    expect(sameView("a=1&b=2", "b=2&a=1")).toBe(true);
    expect(fieldsOf("pos=oppose&pos=support")).toEqual({ pos: "oppose" });
  });
});

const t = tag();
const slug = `k940v-${t}`;
const otherSlug = `k940w-${t}`;
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let guest: { id: string };
let outsider: { id: string };
let listId: string;
let wsId: string;
let otherId: string;
let otherList: string;
let shared: Client;

const as = <T>(user: { id: string }, ws: string, fn: Parameters<typeof inWorkspace<T>>[2]) => inWorkspace(user.id, ws, fn);

beforeAll(async () => {
  owner = await makeUser(t, "Owner");
  editor = await makeUser(t, "Editor");
  viewer = await makeUser(t, "Viewer");
  guest = await makeUser(t, "Guest");
  outsider = await makeUser(t, "Outsider");
  wsId = await makeWorkspace(owner.id, slug, "Views firm");
  otherId = await makeWorkspace(outsider.id, otherSlug, "Other firm");
  await addMember(editor.id, wsId, "editor");
  await addMember(viewer.id, wsId, "viewer");
  const client = await as(owner, slug, (tx) => addClient(tx, "Acme"));
  await addMember(guest.id, wsId, "guest", typeof client === "string" ? client : (client as { id: string }).id);
  listId = await as(owner, slug, (tx) => createList(tx, "Housing", null));
  otherList = await as(outsider, otherSlug, (tx) => createList(tx, "Theirs", null));
  shared = await webClient();
});
afterAll(async () => {
  await shared?.end();
  await cleanup(t);
});

describe("saved views in the database", () => {
  it("are private to the maker until shared, and shared ones reach every member but a guest", async () => {
    const mine = await as(editor, slug, (tx) => saveView(tx, { scope: "list", listId, name: "My support", fields: { pos: "support" }, shared: false }));
    expect((await as(owner, slug, (tx) => listViews(tx, "list", listId))).map((v) => v.name)).not.toContain("My support");
    expect((await as(editor, slug, (tx) => listViews(tx, "list", listId))).map((v) => v.name)).toContain("My support");
    expect(await as(editor, slug, (tx) => changeView(tx, mine.id, { shared: true }))).toBe(true);
    for (const u of [owner, viewer]) {
      const seen = await as(u, slug, (tx) => listViews(tx, "list", listId));
      const row = seen.find((v) => v.name === "My support");
      expect(row?.shared).toBe(true);
      expect(row?.mine).toBe(false);
      expect(row?.maker).toBeTruthy();
    }
    // A client guest sees no saved view at all.
    expect(await as(guest, slug, (tx) => listViews(tx, "list", listId))).toEqual([]);
  });

  it("lets a viewer keep a private view but not share one", async () => {
    await as(viewer, slug, (tx) => saveView(tx, { scope: "list", listId, name: "Viewer private", fields: { review: "due" }, shared: false }));
    await expect(as(viewer, slug, (tx) => saveView(tx, { scope: "list", listId, name: "Viewer shared", fields: { review: "due" }, shared: true }))).rejects.toBeInstanceOf(ViewRefused);
  });

  it("refuses a guest, an empty filter, a clash, and a list from another workspace", async () => {
    await expect(as(guest, slug, (tx) => saveView(tx, { scope: "list", listId, name: "Nope", fields: { pos: "support" }, shared: false }))).rejects.toBeInstanceOf(ViewRefused);
    await expect(as(owner, slug, (tx) => saveView(tx, { scope: "list", listId, name: "Empty", fields: {}, shared: false }))).rejects.toThrow(/filter first/);
    await as(owner, slug, (tx) => saveView(tx, { scope: "list", listId, name: "Dup", fields: { pos: "oppose" }, shared: false }));
    await expect(as(owner, slug, (tx) => saveView(tx, { scope: "list", listId, name: "Dup", fields: { pos: "oppose" }, shared: false }))).rejects.toThrow(/already have/);
    await expect(as(owner, slug, (tx) => saveView(tx, { scope: "list", listId: otherList, name: "Cross", fields: { pos: "oppose" }, shared: false }))).rejects.toThrow(/gone or you do not have access/);
  });

  it("lets only the maker or an owner or admin rename and delete", async () => {
    const v = await as(editor, slug, (tx) => saveView(tx, { scope: "list", listId, name: "Editor's", fields: { assignee: "me" }, shared: true }));
    // A viewer sees the shared view but cannot change it.
    expect(await as(viewer, slug, (tx) => changeView(tx, v.id, { name: "Hijack" }))).toBe(false);
    expect(await as(viewer, slug, (tx) => deleteView(tx, v.id))).toBe(false);
    expect(await as(editor, slug, (tx) => changeView(tx, v.id, { name: "Renamed" }))).toBe(true);
    expect((await as(owner, slug, (tx) => listViews(tx, "list", listId))).some((x) => x.name === "Renamed")).toBe(true);
    expect(await as(owner, slug, (tx) => deleteView(tx, v.id))).toBe(true);
    expect((await as(editor, slug, (tx) => listViews(tx, "list", listId))).some((x) => x.id === v.id)).toBe(false);
  });

  it("isolates workspaces, in code and under direct SQL", async () => {
    await as(owner, slug, (tx) => saveView(tx, { scope: "bills", listId: null, name: "Water", fields: { q: "water" }, shared: true }));
    expect(await as(outsider, otherSlug, (tx) => listViews(tx, "bills", null))).toEqual([]);
    const rows = await asUser(outsider.id, async (_db, client) => (await client.query("select id from app.saved_views")).rowCount);
    expect(rows).toBe(0);
    const forged = asUser(outsider.id, async (_db, client) =>
      client.query(
        "insert into app.saved_views (workspace_id, created_by, name, scope, query) values ($1, $2, 'x', 'bills', 'q=a')",
        [wsId, outsider.id],
      ),
    );
    await expect(forged).rejects.toThrow(/row-level security/i);
  });

  it("does not carry one user's views to the next request on a pooled connection", async () => {
    const first = await asUser(owner.id, async (_db, c) => (await c.query<{ name: string }>("select name from app.saved_views")).rows.length, { client: shared });
    expect(first).toBeGreaterThan(0);
    const second = await asUser(outsider.id, async (_db, c) => (await c.query("select id from app.saved_views")).rowCount, { client: shared });
    expect(second).toBe(0);
    const none = await shared.query<{ v: string | null }>("select current_setting('app.user_id', true) as v");
    expect(none.rows[0]!.v ?? "").toBe("");
  });

  it("keeps a view's workspace and maker fixed and points only at a list of its own workspace", async () => {
    const both = await makeUser(t, "Both");
    await addMember(both.id, wsId, "editor");
    await addMember(both.id, otherId, "editor");
    const mine = await as(both, slug, (tx) => saveView(tx, { scope: "bills", listId: null, name: "Mine", fields: { q: "water" }, shared: false }));
    await expect(
      asUser(both.id, (_d, client) => client.query("update app.saved_views set workspace_id = $1 where id = $2", [otherId, mine.id])),
    ).rejects.toThrow(/permission denied|insufficient privilege/i);
    await expect(
      asUser(both.id, (_d, client) => client.query("update app.saved_views set created_by = $1 where id = $2", [outsider.id, mine.id])),
    ).rejects.toThrow(/permission denied|insufficient privilege/i);
    expect(await as(both, slug, (tx) => changeView(tx, mine.id, { name: "Still mine", shared: true }))).toBe(true);
    // Both is a member of both workspaces, so the list is visible; the policy still refuses a cross-workspace link.
    await expect(
      asUser(both.id, (_d, client) =>
        client.query("insert into app.saved_views (workspace_id, created_by, name, scope, list_id, query) values ($1, $2, 'Cross', 'list', $3, 'q=x')", [
          wsId,
          both.id,
          otherList,
        ]),
      ),
    ).rejects.toThrow(/row-level security/i);
  });

  it("goes with its list when the list is deleted", async () => {
    const tmp = await as(owner, slug, (tx) => createList(tx, "Temp", null));
    await as(owner, slug, (tx) => saveView(tx, { scope: "list", listId: tmp, name: "Gone soon", fields: { pos: "support" }, shared: false }));
    const { admin } = await import("./fixtures");
    const c = await admin();
    try {
      await c.query("delete from app.watchlists where id = $1", [tmp]);
      expect((await c.query("select 1 from app.saved_views where list_id = $1", [tmp])).rowCount).toBe(0);
    } finally {
      await c.end();
    }
  });
});
