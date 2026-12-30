// K-932: defects found reviewing merged pull requests, in the browser's components, with the K-435
// hook harness. It runs no effects, so this file collects them and runs them by hand.
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { elements, harness, render, words } from "./k932-effects";

vi.mock("react", async (orig) => (await import("./k932-effects")).mockReact(await orig<Record<string, unknown>>()));
vi.mock("next/link", () => ({ default: () => null }));
vi.mock("@/lib/menuPlacement", () => ({ placeMenu: () => undefined }));
vi.mock("@/lib/glide", () => ({ useHoverGlide: () => undefined }));

const actions = vi.hoisted(() => ({ markReviewed: vi.fn(), setPosition: vi.fn() }));
vi.mock("@/lib/db", async (orig) => ({
  ...(await orig<object>()),
  inWorkspace: async (_u: string, _s: string, fn: (tx: unknown) => unknown) => fn({ ws: { canEdit: true } }),
}));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), requireUserId: async () => "me" }));
vi.mock("next/cache", async (orig) => ({ ...(await orig<object>()), revalidatePath: () => undefined }));
const sent = vi.hoisted(() => vi.fn());
vi.mock("@/lib/live/notify", () => ({ live: () => ({ bind: (f: unknown) => f, send: sent }) }));
vi.mock("@/lib/data/positions", async (orig) => ({ ...(await orig<object>()), markReviewed: actions.markReviewed }));

const { effects } = await import("./k932-effects");
const { PickButton } = await import("@/components/PickButton");
const { BulkBar } = await import("@/components/BulkBar");
const { ConfirmDialog } = await import("@/components/ConfirmDialog");
const { useEditSnapshot } = await import("@/components/PositionEditor");
const { changeAnchorUrl } = await import("@/components/DiffView");
const { newestVersionId } = await import("@/lib/data/versions");
const { markReviewedAction } = await import("@/lib/actions/workspace");
const { CopyCitationButton } = await import("@/components/CopyCitationButton");
const { LocalShortlist } = await import("@/components/LocalShortlist");
import type { BillPosition } from "@/lib/data/positions";
import type { PositionFormState } from "@/lib/actions/workspace";

beforeEach(() => {
  harness.reset();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

/** Two renders, as React re-runs one that set state; the effects kept are the last render's. */
function settled<P>(component: (props: P) => ReactNode, props: P): ReactNode {
  render(component, props);
  effects.length = 0;
  return render(component, props);
}
const flush = () => effects.splice(0).forEach((run) => run());

describe("a saved position edit", () => {
  const position = (over: Partial<BillPosition> = {}) =>
    ({ grade: "support", reason: "Before", setAt: "2027-02-01 10:00:00+00", ...over }) as BillPosition;
  type Props = { p: BillPosition; open: boolean; state: PositionFormState };
  const Snap = ({ p, open, state }: Props) => useEditSnapshot(p, open, state) as unknown as ReactNode;
  const snap = (props: Props) => settled(Snap, props) as unknown as ReturnType<typeof useEditSnapshot>;
  const saved: PositionFormState = { ok: true, message: "Saved", stamp: "2027-02-01 10:06:00+00" };
  const after = position({ reason: "After", setAt: "2027-02-01 10:06:00+00" });

  it.each(["the answer first", "the page first"])("takes the new position into the open form, %s", (order) => {
    const first = snap({ p: position(), open: true, state: null });
    if (order === "the answer first") snap({ p: position(), open: true, state: saved });
    else snap({ p: after, open: true, state: null });
    const now = snap({ p: after, open: true, state: saved });
    expect(now.p).toBe(after);
    expect(now.n).toBe(first.n + 1);
    // Frozen again: another member's later change does not move the open form.
    const bob = position({ reason: "Bob", setAt: "2027-02-01 10:09:00+00" });
    expect(snap({ p: bob, open: true, state: saved }).p).toBe(after);
  });

  it("keeps the snapshot after a refusal", () => {
    const start = position();
    snap({ p: start, open: true, state: null });
    const refused: PositionFormState = { ok: false, conflict: true, message: "Bob", stamp: "2027-02-01 10:06:00+00" };
    expect(snap({ p: after, open: true, state: refused }).p).toBe(start);
  });
});

describe("Mark reviewed after the position is gone", () => {
  it("says so and sends no live notice", async () => {
    actions.markReviewed.mockResolvedValue(false);
    const form = new FormData();
    form.set("seenVersionId", "v2");
    form.set("_inplace", "1");
    const out = await markReviewedAction("acme", "bill", null, form);
    expect(out).toEqual({ ok: false, message: "This position was removed. Reload to see the change." });
    expect(actions.markReviewed).toHaveBeenCalledWith(expect.anything(), "bill", null, undefined, "v2");
    expect(sent).not.toHaveBeenCalled();
  });

  it("refuses a newer version in plain words", async () => {
    actions.markReviewed.mockResolvedValue("new_version");
    const form = new FormData();
    form.set("_inplace", "1");
    const out = await markReviewedAction("acme", "bill", null, form);
    expect(out).toMatchObject({ ok: false, message: expect.stringContaining("A newer version of this bill arrived.") });
    expect(sent).not.toHaveBeenCalled();
  });
});

describe("the version Mark reviewed sends", () => {
  it("is the highest ordinal, then id, not the last listed", () => {
    const versions = [{ id: "b", ordinal: 3 }, { id: "a", ordinal: 3 }, { id: "z", ordinal: 1 }];
    expect(newestVersionId(versions)).toBe("b");
    expect(newestVersionId([])).toBeNull();
  });
});

describe("a change link copied during a review", () => {
  it("drops review, so the pinned pair stays", () => {
    const url = changeAnchorUrl(3, "a", "b", {
      origin: "https://k.test",
      pathname: "/w/acme/bills/1",
      search: "?tab=text&review=workspace",
    });
    expect(url).toBe("https://k.test/w/acme/bills/1?tab=text&from=a&to=b#change-3");
  });
});

describe("a Track menu whose names are still loading", () => {
  const open = (inside: boolean) => {
    const item = { focus: vi.fn() };
    const elsewhere = {};
    const rootNode = {
      contains: (x: unknown) => x !== elsewhere,
      querySelector: (s: string) => (s.includes("menuitemcheckbox") ? item : null),
    };
    const active: { value: unknown } = { value: {} };
    vi.stubGlobal("document", {
      get activeElement() {
        return active.value;
      },
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    });
    const groups = [{ heading: "Acme", items: [{ key: "a", label: "A", checked: false }, { key: "b", label: "B", checked: false }] }];
    const props = { idle: "Track", active: "Tracking", stop: "Stop tracking", what: "HB 1", groups, onToggle: vi.fn() };
    const waiting = { failed: false, load: () => undefined };
    const tree = elements(settled(PickButton, { ...props, waiting }));
    (tree[0]!.props.ref as { current: unknown }).current = rootNode;
    (tree.find((e) => e.type === "button")!.props.onClick as () => void)();
    settled(PickButton, { ...props, waiting });
    flush();
    item.focus.mockClear();
    if (!inside) active.value = elsewhere;
    settled(PickButton, props);
    flush();
    return item.focus;
  };

  it("focuses the arriving choices while focus is still in the menu", () => {
    expect(open(true)).toHaveBeenCalledOnce();
  });
  it("leaves focus alone once the reader tabbed away", () => {
    expect(open(false)).not.toHaveBeenCalled();
  });
});

describe("cancelling a bulk removal", () => {
  // K-1076: the dialog opens with its answer, so each test waits for the read.
  it.each([
    ["deletes none", async () => ({ detail: null, fields: { dropPositions: "0" } }), "No positions will be deleted. You can undo this right after."],
    ["gives no count", async () => ({}), "Kestrel could not check for positions. If this would delete any, no bill is removed."],
    ["fails", async () => Promise.reject(new Error("offline")), "Kestrel could not check for positions. If this would delete any, no bill is removed."],
  ])("closes the question, sends nothing, and leaves Remove from list where it was, when the read %s", async (_what, ask, detail) => {
    vi.stubGlobal("CSS", { escape: (s: string) => s });
    vi.stubGlobal("MutationObserver", class {
      observe() {}
      disconnect() {}
    });
    vi.stubGlobal("document", {
      querySelectorAll: () => [{ checked: true, value: "item-1" }],
      querySelector: () => null,
      getElementById: () => null,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    });
    const props = { form: "bulk", action: vi.fn(), ask: vi.fn(ask), owners: [], grades: [], holders: null, lists: [] };
    const find = () => elements(settled(BulkBar, props));
    const remove = find().find((e) => e.type === "button" && words(e) === "Remove from list")!;
    (remove.props.onClick as (e: unknown) => void)({ preventDefault: () => undefined });
    expect(find().some((e) => e.type === ConfirmDialog)).toBe(false);
    await new Promise((done) => setTimeout(done));
    expect(find().find((e) => e.type === ConfirmDialog)!.props.detail).toBe(detail);
    // The button stays drawn while the dialog asks (K-1067), so useModal can give it focus back.
    expect(find().some((e) => e.type === "button" && words(e) === "Remove from list")).toBe(true);
    (find().find((e) => e.type === ConfirmDialog)!.props.onClose as () => void)();
    expect(find().some((e) => e.type === ConfirmDialog)).toBe(false);
    expect(props.action).not.toHaveBeenCalled();
  });
});

describe("buttons that need scripts", () => {
  it("marks Copy citation js-only", () => {
    const tree = elements(render(CopyCitationButton, { citation: { jurisdiction: "Washington", label: "HB 1", url: "u" } }));
    expect(tree.find((e) => e.type === "button")!.props.className).toContain("js-only");
  });
  it("marks the signed-out Save button js-only", () => {
    const bill = { billId: "b1", identifier: "HB 1", title: "Water", href: "/bills/b1" };
    const tree = elements(render(LocalShortlist, { signedIn: false, bill }));
    expect(tree.find((e) => e.type === "button" && words(e).startsWith("Save"))!.props.className).toContain("js-only");
  });
});
