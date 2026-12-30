// K-949: a bill is tracked when it is on at least one open list. Archiving a list hides its bills
// from every workspace-wide view, while positions survive and Undo/restore brings everything back.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { activity } from "@/lib/data/activity";
import { billItems, billRows, folderFacets } from "@/lib/data/bills";
import { billPage } from "@/lib/data/billPage";
import {
  addBills,
  archiveList,
  clientBillCount,
  createList,
  folderTree,
  removeItem,
  restoreList,
} from "@/lib/data/lists";
import { billPositions, readFields, setPosition } from "@/lib/data/positions";
import { billNews } from "@/lib/data/seen";
import { trackBill, targetsForBill, trackTargetsOn } from "@/lib/data/track";
import { trackOnOnlyList } from "@/lib/data/personal";
import { billRows as insightBillRows } from "@/lib/data/insights";
import { createReport, ReportError } from "@/lib/data/reports";
import { freeLimitPlan } from "@/lib/billing/plans";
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

const { restoreListAction } = await import("@/lib/actions/workspace");

const t = tag();
const slug = `k949a-${t}`;
const freeSlug = `k949f-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let wsId: string;
let freeId: string;
let acme: string;
let archivedList: string;
let openList: string;
let archivedList2: string;
let runId: string;
const extraKeys: string[] = [];
let allBills: { id: string; identifier: string }[] = [];

const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);
const asGuest = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(guest.id, slug, fn);
const asFree = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, freeSlug, fn);

function form(fields: Record<string, string>): FormData {
  const f = new FormData();
  for (const [k, v] of Object.entries(fields)) f.set(k, v);
  f.set("_inplace", "1");
  return f;
}

async function count(sql: string, params: unknown[]): Promise<number> {
  const c = await admin();
  try {
    return (await c.query<{ n: number }>(sql, params)).rows[0]!.n;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  const c = await admin();
  try {
    const sessionRow = await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId]);
    for (let n = 101; n <= 128; n++) {
      await c.query(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', $4, $5, $6, 'introduced', '2027-01-12', '2027-01-12', '\\x00', now())`,
        [core.jurisdictionId, sessionRow.rows[0]!.id, core.lower, n, `HB ${n}`, `Concerning item ${n}`],
      );
    }
    allBills = (
      await c.query<{ id: string; identifier: string }>(
        "select id, identifier from core.bills where jurisdiction_id = $1 order by base_number",
        [core.jurisdictionId],
      )
    ).rows;
    const run = await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
       values ('k949-arch', $1, 'live', 'succeeded', 'test') returning id`,
      [core.jurisdictionId],
    );
    runId = run.rows[0]!.id;
  } finally {
    await c.end();
  }
  owner = await makeUser(t, "Owen");
  guest = await makeUser(t, "Gail");
  wsId = await makeWorkspace(owner.id, slug, "K-949 archive firm");
  freeId = await makeWorkspace(owner.id, freeSlug, "K-949 archive free");
  const a = await admin();
  try {
    await a.query("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
  } finally {
    await a.end();
  }
  await asOwner(async (tx) => {
    const cl = await tx.client.query<{ id: string }>(
      "insert into app.clients (workspace_id, name) values ($1, 'Acme Health') returning id",
      [tx.ws.id],
    );
    acme = cl.rows[0]!.id;
  });
  await addMember(guest.id, wsId, "guest", acme);

  archivedList = await asOwner((tx) => createList(tx, "Archived list", acme));
  await asOwner((tx) => addBills(tx, archivedList, core.jurisdictionId, "HB 1, HB 2"));
  openList = await asOwner((tx) => createList(tx, "Open list", acme));
  await asOwner((tx) => addBills(tx, openList, core.jurisdictionId, "HB 1"));
  // The workspace's own position on HB 2 stays when its only list is archived.
  await asOwner((tx) =>
    setPosition(tx, core.bills[1]!.id, null, readFields({ grade: "support", reason: "Keep after archive" })!),
  );
  // Events on both bills: the activity feed must keep only the open-list bill.
  const e = await admin();
  try {
    const at = new Date(Date.now() + 1000).toISOString();
    for (const [i, billId] of [core.bills[0]!.id, core.bills[1]!.id].entries()) {
      const k = await e.query<{ id: string }>(
        "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id",
        [billId, `k949-arch-${t}-${i}`],
      );
      extraKeys.push(String(k.rows[0]!.id));
      await e.query(
        `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
         values ($1, $2, 'action.added', '2027-02-20', $3::timestamptz, '{"description": "Third reading, passed."}', $4)`,
        [k.rows[0]!.id, billId, at, runId],
      );
    }
  } finally {
    await e.end();
  }

  // Free workspace: a list of 26 bills, archived, so restoring it would pass 25 bills.
  const f = await admin();
  try {
    await f.query("update app.workspaces set plan = 'firm' where id = $1", [freeId]);
  } finally {
    await f.end();
  }
  archivedList2 = await asFree((tx) => createList(tx, "Twenty six", null));
  const numbers = allBills.slice(0, 26).map((b) => b.identifier).join(", ");
  const added = await asFree((tx) => addBills(tx, archivedList2, core.jurisdictionId, numbers));
  expect(added.added).toHaveLength(26);
  await asFree((tx) => archiveList(tx, archivedList2));
  const d = await admin();
  try {
    await d.query("update app.workspaces set plan = 'public' where id = $1", [freeId]);
  } finally {
    await d.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    if (extraKeys.length) await c.query("delete from core.bill_events where event_id = any($1::bigint[])", [extraKeys]);
    await c.query("delete from ingest.runs where adapter = 'k949-arch' and jurisdiction_id = $1", [core.jurisdictionId]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

describe("archived lists are not tracked", () => {
  it("hides an archived list's bills from every workspace-wide read, while a bill also on an open list stays", async () => {
    const out = await asOwner((tx) => archiveList(tx, archivedList));
    expect(out?.id).toBe(archivedList);

    const tree = await asOwner((tx) => folderTree(tx));
    expect(tree.allCount).toBe(1);
    expect(tree.lists.map((l) => l.id)).toEqual([openList]);
    expect(tree.archived.map((l) => l.id)).toEqual([archivedList]);
    expect(tree.clients.find((c) => c.id === acme)?.count).toBe(1);
    expect(await asOwner((tx) => clientBillCount(tx, acme))).toBe(1);

    expect((await asOwner((tx) => billRows(tx))).map((r) => r.identifier)).toEqual(["HB 1"]);
    expect((await asOwner((tx) => billRows(tx, { clientId: acme }))).map((r) => r.identifier)).toEqual(["HB 1"]);
    const facets = await asOwner((tx) => folderFacets(tx, {}));
    expect(facets.total).toBe(1);
    expect(facets.billIds).toEqual([core.bills[0]!.id]);
    expect((await asOwner((tx) => folderFacets(tx, { clientId: acme }))).total).toBe(1);

    const feed = await asOwner((tx) => activity(tx, 100));
    expect(new Set(feed.map((e) => e.billId))).toEqual(new Set([core.bills[0]!.id]));

    // The dashboard's bills behind a figure and the workbook know only the open-list bill.
    expect(await asOwner((tx) => insightBillRows(tx, [core.bills[0]!.id, core.bills[1]!.id]))).toHaveLength(1);

    // The bill page's items and positions read only open lists.
    expect((await asOwner((tx) => billItems(tx, core.bills[1]!.id)))).toEqual([]);
    expect((await asOwner((tx) => billItems(tx, core.bills[0]!.id))).map((i) => i.listName)).toEqual(["Open list"]);
    const archivedOnly = await asOwner((tx) => billPage(tx, core.bills[1]!.id));
    expect(archivedOnly?.items).toEqual([]);
    expect(archivedOnly?.positions).toEqual([]);
    const openBill = await asOwner((tx) => billPage(tx, core.bills[0]!.id));
    expect(openBill?.items.map((i) => i.listName)).toEqual(["Open list"]);

    // The Track menu names no archived list, and the export will not accept one.
    const raw = await asOwner((tx) => trackTargetsOn(tx.client, owner.id, [core.bills[1]!.id]));
    const targets = targetsForBill(raw, core.bills[1]!.id);
    expect(targets.flatMap((w) => w.lists.map((l) => l.id))).toEqual([openList]);
    expect(targets.flatMap((w) => w.lists).find((l) => l.id === openList)?.tracked).toBe(false);
    await expect(
      asOwner((tx) =>
        createReport(tx, {
          name: "Archived export",
          kind: "bill_status",
          format: "csv",
          schedule: "",
          clientId: acme,
          shared: true,
          watchlists: [archivedList],
          positions: [],
        }),
      ),
    ).rejects.toBeInstanceOf(ReportError);

    // Positions survive, and the news floor stops counting the archived-only bill.
    expect(await count("select count(*)::int as n from app.positions where workspace_id = $1 and bill_id = $2", [wsId, core.bills[1]!.id])).toBe(1);
    const news = await asOwner((tx) => billNews(tx));
    expect(news.has(core.bills[1]!.id)).toBe(false);
  });

  it("shows a client guest no archived list and none of its bills", async () => {
    const tree = await asGuest((tx) => folderTree(tx));
    expect(tree.allCount).toBe(1);
    expect(tree.lists.map((l) => l.id)).toEqual([openList]);
    expect(tree.archived).toEqual([]);
    expect((await asGuest((tx) => billRows(tx))).map((r) => r.identifier)).toEqual(["HB 1"]);
    expect((await asGuest((tx) => billRows(tx, { clientId: acme }))).map((r) => r.identifier)).toEqual(["HB 1"]);
    expect((await asGuest((tx) => folderFacets(tx, {}))).total).toBe(1);
    expect(await asGuest((tx) => billPage(tx, core.bills[1]!.id))).toBeNull();
    expect((await asGuest((tx) => activity(tx, 100))).map((e) => e.billId)).toEqual([core.bills[0]!.id]);
  });

  it("brings everything back with Undo / put back, including positions and the guest's view", async () => {
    const back = await asOwner((tx) => restoreList(tx, archivedList));
    expect(back?.id).toBe(archivedList);
    const tree = await asOwner((tx) => folderTree(tx));
    expect(tree.allCount).toBe(2);
    expect(tree.lists.map((l) => l.id).sort()).toEqual([archivedList, openList].sort());
    expect(tree.archived).toEqual([]);
    expect(tree.clients.find((c) => c.id === acme)?.count).toBe(2);
    expect((await asOwner((tx) => billRows(tx))).map((r) => r.identifier).sort()).toEqual(["HB 1", "HB 2"]);
    expect((await asOwner((tx) => billItems(tx, core.bills[1]!.id))).map((i) => i.listName)).toEqual(["Archived list"]);
    expect(
      (await asOwner((tx) => billPositions(tx, core.bills[1]!.id))).find((p) => p.clientId === null)?.grade,
    ).toBe("support");
    expect(new Set((await asOwner((tx) => activity(tx, 100))).map((e) => e.billId))).toEqual(
      new Set([core.bills[0]!.id, core.bills[1]!.id]),
    );
    const guestTree = await asGuest((tx) => folderTree(tx));
    expect(guestTree.lists.map((l) => l.id).sort()).toEqual([archivedList, openList].sort());
    expect((await asGuest((tx) => billPage(tx, core.bills[1]!.id)))?.bill.identifier).toBe("HB 2");
  });

  it("keeps positions when removing the last open item while an archived list still holds the bill", async () => {
    const holder = await asOwner((tx) => createList(tx, "Holder", acme));
    await asOwner((tx) => addBills(tx, archivedList, core.jurisdictionId, "HB 3"));
    await asOwner((tx) => addBills(tx, holder, core.jurisdictionId, "HB 3"));
    await asOwner((tx) =>
      setPosition(tx, core.bills[2]!.id, null, readFields({ grade: "oppose", reason: "Protected" })!),
    );
    // Archive the list that also holds HB 3; the holder stays open.
    await asOwner((tx) => archiveList(tx, archivedList));
    const item = (await asOwner((tx) => billRows(tx, { watchlistId: holder }))).find((r) => r.billId === core.bills[2]!.id)!;
    expect(item).toBeTruthy();
    await asOwner((tx) => removeItem(tx, item.itemId));
    expect((await asOwner((tx) => billItems(tx, core.bills[2]!.id)))).toEqual([]);
    expect(await count("select count(*)::int as n from app.positions where workspace_id = $1 and bill_id = $2", [wsId, core.bills[2]!.id])).toBe(1);
    // Putting the archived list back brings the bill and its position back.
    await asOwner((tx) => restoreList(tx, archivedList));
    expect((await asOwner((tx) => billItems(tx, core.bills[2]!.id))).map((i) => i.listName)).toEqual(["Archived list"]);
    expect(
      (await asOwner((tx) => billPositions(tx, core.bills[2]!.id))).find((p) => p.clientId === null)?.reason,
    ).toBe("Protected");
  });

  it("tracks a bill that is only on an archived list onto an open list", async () => {
    // HB 2 is now on the archived list again (restored above) and not on the open list.
    await asOwner((tx) => archiveList(tx, archivedList));
    expect((await asOwner((tx) => billRows(tx))).map((r) => r.identifier)).not.toContain("HB 2");
    const identifier = await asOwner((tx) => trackBill(tx, openList, core.bills[1]!.id));
    expect(identifier).toBe("HB 2");
    expect((await asOwner((tx) => billRows(tx))).map((r) => r.identifier)).toContain("HB 2");
    const items = await asOwner((tx) => billItems(tx, core.bills[1]!.id));
    expect(items.map((i) => i.watchlistId)).toEqual([openList]);
    // The archived item stays where it was.
    expect(
      await count("select count(*)::int as n from app.watchlist_items where workspace_id = $1 and bill_id = $2", [wsId, core.bills[1]!.id]),
    ).toBe(2);
  });

  it("refuses a Free plan restore past 25 bills, changes nothing, and offers the same upgrade", async () => {
    const before = await count("select count(*)::int as n from app.watchlist_items where workspace_id = $1 and watchlist_id = $2", [freeId, archivedList2]);
    expect(before).toBe(26);
    session.userId = owner.id;
    const out = await restoreListAction(freeSlug, archivedList2, form({}));
    expect(out.ok).toBe(false);
    expect(freeLimitPlan(out.ok ? "" : out.message)).toBe("advocate");
    expect(out.ok ? "" : out.message).toMatch(/^The Free plan tracks up to 25 bills/);
    expect(await count("select count(*)::int as n from app.watchlists where workspace_id = $1 and id = $2 and archived_at is not null", [freeId, archivedList2])).toBe(1);
    expect(await count("select count(*)::int as n from app.watchlists where workspace_id = $1 and archived_at is null", [freeId])).toBe(0);
    expect(await count("select count(*)::int as n from app.audit_log where workspace_id = $1 and action = 'list.restored'", [freeId])).toBe(0);
    expect(
      await count("select count(*)::int as n from app.watchlist_items where workspace_id = $1 and watchlist_id = $2", [freeId, archivedList2]),
    ).toBe(before);
    // Tracking a bill that is only on the archived list still works on the Free plan: it makes
    // the Watchlist and puts the bill on that open list.
    const done = await asFree((tx) => trackOnOnlyList(tx, core.bills[0]!.id));
    expect(done.identifier).toBe("HB 1");
    const tree = await asFree((tx) => folderTree(tx));
    expect(tree.lists.map((l) => l.name)).toEqual(["Watchlist"]);
    expect(tree.allCount).toBe(1);
  });
});
