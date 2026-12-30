// K-739: Confirm runs the same server action the app's own button runs. The action writes its
// normal audit row and its own checks still apply, so a card that names another workspace's list
// fails with the action's own error and writes nothing.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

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

const { runProposalItem } = await import("@/lib/assistant/client/proposalActions");

const t = tag();
let core: Core;
let owner: { id: string };
let slug: string;
let workspaceId: string;
let listId: string;
let otherListId: string;

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Owen");
  session.userId = owner.id;
  slug = `confirm-${t}`;
  workspaceId = await makeWorkspace(owner.id, slug, "Confirm test");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'advocate' where id = $1", [workspaceId]);
  } finally {
    await c.end();
  }
  await inWorkspace(owner.id, slug, async (tx) => {
    listId = await createList(tx, "Casework", null);
    await addBills(tx, listId, core.jurisdictionId, "HB 1\nHB 2\nHB 3");
  });
  const other = await makeUser(t, "Olive");
  const otherSlug = `confirm-other-${t}`;
  await makeWorkspace(other.id, otherSlug, "Other workspace");
  await inWorkspace(other.id, otherSlug, async (tx) => {
    otherListId = await createList(tx, "Other list", null);
  });
});

afterAll(async () => {
  await cleanup(t);
});

async function audit(action: string): Promise<{ n: number; target: string | null }[]> {
  const c = await admin();
  try {
    const r = await c.query<{ n: number; target: string | null }>(
      `select count(*)::int as n, min(target_id::text) as target
         from app.audit_log where workspace_id = $1 and action = $2`,
      [workspaceId, action],
    );
    return r.rows;
  } finally {
    await c.end();
  }
}

async function auditCount(): Promise<number> {
  const c = await admin();
  try {
    const r = await c.query<{ n: number }>("select count(*)::int as n from app.audit_log where workspace_id = $1", [workspaceId]);
    return r.rows[0]!.n;
  } finally {
    await c.end();
  }
}

const addItem = (billId: string) => ({
  kind: "add_to_list",
  label: "Add a bill",
  args: { slug, listId, billId, back: `/w/${slug}/lists/${listId}` },
});

describe("Confirm writes the app's own audit row", () => {
  it("adds a bill to a list through trackBillAction", async () => {
    const { undoProposalItem } = await import("@/lib/assistant/client/proposalActions");
    // The fixtures put HB 1 on the list; take it off first, so this Confirm is the add.
    await undoProposalItem(addItem(core.bills[0]!.id));
    const before = (await audit("item.added"))[0]?.n ?? 0;
    const result = await runProposalItem(addItem(core.bills[0]!.id));
    expect(result).toMatchObject({ ok: true, message: "Tracking HB 1", undo: true });
    expect((await audit("item.added"))[0]!.n).toBe(before + 1);
  });

  it("sets a position through savePositionAction", async () => {
    const result = await runProposalItem({
      kind: "position",
      label: "Set HB 1 to support",
      args: {
        slug,
        billId: core.bills[0]!.id,
        clientId: null,
        fields: { grade: "support", reason: "Helps tenants", condition: null, draftId: null, tags: [], notes: null },
      },
    });
    expect(result).toMatchObject({ ok: true, message: "Position set to support" });
    expect((await audit("position.changed"))[0]).toMatchObject({ n: 1 });
  });

  it("turns on an alert through saveBillAlertAction", async () => {
    const result = await runProposalItem({
      kind: "alert",
      label: "Set alert for Casework",
      args: { slug, kind: "list", id: listId, form: { on: true, event: ["stage.changed"], channel: ["in_app"] } },
    });
    expect(result.ok).toBe(true);
    expect((await audit("alert_rule.create"))[0]).toMatchObject({ n: 1 });
  });

  it("adds a note through addAnnotationAction", async () => {
    const result = await runProposalItem({
      kind: "note",
      label: "Add note to HB 1",
      args: { slug, billId: core.bills[0]!.id, versionId: core.versionId, body: "Check this line", page: 1, line: 2, quote: null },
    });
    expect(result.ok).toBe(true);
    expect((await audit("text_annotation.created"))[0]).toMatchObject({ n: 1 });
  });
});

describe("the card's arguments cannot reach another workspace", () => {
  it("fails at Confirm with the action's own error and writes nothing", async () => {
    const before = await auditCount();
    const result = await runProposalItem({
      kind: "add_to_list",
      label: "Add HB 1",
      args: { slug, listId: otherListId, billId: core.bills[0]!.id, back: `/w/${slug}/lists/${otherListId}` },
    });
    expect(result.ok).toBe(false);
    expect(result.message).toMatch(/That list is gone/);
    expect(await auditCount()).toBe(before);
  });
});

describe("Undo uses the existing remove action", () => {
  it("takes the bill back off the list", async () => {
    const billId = core.bills[2]!.id;
    const { undoProposalItem } = await import("@/lib/assistant/client/proposalActions");
    // Make sure the bill starts off the list, then add it and undo the add.
    await undoProposalItem(addItem(billId));
    const added = await runProposalItem(addItem(billId));
    expect(added).toMatchObject({ ok: true, undo: true });
    const undone = await undoProposalItem(addItem(billId));
    expect(undone).toMatchObject({ ok: true, message: "Stopped tracking HB 3" });
    expect((await audit("item.removed"))[0]!.n).toBeGreaterThanOrEqual(1);
  });
});
