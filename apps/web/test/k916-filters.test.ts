// K-916 (plan T3 and T11, decision 0817): server-authoritative folder filters and the bounded
// table read, against the database.
// - Find (bill number or title words), Position, Owner (me, unassigned, a member), Review, and
//   Client run in SQL before paging: the count is the filtered count, and page 2 is the second
//   filtered page, not a filtered slice of page 2.
// - A page past the end shows the last page; the table reads at most one page of full rows.
// - Filters never reach across workspaces or past a client guest's own client.
// - The query parser drops anything malformed, and LIKE wildcards in Find are taken literally.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { billPage, billRows, folderFacets } from "@/lib/data/bills";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { readFields, setPosition } from "@/lib/data/positions";
import { billFilter, filterParams, folderParams, folderQuery, isFiltered, parseFilters } from "@/lib/folderView";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k916f-${t}`;
const other = `k916g-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let guest: { id: string };
let outsider: { id: string };
let wsId: string;
let acme: string;
let beta: string;
let firmList: string;
let acmeList: string;
let betaList: string;

const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);
const ids = (rows: { identifier: string }[]) => rows.map((r) => r.identifier).sort();

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Owen");
  editor = await makeUser(t, "Pat");
  guest = await makeUser(t, "Gail");
  outsider = await makeUser(t, "Olga");
  wsId = await makeWorkspace(owner.id, slug, "K-916 firm");
  await makeWorkspace(outsider.id, other, "K-916 other");
  await addMember(editor.id, wsId, "editor");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
  } finally {
    await c.end();
  }
  await asOwner(async (tx) => {
    acme = await addClient(tx, "Acme Health");
    beta = await addClient(tx, "Beta Water");
    firmList = await createList(tx, "Firm", null);
    acmeList = await createList(tx, "Acme", acme);
    betaList = await createList(tx, "Beta", beta);
    await addBills(tx, firmList, core.jurisdictionId, "HB 1, HB 2, HB 3");
    await addBills(tx, acmeList, core.jurisdictionId, "HB 1, HB 2");
    await addBills(tx, betaList, core.jurisdictionId, "HB 3");
    // The workspace supports HB 1 and opposes HB 2; Acme holds a conditional grade on HB 2.
    await setPosition(tx, core.bills[0]!.id, null, readFields({ grade: "support" })!);
    await setPosition(tx, core.bills[1]!.id, null, readFields({ grade: "oppose" })!);
    await setPosition(tx, core.bills[1]!.id, acme, readFields({ grade: "support_if_amended", condition: "Fix sec. 2" })!);
    // HB 1 on the firm list is the editor's; HB 3 on the firm list is the owner's.
    await tx.client.query(
      `update app.watchlist_items set assignee_id = case bill_id when $3::uuid then $4::uuid else $5::uuid end
        where workspace_id = $1 and watchlist_id = $2 and bill_id = any(array[$3, $6]::uuid[])`,
      [tx.ws.id, firmList, core.bills[0]!.id, editor.id, owner.id, core.bills[2]!.id],
    );
  });
  await addMember(guest.id, wsId, "guest", acme);
  // A newer version of HB 1 makes the workspace's support on it due for review.
  const a = await admin();
  try {
    await a.query(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'v2', 'Substitute', 2, 'https://example.test/hb1-s.pdf')`,
      [core.bills[0]!.id],
    );
  } finally {
    await a.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

describe("the folder filters in SQL", () => {
  it("finds a bill by its number with or without spaces, or by title words, in any case", async () => {
    for (const q of ["HB 2", "hb2", "h.b. 2", "water"]) {
      const rows = await asOwner((tx) => billRows(tx, { watchlistId: firmList, where: { q } }));
      expect(ids(rows)).toEqual(["HB 2"]);
    }
    // LIKE's own wildcards are literal: "%" and "_" match nothing here.
    for (const q of ["%", "_", "HB_2"]) {
      expect(await asOwner((tx) => billRows(tx, { watchlistId: firmList, where: { q } }))).toEqual([]);
    }
  });

  it("filters by the position the row's holder has, including none set", async () => {
    const firm = (pos: NonNullable<ReturnType<typeof parseFilters>["pos"]>) =>
      asOwner(async (tx) => ids(await billRows(tx, { watchlistId: firmList, where: { pos } })));
    expect(await firm("support")).toEqual(["HB 1"]);
    expect(await firm("oppose")).toEqual(["HB 2"]);
    expect(await firm("unset")).toEqual(["HB 3"]);
    expect(await firm("conditional")).toEqual([]);
    // On Acme's list the holder is Acme: its conditional grade, and HB 1 with none set.
    expect(ids(await asOwner((tx) => billRows(tx, { watchlistId: acmeList, where: { pos: "conditional" } })))).toEqual(["HB 2"]);
    expect(ids(await asOwner((tx) => billRows(tx, { watchlistId: acmeList, where: { pos: "unset" } })))).toEqual(["HB 1"]);
  });

  it("filters by owner: mine, unassigned, or one member's, as each user sees it", async () => {
    const mine = await asOwner((tx) => billRows(tx, { watchlistId: firmList, where: { assignee: "me" } }));
    expect(ids(mine)).toEqual(["HB 3"]);
    expect(mine[0]!.assigneeId).toBe(owner.id);
    expect(mine[0]!.assigneeName).toBe(`Owen ${t}`);
    const theirs = await inWorkspace(editor.id, slug, (tx) => billRows(tx, { watchlistId: firmList, where: { assignee: "me" } }));
    expect(ids(theirs)).toEqual(["HB 1"]);
    expect(ids(await asOwner((tx) => billRows(tx, { watchlistId: firmList, where: { assignee: editor.id } })))).toEqual(["HB 1"]);
    expect(ids(await asOwner((tx) => billRows(tx, { watchlistId: firmList, where: { assignee: "unassigned" } })))).toEqual(["HB 2"]);
    // All tracked bills keeps the item the filter matched as the bill's row.
    const all = await asOwner((tx) => billRows(tx, { where: { assignee: "me" } }));
    expect(all.map((r) => [r.identifier, r.watchlistId])).toEqual([["HB 3", firmList]]);
  });

  it("filters to positions due for review, and to one client's items", async () => {
    expect(ids(await asOwner((tx) => billRows(tx, { watchlistId: firmList, where: { review: "due" } })))).toEqual(["HB 1"]);
    expect(ids(await asOwner((tx) => billRows(tx, { where: { client: beta } })))).toEqual(["HB 3"]);
    expect(ids(await asOwner((tx) => billRows(tx, { where: { client: acme } })))).toEqual(["HB 1", "HB 2"]);
  });

  it("filters before paging: the count is the filtered count and each page holds the next filtered rows", async () => {
    // Number order, two rows a page, Find matching every title.
    const scope = { watchlistId: firmList };
    const p1 = await asOwner((tx) => billPage(tx, scope, { q: "concerning" }, "number", 1, 2));
    expect([p1.total, p1.page, p1.pages, p1.first, p1.last]).toEqual([3, 1, 2, 1, 2]);
    expect(p1.rows.map((r) => r.identifier)).toEqual(["HB 1", "HB 2"]);
    const p2 = await asOwner((tx) => billPage(tx, scope, { q: "concerning" }, "number", 2, 2));
    expect(p2.rows.map((r) => r.identifier)).toEqual(["HB 3"]);
    expect([p2.first, p2.last]).toEqual([3, 3]);
    // A filter that keeps two rows, one a page: page 2 is the second match, not page 2 filtered.
    const f2 = await asOwner((tx) => billPage(tx, scope, { pos: "unset" }, "number", 1, 1));
    expect([f2.total, f2.rows.map((r) => r.identifier)]).toEqual([1, ["HB 3"]]);
    const kept = await asOwner((tx) => billPage(tx, scope, { assignee: "unassigned", q: "HB" }, "number", 1, 1));
    expect([kept.total, kept.rows.map((r) => r.identifier)]).toEqual([1, ["HB 2"]]);
    const two = await asOwner((tx) => billPage(tx, {}, { client: acme }, "number", 2, 1));
    expect([two.total, two.page, two.rows.map((r) => r.identifier)]).toEqual([2, 2, ["HB 2"]]);
    // A page past the end shows the last page; nothing matched shows page 1 of 1, empty.
    const past = await asOwner((tx) => billPage(tx, scope, {}, "number", 99, 2));
    expect([past.page, past.rows.map((r) => r.identifier)]).toEqual([2, ["HB 3"]]);
    const none = await asOwner((tx) => billPage(tx, scope, { q: "no such bill" }, "latest", 3));
    expect(none).toEqual({ rows: [], total: 0, page: 1, pages: 1, first: 0, last: 0 });
  });

  it("sorts a page in SQL by stage, then number", async () => {
    const a = await admin();
    try {
      await a.query("update core.bills set stage = 'enacted' where id = $1", [core.bills[2]!.id]);
      const page = await asOwner((tx) => billPage(tx, { watchlistId: firmList }, {}, "stage", 1));
      expect(page.rows.map((r) => r.identifier)).toEqual(["HB 3", "HB 1", "HB 2"]);
    } finally {
      await a.query("update core.bills set stage = 'passed_origin' where id = $1", [core.bills[2]!.id]);
      await a.end();
    }
  });

  it("counts the folder, its bills, and its chambers in one light read", async () => {
    const f = await asOwner((tx) => folderFacets(tx, { watchlistId: acmeList }));
    expect(f.total).toBe(2);
    expect([...f.billIds].sort()).toEqual([core.bills[0]!.id, core.bills[1]!.id].sort());
    expect(f.jurisdictionIds).toEqual([core.jurisdictionId, core.jurisdictionId]);
    expect(f.chambers).toEqual([{ chamberKind: "lower", chamberName: "House of Representatives" }]);
    expect((await asOwner((tx) => folderFacets(tx, {}))).total).toBe(3);
  });
});

describe("filter isolation", () => {
  it("never reaches another workspace's items, however the filter is set", async () => {
    // The outsider's workspace tracks nothing; another workspace's client and member ids find nothing.
    for (const where of [{}, { client: acme }, { assignee: owner.id }, { q: "HB 1" }]) {
      const page = await inWorkspace(outsider.id, other, (tx) => billPage(tx, {}, where, "latest", 1));
      expect(page.total).toBe(0);
      expect(await inWorkspace(outsider.id, other, (tx) => billRows(tx, { where }))).toEqual([]);
    }
    // Naming the first workspace's list from the second still reads nothing.
    expect((await inWorkspace(outsider.id, other, (tx) => billPage(tx, { watchlistId: firmList }, {}, "latest", 1))).total).toBe(0);
  });

  it("keeps a client guest to their client's items even when the filter names another client", async () => {
    const asGuest = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(guest.id, slug, fn);
    expect((await asGuest((tx) => billPage(tx, {}, {}, "number", 1))).rows.map((r) => r.identifier)).toEqual(["HB 1", "HB 2"]);
    expect((await asGuest((tx) => billPage(tx, {}, { client: beta }, "number", 1))).total).toBe(0);
    expect((await asGuest((tx) => billPage(tx, { watchlistId: firmList }, {}, "number", 1))).total).toBe(0);
    expect(await asGuest((tx) => folderFacets(tx, {}))).toMatchObject({ total: 2 });
  });
});

describe("the filters in the address", () => {
  const user = "0190a4b2-0000-7000-8000-000000000001";

  it("reads each filter and drops anything malformed", () => {
    expect(parseFilters({ q: "  HB   1427 ", pos: "support", assignee: "me", review: "due", client: user.toUpperCase() })).toEqual({
      q: "HB 1427",
      pos: "support",
      assignee: "me",
      review: "due",
      client: user,
    });
    expect(parseFilters({ q: "", pos: "strong", assignee: "<x>", review: "yes", client: "acme" })).toEqual({});
    expect(parseFilters({ q: "x".repeat(300) }).q).toHaveLength(100);
    expect(parseFilters({ assignee: ["unassigned", "me"] })).toEqual({ assignee: "unassigned" });
  });

  it("keeps the filters in the folder's links next to its view and menus", () => {
    const q = folderQuery({ view: "board", sort: "stage", q: "water", assignee: user, review: "due" }, "table");
    expect(isFiltered(q)).toBe(true);
    expect(folderParams(q, "table")).toEqual({ view: "board", sort: "stage", q: "water", assignee: user, review: "due" });
    expect(filterParams(q)).toEqual({ q: "water", assignee: user, review: "due" });
    expect(billFilter({ ...q, chamber: "upper" })).toEqual({ chamber: "upper", q: "water", assignee: user, review: "due" });
    expect(isFiltered(folderQuery({ view: "table" }, "table"))).toBe(false);
  });
});
