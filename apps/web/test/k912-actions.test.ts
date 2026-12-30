// K-912 review fixes (decision 0813), through the server actions and the assistant's route, against
// the database:
// - Track this bill's untrack and the assistant's Undo go through the same last-list check as the
//   table's Remove: held with the count until the reader confirms it, then removed.
// - The table's Remove refuses "all"; only the exact count goes ahead.
// - The inline menu's action checks the whole position's stamp, so a condition-only change by
//   another member refuses it, and it answers with the stamp to send next.
// - The edit form's action answers with the stamp after a save or a refusal.
// - The draft page's share confirm reads the client's guest count.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { billItems, billRows } from "@/lib/data/bills";
import { clientGuestCount } from "@/lib/data/drafts";
import { billPositions, readFields, setPosition } from "@/lib/data/positions";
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

const { untrackBillAction, trackBillAction } = await import("@/lib/actions/track");
const { removeItemAction, savePositionAction, setPositionAction } = await import("@/lib/actions/workspace");
const { undoProposalItem } = await import("@/lib/assistant/client/proposalActions");
const { POST } = await import("@/app/api/assistant/proposal/route");

const t = tag();
const slug = `k912a-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let wsId: string;
let client: string;
let bill: string;

const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);
const fields = (grade: string, extra: Record<string, string> = {}) => readFields({ grade, ...extra })!;
const workspacePosition = async () => (await asOwner((tx) => billPositions(tx, bill))).find((p) => p.clientId === null)!;

async function positionCount(): Promise<number> {
  return asOwner(async (tx) =>
    (await tx.client.query("select 1 from app.positions where workspace_id = $1 and bill_id = $2", [tx.ws.id, bill])).rowCount ?? 0,
  );
}
const tracked = async () => (await asOwner((tx) => billItems(tx, bill))).length;

/** A list holding only this bill, with a workspace position on it. */
async function lastListWithPosition(name: string): Promise<string> {
  const list = await asOwner((tx) => createList(tx, name, null));
  await asOwner((tx) => addBills(tx, list, core.jurisdictionId, "HB 1"));
  expect(await asOwner((tx) => setPosition(tx, bill, null, fields("support")))).toBe("saved");
  return list;
}

beforeAll(async () => {
  core = await makeCore(t);
  bill = core.bills[0]!.id;
  owner = await makeUser(t, "Owen");
  editor = await makeUser(t, "Pat");
  session.userId = owner.id;
  wsId = await makeWorkspace(owner.id, slug, "K-912 actions");
  await addMember(editor.id, wsId, "editor");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
  } finally {
    await c.end();
  }
  client = await asOwner((tx) => addClient(tx, "Acme Health"));
});

afterAll(async () => {
  await cleanup(t);
});

const DETAIL = "This is its last list and will delete 1 position.";

describe("Track this bill's untrack", () => {
  it("holds a last-list untrack with positions, names the count, and removes on the exact count", async () => {
    const list = await lastListWithPosition("Public");
    const back = "/bills";
    const held = await untrackBillAction(slug, list, bill, back);
    expect(held).toEqual({ ok: false, message: `Nothing was removed. ${DETAIL}`, held: { positions: 1, detail: DETAIL } });
    // A wrong count, or "all", is refused the same way.
    expect((await untrackBillAction(slug, list, bill, back, "3")).held?.positions).toBe(1);
    expect((await untrackBillAction(slug, list, bill, back, "all")).held?.positions).toBe(1);
    expect([await tracked(), await positionCount()]).toEqual([1, 1]);

    expect(await untrackBillAction(slug, list, bill, back, "1")).toEqual({ ok: true, message: "Stopped tracking HB 1" });
    expect([await tracked(), await positionCount()]).toEqual([0, 0]);
  });

  it("untracks at once when the bill has no positions", async () => {
    const list = await asOwner((tx) => createList(tx, "Plain", null));
    expect((await trackBillAction(slug, list, bill, "/bills")).ok).toBe(true);
    expect(await untrackBillAction(slug, list, bill, "/bills")).toEqual({ ok: true, message: "Stopped tracking HB 1" });
  });
});

describe("the assistant's Undo of an add", () => {
  const item = (listId: string) => ({ kind: "add_to_list", label: "Add HB 1", args: { slug, listId, billId: bill, back: "/bills" } });
  const post = (body: unknown) =>
    POST(new Request("http://localhost/api/assistant/proposal", { method: "POST", body: JSON.stringify(body) }));

  it("is held with the count, through the action and the route, until the count is confirmed", async () => {
    const list = await lastListWithPosition("Assistant");
    expect(await undoProposalItem(item(list))).toEqual({
      ok: false,
      message: `Nothing was removed. ${DETAIL}`,
      held: { positions: 1, detail: DETAIL },
    });
    // The route passes no count unless the reader confirmed one, and ignores one that is not a number.
    expect(await (await post({ op: "undo", item: item(list) })).json()).toMatchObject({ ok: false, held: { positions: 1 } });
    expect(await (await post({ op: "undo", item: item(list), dropPositions: "all" })).json()).toMatchObject({
      ok: false,
      held: { positions: 1 },
    });
    expect([await tracked(), await positionCount()]).toEqual([1, 1]);

    expect(await (await post({ op: "undo", item: item(list), dropPositions: "1" })).json()).toEqual({
      ok: true,
      message: "Stopped tracking HB 1",
    });
    expect([await tracked(), await positionCount()]).toEqual([0, 0]);
  });
});

describe("the table's Remove", () => {
  it("refuses \"all\" and removes only on the exact count", async () => {
    const list = await lastListWithPosition("Table");
    const itemId = (await asOwner((tx) => billItems(tx, bill)))[0]!.itemId;
    const form = (dropPositions: string) => {
      const f = new FormData();
      f.set("_inplace", "1");
      f.set("itemId", itemId);
      f.set("dropPositions", dropPositions);
      return f;
    };
    for (const told of ["all", "", "2"]) {
      const res = await removeItemAction(slug, list, {}, form(told));
      expect(res, told).toEqual({
        ok: false,
        message: "Nothing was removed. This is HB 1's last list, so removing it will delete its 1 position. Remove it again and confirm to delete them.",
      });
    }
    expect([await tracked(), await positionCount()]).toEqual([1, 1]);
    expect(await removeItemAction(slug, list, {}, form("1"))).toEqual({
      ok: true,
      message: "Removed 1 bill from the list.",
      undo: { slug, token: expect.stringMatching(/^[0-9a-f-]{36}$/) },
    });
    expect([await tracked(), await positionCount()]).toEqual([0, 0]);
  });
});

describe("the inline position menu's action", () => {
  it("refuses a stale row after a condition-only change and answers with the stamp to send next", async () => {
    const list = await asOwner((tx) => createList(tx, "Inline", null));
    await asOwner((tx) => addBills(tx, list, core.jurisdictionId, "HB 1"));
    const itemId = (await asOwner((tx) => billItems(tx, bill)))[0]!.itemId;
    expect(await asOwner((tx) => setPosition(tx, bill, null, fields("support_if_amended", { condition: "Strike section 3" })))).toBe("saved");
    const rowStamp = (await asOwner((tx) => billRows(tx, { watchlistId: list })))[0]!.positionSetAt!;

    // Another member changes only the condition.
    const form = new FormData();
    for (const [k, v] of Object.entries({ clientId: "", grade: "support_if_amended", condition: "Strike sections 3 and 4", expectedUpdatedAt: rowStamp })) {
      form.set(k, v);
    }
    session.userId = editor.id;
    const saved = await savePositionAction(slug, bill, null, form);
    session.userId = owner.id;
    expect(saved).toMatchObject({ ok: true, stamp: (await workspacePosition()).setAt });

    // The owner's row still carries the old stamp: refused, with the other member's grade and stamp.
    const refused = await setPositionAction(slug, itemId, "oppose", rowStamp);
    expect(refused).toMatchObject({ ok: false, conflict: true, grade: "support_if_amended", stamp: saved!.stamp });
    expect(refused.error).toMatch(new RegExp(`^Pat ${t} updated this position .*choose Oppose again to replace it\\.$`));
    expect((await workspacePosition()).condition).toBe("Strike sections 3 and 4");

    // Choosing again sends the stamp the refusal answered with, and replaces it.
    const again = await setPositionAction(slug, itemId, "oppose", refused.stamp);
    expect(again).toEqual({ ok: true, stamp: (await workspacePosition()).setAt });
    expect([(await workspacePosition()).grade, (await workspacePosition()).condition]).toEqual(["oppose", null]);
    // A second change from the same row, before it re-reads, sends that answer's stamp.
    expect((await setPositionAction(slug, itemId, "neutral", again.stamp)).ok).toBe(true);
    await asOwner((tx) => tx.client.query("delete from app.watchlist_items where workspace_id = $1", [tx.ws.id]));
    await asOwner((tx) => tx.client.query("delete from app.positions where workspace_id = $1", [tx.ws.id]));
  });
});

describe("the edit form's action", () => {
  it("answers a refusal with the other member's stamp, so saving again replaces it on purpose", async () => {
    const list = await asOwner((tx) => createList(tx, "Edit", null));
    await asOwner((tx) => addBills(tx, list, core.jurisdictionId, "HB 1"));
    const form = (grade: string, expectedUpdatedAt: string) => {
      const f = new FormData();
      for (const [k, v] of Object.entries({ clientId: "", grade, expectedUpdatedAt })) f.set(k, v);
      return f;
    };
    const first = await savePositionAction(slug, bill, null, form("support", ""));
    expect(first).toMatchObject({ ok: true, stamp: (await workspacePosition()).setAt });
    // A form opened before that save still carries "".
    const refused = await savePositionAction(slug, bill, null, form("oppose", ""));
    expect(refused).toMatchObject({ ok: false, conflict: true, stamp: first!.stamp });
    const replaced = await savePositionAction(slug, bill, null, form("oppose", refused!.stamp!));
    expect(replaced).toMatchObject({ ok: true, stamp: (await workspacePosition()).setAt });
    expect((await workspacePosition()).grade).toBe("oppose");
  });
});

describe("the draft share confirm's guest count", () => {
  it("counts the client's guests only", async () => {
    expect(await asOwner((tx) => clientGuestCount(tx, client))).toBe(0);
    await addMember((await makeUser(t, "Gail")).id, wsId, "guest", client);
    await addMember((await makeUser(t, "Gus")).id, wsId, "guest", client);
    const other = await asOwner((tx) => addClient(tx, "Beta Insurance"));
    await addMember((await makeUser(t, "Bea")).id, wsId, "guest", other);
    expect(await asOwner((tx) => clientGuestCount(tx, client))).toBe(2);
    expect(await asOwner((tx) => clientGuestCount(tx, other))).toBe(1);
  });
});
