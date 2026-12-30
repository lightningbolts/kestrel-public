// K-912 (plan T1, decision 0813): safe removal and position concurrency, against the database.
// - Removing a bill from its last list names how many positions go with it, and the server holds
//   the removal back unless the reader was told that exact count, with scripts or without (the
//   table's rows bring the count for the no-script confirm; "all" is not a count).
// - Taking a bill off a list from Track this bill (untrackBill) is held the same way.
// - A position edit, an inline grade change, and "Mark reviewed" carry the stamp the page showed;
//   another member's earlier save, even one that changed only the condition, refuses them without
//   overwriting, with that member's name.
// - Two overlapping saves from the same stale page: one lands, the other is refused.
// - billPositions counts a client's guests, so the editor can say who reads the position.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { billItems, billRows } from "@/lib/data/bills";
import {
  addBills,
  createList,
  heldMessage,
  removalDetail,
  removalImpact,
  RemovalHeldError,
  removeItem,
} from "@/lib/data/lists";
import { untrackBill } from "@/lib/data/track";
import { addClient } from "@/lib/data/members";
import {
  billPositions,
  conflictMessage,
  markReviewed,
  positionStamp,
  readFields,
  setGrade,
  setPosition,
} from "@/lib/data/positions";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k912-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let guest: { id: string };
let wsId: string;
let client: string;
let bill: string;

const fields = (grade: string, reason: string | null = null) => readFields({ grade, reason })!;
const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);
const asEditor = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(editor.id, slug, fn);

async function positionCount(billId: string): Promise<number> {
  return asOwner(async (tx) =>
    (await tx.client.query("select 1 from app.positions where workspace_id = $1 and bill_id = $2", [tx.ws.id, billId])).rowCount ?? 0,
  );
}

async function workspacePosition() {
  return (await asOwner((tx) => billPositions(tx, bill))).find((p) => p.clientId === null)!;
}

beforeAll(async () => {
  core = await makeCore(t);
  bill = core.bills[0]!.id;
  owner = await makeUser(t, "Owen");
  editor = await makeUser(t, "Pat");
  guest = await makeUser(t, "Gail");
  wsId = await makeWorkspace(owner.id, slug, "K-912 firm");
  await addMember(editor.id, wsId, "editor");
  await asOwner(async (tx) => {
    client = await addClient(tx, "Acme Health");
    const firm = await createList(tx, "Firm bills", null);
    const acme = await createList(tx, "Acme bills", client);
    await addBills(tx, firm, core.jurisdictionId, "HB 1");
    await addBills(tx, acme, core.jurisdictionId, "HB 1");
  });
});

afterAll(async () => {
  await cleanup(t);
});

describe("optimistic concurrency on positions", () => {
  it("refuses a full edit made from a stale page, names who saved first, and keeps their change", async () => {
    // Both editors open the page before either saves: no position yet.
    expect((await workspacePosition()).setAt).toBeNull();
    expect(await asEditor((tx) => setPosition(tx, bill, null, fields("support", "Pat's reason"), ""))).toBe("saved");
    // The owner's form still carries "" (no position): refused, nothing overwritten.
    expect(await asOwner((tx) => setPosition(tx, bill, null, fields("oppose", "Owen's reason"), ""))).toBe("conflict");
    const kept = await workspacePosition();
    expect([kept.grade, kept.reason, kept.setByName]).toEqual(["support", "Pat's reason", `Pat ${t}`]);

    const stamp = await asOwner((tx) => positionStamp(tx, bill, null));
    expect(stamp).toMatchObject({ setByName: `Pat ${t}`, grade: "support" });
    expect(stamp.setAt).toBe(kept.setAt);
    const words = conflictMessage(stamp, "save again to replace it");
    expect(words.startsWith(`Pat ${t} updated this position `)).toBe(true);
    expect(words).toMatch(/ \d{4}, \d{1,2}:\d\d [AP]M P[SD]T\. Reload to see their change, or save again to replace it\.$/);

    // Saving again with the stamp the reloaded page carries replaces it.
    expect(await asOwner((tx) => setPosition(tx, bill, null, fields("oppose", "Owen's reason"), kept.setAt!))).toBe("saved");
    expect((await workspacePosition()).grade).toBe("oppose");
    // A stale stamp, a made-up one, and "" for an existing position are all refused.
    expect(await asEditor((tx) => setPosition(tx, bill, null, fields("neutral"), kept.setAt!))).toBe("conflict");
    expect(await asEditor((tx) => setPosition(tx, bill, null, fields("neutral"), "not a time"))).toBe("conflict");
    expect(await asEditor((tx) => setPosition(tx, bill, null, fields("neutral"), ""))).toBe("conflict");
    expect((await workspacePosition()).grade).toBe("oppose");
    // A caller with no page (the assistant, the bot) leaves the stamp out and saves as before.
    expect(await asEditor((tx) => setPosition(tx, bill, null, fields("concerns")))).toBe("saved");
  });

  it("lets exactly one of two overlapping saves from the same page land", async () => {
    const seen = (await workspacePosition()).setAt!;
    const results = await Promise.all([
      asOwner((tx) => setPosition(tx, bill, null, fields("strong_support", "Owen"), seen)),
      asEditor((tx) => setPosition(tx, bill, null, fields("strong_oppose", "Pat"), seen)),
    ]);
    expect([...results].sort()).toEqual(["conflict", "saved"]);
    const now = await workspacePosition();
    expect(now.grade).toBe(results[0] === "saved" ? "strong_support" : "strong_oppose");
  });

  it("refuses an inline grade change when the row showed a position another member has since changed", async () => {
    const item = (await asOwner((tx) => billItems(tx, bill))).find((i) => i.listName === "Firm bills")!.itemId;
    // The workspace table shows one row per bill; any of its lists carries the same position stamp.
    const row = async () => (await asOwner((tx) => billRows(tx))).find((r) => r.billId === bill)!;
    // The table's row carries the stamp of the position it shows, the same one the editor reads.
    const shown = (await row()).positionSetAt!;
    expect(shown).toBe((await workspacePosition()).setAt);
    expect(await asEditor((tx) => setGrade(tx, item, "neutral", shown))).toBe("saved");
    // The owner's row still shows the old stamp: refused, the editor's grade kept.
    expect(await asOwner((tx) => setGrade(tx, item, "support", shown))).toBe("conflict");
    expect((await workspacePosition()).grade).toBe("neutral");
    // A made-up stamp, and "" for an existing position, are refused too.
    expect(await asOwner((tx) => setGrade(tx, item, "support", "not a time"))).toBe("conflict");
    expect(await asOwner((tx) => setGrade(tx, item, "support", ""))).toBe("conflict");
    // After the row reloads, choosing again replaces it.
    const reloaded = (await row()).positionSetAt!;
    expect(await asOwner((tx) => setGrade(tx, item, "support", reloaded))).toBe("saved");
    expect((await workspacePosition()).grade).toBe("support");
  });

  it("refuses an inline grade change after another member changed only the condition", async () => {
    const item = (await asOwner((tx) => billItems(tx, bill))).find((i) => i.listName === "Firm bills")!.itemId;
    const conditional = (condition: string) => readFields({ grade: "support_if_amended", condition })!;
    const start = (await workspacePosition()).setAt!;
    expect(await asOwner((tx) => setPosition(tx, bill, null, conditional("Strike section 3"), start))).toBe("saved");
    const rowStamp = (await asOwner((tx) => billRows(tx))).find((r) => r.billId === bill)!.positionSetAt!;
    // The editor rewrites the condition; the grade the row shows does not change.
    expect(await asEditor((tx) => setPosition(tx, bill, null, conditional("Strike sections 3 and 4"), rowStamp))).toBe("saved");
    expect((await workspacePosition()).grade).toBe("support_if_amended");
    // The owner's stale row picks a nonconditional grade, which would clear the condition: refused.
    expect(await asOwner((tx) => setGrade(tx, item, "oppose", rowStamp))).toBe("conflict");
    const kept = await workspacePosition();
    expect([kept.grade, kept.condition]).toEqual(["support_if_amended", "Strike sections 3 and 4"]);
  });

  it("refuses Mark reviewed on a position changed since the page was read", async () => {
    const before = (await workspacePosition()).setAt!;
    expect(await asEditor((tx) => setPosition(tx, bill, null, fields("oppose"), before))).toBe("saved");
    const version = async () =>
      asOwner(async (tx) =>
        (
          await tx.client.query<{ v: string | null }>(
            "select bill_version_id as v from app.positions where workspace_id = $1 and bill_id = $2 and client_id is null",
            [tx.ws.id, bill],
          )
        ).rows[0]!.v,
      );
    const v = await version();
    expect(await asOwner((tx) => markReviewed(tx, bill, null, before))).toBe("conflict");
    expect(await version()).toBe(v);
    const fresh = (await workspacePosition()).setAt!;
    expect(await asOwner((tx) => markReviewed(tx, bill, null, fresh))).toBe(true);
  });
});

describe("client guest visibility", () => {
  it("counts the client's guests: none yet, then one", async () => {
    expect(await asOwner((tx) => setPosition(tx, bill, client, fields("support"), ""))).toBe("saved");
    const acme = async () => (await asOwner((tx) => billPositions(tx, bill))).find((p) => p.clientId === client)!;
    expect((await acme()).guestCount).toBe(0);
    await addMember(guest.id, wsId, "guest", client);
    expect((await acme()).guestCount).toBe(1);
    // The workspace's own position is read by no guest.
    expect((await workspacePosition()).guestCount).toBe(0);
  });
});

describe("removing a bill from its last list", () => {
  it("names the positions it deletes and holds the removal until the reader was told", async () => {
    const items = await asOwner((tx) => billItems(tx, bill));
    const firm = items.find((i) => i.listName === "Firm bills")!.itemId;
    const acme = items.find((i) => i.listName === "Acme bills")!.itemId;
    expect(await positionCount(bill)).toBe(2);

    // Another list still tracks the bill: nothing to disclose, and the removal goes ahead.
    const first = await asOwner((tx) => removalImpact(tx, firm));
    expect(first).toEqual({ identifier: "HB 1", lastList: false, positions: 0 });
    expect(removalDetail(first)).toBeNull();
    expect(await asOwner((tx) => removeItem(tx, firm, { dropPositions: "0" }))).toBe(true);
    expect(await positionCount(bill)).toBe(2);

    // The last list: the confirm reads the exact count.
    const last = await asOwner((tx) => removalImpact(tx, acme, false));
    expect(last).toEqual({ identifier: "HB 1", lastList: true, positions: 2 });
    expect(removalDetail(last)).toBe("This is its last list and will delete 2 positions.");
    expect(removalDetail({ identifier: "HB 1", lastList: true, positions: 1 })).toBe(
      "This is its last list and will delete 1 position.",
    );

    // Not told (no count), or told a different count: nothing is removed or deleted.
    for (const told of ["", "0", "1", "3"]) {
      const held = await asOwner((tx) => removeItem(tx, acme, { dropPositions: told }));
      expect(held, told).toEqual({ held: { identifier: "HB 1", lastList: true, positions: 2 } });
    }
    expect(await positionCount(bill)).toBe(2);
    expect((await asOwner((tx) => billItems(tx, bill))).map((i) => i.itemId)).toEqual([acme]);
    expect(heldMessage("HB 1", 2)).toBe(
      "Nothing was removed. This is HB 1's last list, so removing it will delete its 2 positions. Remove it again and confirm to delete them.",
    );

    // Told the exact count: the bill and its positions go, each with an audit row.
    expect(await asOwner((tx) => removeItem(tx, acme, { dropPositions: "2" }))).toBe(true);
    expect(await positionCount(bill)).toBe(0);
    const c = await admin();
    try {
      const audit = await c.query("select 1 from app.audit_log where workspace_id = $1 and action = 'position.removed'", [wsId]);
      expect(audit.rowCount).toBe(2);
    } finally {
      await c.end();
    }
  });

  it("never takes \"all\" for a count: without scripts the row brings the exact count", async () => {
    const list = await asOwner((tx) => createList(tx, "Again", null));
    await asOwner((tx) => addBills(tx, list, core.jurisdictionId, "HB 1"));
    expect(await asOwner((tx) => setPosition(tx, bill, null, fields("support")))).toBe("saved");
    const item = (await asOwner((tx) => billItems(tx, bill)))[0]!.itemId;
    expect(await asOwner((tx) => removeItem(tx, item, { dropPositions: "all" }))).toEqual({
      held: { identifier: "HB 1", lastList: true, positions: 1 },
    });
    expect(await positionCount(bill)).toBe(1);
    // The row the table renders says what the no-script confirm shows and sends.
    const row = async () => (await asOwner((tx) => billRows(tx, { watchlistId: list })))[0]!;
    expect((await row()).removalPositions).toBe(1);
    // A position added after the page was read changes the count, so the old one is refused.
    expect(await asOwner((tx) => setPosition(tx, bill, client, fields("oppose")))).toBe("saved");
    expect(await asOwner((tx) => removeItem(tx, item, { dropPositions: "1" }))).toEqual({
      held: { identifier: "HB 1", lastList: true, positions: 2 },
    });
    expect((await row()).removalPositions).toBe(2);
    expect(await asOwner((tx) => removeItem(tx, item, { dropPositions: "2" }))).toBe(true);
    expect(await positionCount(bill)).toBe(0);
  });

  it("gives a row that is not the bill's last list a count of 0", async () => {
    const one = await asOwner((tx) => createList(tx, "One", null));
    const two = await asOwner((tx) => createList(tx, "Two", null));
    await asOwner((tx) => addBills(tx, one, core.jurisdictionId, "HB 1"));
    await asOwner((tx) => addBills(tx, two, core.jurisdictionId, "HB 1"));
    expect(await asOwner((tx) => setPosition(tx, bill, null, fields("support")))).toBe("saved");
    const rows = await asOwner((tx) => billRows(tx, { watchlistId: one }));
    expect(rows[0]!.removalPositions).toBe(0);
    // Clean up for the next test: the exact count from the last list.
    expect(await asOwner((tx) => removeItem(tx, rows[0]!.itemId, { dropPositions: "0" }))).toBe(true);
    const last = (await asOwner((tx) => billRows(tx, { watchlistId: two })))[0]!;
    expect(last.removalPositions).toBe(1);
    expect(await asOwner((tx) => removeItem(tx, last.itemId, { dropPositions: "1" }))).toBe(true);
  });
});

describe("taking a bill off its last list from Track this bill", () => {
  it("holds the untrack until the reader confirms the exact count", async () => {
    const list = await asOwner((tx) => createList(tx, "Public", null));
    await asOwner((tx) => addBills(tx, list, core.jurisdictionId, "HB 1"));
    expect(await asOwner((tx) => setPosition(tx, bill, null, fields("support")))).toBe("saved");
    expect(await asOwner((tx) => setPosition(tx, bill, client, fields("oppose")))).toBe("saved");

    for (const told of ["", "0", "1", "all"]) {
      const error = await asOwner((tx) => untrackBill(tx, list, bill, { dropPositions: told })).catch((e: unknown) => e);
      expect(error, told).toBeInstanceOf(RemovalHeldError);
      expect((error as RemovalHeldError).held).toEqual({ identifier: "HB 1", lastList: true, positions: 2 });
    }
    // Nothing was removed or deleted.
    expect((await asOwner((tx) => billItems(tx, bill))).length).toBe(1);
    expect(await positionCount(bill)).toBe(2);

    expect(await asOwner((tx) => untrackBill(tx, list, bill, { dropPositions: "2" }))).toBe("HB 1");
    expect((await asOwner((tx) => billItems(tx, bill))).length).toBe(0);
    expect(await positionCount(bill)).toBe(0);
  });

  it("lets an untrack that deletes nothing go ahead with no count", async () => {
    const a = await asOwner((tx) => createList(tx, "Public A", null));
    const b = await asOwner((tx) => createList(tx, "Public B", null));
    await asOwner((tx) => addBills(tx, a, core.jurisdictionId, "HB 1"));
    await asOwner((tx) => addBills(tx, b, core.jurisdictionId, "HB 1"));
    expect(await asOwner((tx) => setPosition(tx, bill, null, fields("support")))).toBe("saved");
    // Another list still tracks the bill, so its position stays.
    expect(await asOwner((tx) => untrackBill(tx, a, bill, { dropPositions: "" }))).toBe("HB 1");
    expect(await positionCount(bill)).toBe(1);
    // The last list now holds it back.
    await expect(asOwner((tx) => untrackBill(tx, b, bill, { dropPositions: "" }))).rejects.toBeInstanceOf(RemovalHeldError);
  });
});
