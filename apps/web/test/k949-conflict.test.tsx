// K-949: the "someone changed this position" refusal stays until dismissed and offers only what
// can still be done: Reload, never "mark it reviewed again" (the other member's save moved the
// position on) and no revalidation that would unmount the message.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { positionStamp, readFields, setPosition } from "@/lib/data/positions";
import { PositionConflict } from "@/components/PositionSelect";
import { addMember, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  requireUserId: async () => session.userId,
  currentUserId: async () => session.userId,
}));
const revalidated = vi.hoisted(() => ({ calls: [] as string[] }));
vi.mock("next/cache", () => ({ revalidatePath: (p: string) => revalidated.calls.push(p), revalidateTag: () => undefined }));
vi.mock("next/navigation", () => ({
  redirect: (url: string) => {
    throw Object.assign(new Error("NEXT_REDIRECT"), { digest: `NEXT_REDIRECT;replace;${url};307;` });
  },
}));

const { markReviewedAction } = await import("@/lib/actions/workspace");

const t = tag();
const slug = `k949c-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let wsId: string;
let billId: string;

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Owen");
  editor = await makeUser(t, "Edie");
  wsId = await makeWorkspace(owner.id, slug, "K-949 conflict");
  await addMember(editor.id, wsId, "editor");
  billId = core.bills[0]!.id;
  await inWorkspace(owner.id, slug, async (tx) => {
    const list = await createList(tx, "Housing", null);
    await addBills(tx, list, core.jurisdictionId, "HB 1");
    await setPosition(tx, billId, null, readFields({ grade: "support", reason: "First" })!);
  });
});

afterAll(async () => {
  await cleanup(t);
});

beforeEach(() => {
  revalidated.calls.length = 0;
});

describe("a refused Mark reviewed", () => {
  it("keeps the conflict words, offers Reload alone, and does not revalidate the page away", async () => {
    const first = await inWorkspace(owner.id, slug, (tx) => positionStamp(tx, billId, null));
    // Another member saves over the position after this reader's page was read.
    const updated = await inWorkspace(editor.id, slug, (tx) =>
      setPosition(tx, billId, null, readFields({ grade: "oppose", reason: "Changed" })!, first.setAt ?? ""),
    );
    expect(updated).toBe("saved");
    session.userId = owner.id;
    const form = new FormData();
    form.set("expectedUpdatedAt", first.setAt ?? "");
    form.set("seenVersionId", core.versionId);
    form.set("_inplace", "1");
    const out = await markReviewedAction(slug, billId, null, form);
    expect(out).toMatchObject({ ok: false });
    const message = (out as { message: string }).message;
    expect(message).toMatch(/Edie.*updated this position/);
    expect(message).toMatch(/Reload to see their change\./);
    expect(message).not.toMatch(/mark it reviewed again/i);
    expect(revalidated.calls).not.toContain(`/w/${slug}`);
    // The editor's position is untouched.
    const kept = await inWorkspace(owner.id, slug, (tx) => positionStamp(tx, billId, null));
    expect(kept.grade).toBe("oppose");
  });

  it("shows a close control on the conflict line when it can be dismissed", () => {
    const html = renderToStaticMarkup(
      <PositionConflict message="Edie updated this position. Reload to see their change." onClose={() => undefined} />,
    );
    expect(html).toContain("Reload to see their change.");
    expect(html).toContain('type="button"');
    expect(html).toContain(">Close</button>");
  });
});
