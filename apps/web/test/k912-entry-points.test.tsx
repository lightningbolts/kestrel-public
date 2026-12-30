// K-912 review fixes (decision 0813), in the browser's components, with the K-435 hook harness:
// - Track this bill: taking a bill off its last list asks in the confirm dialog, naming the positions it
//   deletes, and only the confirmed count is sent.
// - The assistant's Undo: a held removal names the count, and a second click sends it.
// - The inline position menu sends the stamp of the position the row showed, follows the page's
//   stamp, and after a refusal sends the other member's stamp.
// - The position edit form keeps the stamp it was opened on through a live refresh, until the
//   server answers a save or a refusal, and follows the page again once closed.
// - The draft's share confirm names the client and its guests, as the draft page passes them.
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { elements, harness, render, settle, text as words } from "./k435-hooks";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));

const actions = vi.hoisted(() => ({
  untrack: vi.fn(),
  track: vi.fn(),
  first: vi.fn(),
}));
vi.mock("@/lib/actions/track", () => ({
  untrackBillAction: actions.untrack,
  trackBillAction: actions.track,
  trackFirstAction: actions.first,
}));
vi.mock("next/link", () => ({ default: () => null }));

const { PositionSelect } = await import("@/components/PositionSelect");
const { ConfirmDialog } = await import("@/components/ConfirmDialog");
const { PickButton } = await import("@/components/PickButton");
const { TrackButton } = await import("@/components/TrackButton");
const { ActionCard } = await import("@/components/assistant/ActionCard");
const { useEditSnapshot } = await import("@/components/PositionEditor");
const { DraftStatusSelect } = await import("@/components/DraftEditor");
const { undoConfirmedItem } = await import("@/lib/assistant/client/proposalConfirm");
import type { PickResult } from "@/components/PickButton";
import type { BillPosition } from "@/lib/data/positions";
import type { PositionFormState } from "@/lib/actions/workspace";

beforeEach(() => {
  harness.reset();
  vi.clearAllMocks();
});

/** React re-runs a render that set state before it shows anything; the harness does not, so render twice. */
function settled<P>(component: (props: P) => ReactNode, props: P): ReactNode {
  render(component, props);
  return render(component, props);
}
const click = (el: { props: Record<string, unknown> } | undefined) => (el!.props.onClick as () => void)();

const HELD = { positions: 2, detail: "This is its last list and will delete 2 positions." };

describe("Track this bill asks before deleting positions", () => {
  const workspaces = [
    {
      slug: "acme",
      name: "Acme",
      plan: "team" as const,
      role: "editor" as const,
      canEdit: true,
      lists: [{ id: "list-1", name: "Casework", tracked: true }],
    },
  ];

  it("turns a held untrack into a question whose yes sends the exact count", async () => {
    actions.untrack
      .mockResolvedValueOnce({ ok: false, message: `Nothing was removed. ${HELD.detail}`, held: HELD })
      .mockResolvedValueOnce({ ok: true, message: "Stopped tracking HB 1427" });
    const pick = elements(render(TrackButton, { billId: "bill-1", identifier: "HB 1427", back: "/bills", workspaces })).find((e) => typeof e.props.onToggle === "function")!;
    const onToggle = pick.props.onToggle as (key: string, checked: boolean) => Promise<PickResult>;

    const first = await onToggle("acme/list-1", false);
    // The first untrack never sends a count: the reader has not been told one.
    expect(actions.untrack).toHaveBeenLastCalledWith("acme", "list-1", "bill-1", "/bills", undefined);
    expect(first.confirm).toMatchObject({
      line: "Stop tracking HB 1427 on Casework?",
      detail: HELD.detail,
      action: "Stop tracking",
    });
    const done = await first.confirm!.run();
    expect(actions.untrack).toHaveBeenLastCalledWith("acme", "list-1", "bill-1", "/bills", "2");
    expect(done).toEqual({ ok: true, message: "Stopped tracking HB 1427" });
  });

  it("asks again with the new count when it changed before the yes", async () => {
    actions.untrack
      .mockResolvedValueOnce({ ok: false, message: "held", held: HELD })
      .mockResolvedValueOnce({ ok: false, message: "held", held: { positions: 3, detail: "…delete 3 positions." } });
    const pick = elements(render(TrackButton, { billId: "bill-1", identifier: "HB 1427", back: "/bills", workspaces })).find((e) => typeof e.props.onToggle === "function")!;
    const first = await (pick.props.onToggle as (k: string, c: boolean) => Promise<PickResult>)("acme/list-1", false);
    const again = await first.confirm!.run();
    expect(again.confirm?.detail).toBe("…delete 3 positions.");
  });
});

describe("PickButton's question", () => {
  const props = (onToggle: () => Promise<PickResult>) => ({
    idle: "Track this bill",
    active: "Tracking",
    stop: "Stop tracking",
    what: "HB 1427",
    groups: [{ heading: "Acme", items: [{ key: "acme/list-1", label: "Casework", checked: true }] }],
    onToggle,
  });

  /** On, the button opens its menu, and the menu's last row takes the bill off (K-1225). */
  const stop = (p: ReturnType<typeof props>) => {
    click(elements(settled(PickButton, p)).find((e) => e.type === "button"));
    click(elements(settled(PickButton, p)).find((e) => e.props.role === "menuitem"));
  };

  it("keeps the check, shows the count, and sends nothing more until Stop tracking", async () => {
    const run = vi.fn(async () => ({ ok: true, message: "Stopped tracking HB 1427" }));
    const p = props(async () => ({
      ok: false,
      message: "Nothing was removed.",
      confirm: { line: "Stop tracking HB 1427 on Casework?", detail: HELD.detail, action: "Stop tracking", run },
    }));
    stop(p);
    await settle();
    let tree = elements(settled(PickButton, p));
    // Still tracked: nothing changed yet, and no toast claims otherwise.
    expect(tree.find((e) => e.type === "button")!.props["aria-label"]).toBe("Tracking: HB 1427");
    expect(tree.some((e) => e.props.message !== undefined && e.props.message !== null)).toBe(false);
    const ask = tree.find((e) => e.type === ConfirmDialog)!;
    expect(ask.props).toMatchObject({ title: "Stop tracking HB 1427 on Casework?", detail: HELD.detail, action: "Stop tracking" });
    expect(run).not.toHaveBeenCalled();

    (ask.props.onConfirm as () => void)();
    (ask.props.onClose as () => void)();
    await settle();
    expect(run).toHaveBeenCalledOnce();
    tree = elements(settled(PickButton, p));
    expect(tree.find((e) => e.type === "button")!.props["aria-label"]).toBe("Track this bill: HB 1427");
    expect(tree.some((e) => e.type === ConfirmDialog)).toBe(false);
  });

  it("Cancel closes the question and sends nothing", async () => {
    const run = vi.fn(async () => ({ ok: true, message: "x" }));
    const p = props(async () => ({ ok: false, message: "held", confirm: { line: "?", detail: "d", action: "Stop tracking", run } }));
    stop(p);
    await settle();
    // Cancel, Escape and the scrim all close the dialog, which calls onClose and nothing else.
    (elements(settled(PickButton, p)).find((e) => e.type === ConfirmDialog)!.props.onClose as () => void)();
    const tree = elements(settled(PickButton, p));
    expect(tree.some((e) => e.type === ConfirmDialog)).toBe(false);
    expect(tree.find((e) => e.type === "button")!.props["aria-label"]).toBe("Tracking: HB 1427");
    expect(run).not.toHaveBeenCalled();
  });
});

describe("the assistant's Undo of an add", () => {
  const card = {
    id: "card-1",
    workspace: { slug: "acme", name: "Acme" },
    items: [{ kind: "add_to_list", label: "Add HB 1427 to Casework", args: { slug: "acme" } }],
  } as never;

  it("names the positions a held Undo deletes and sends the count only on the second click", async () => {
    const onRun = vi.fn(async () => ({ ok: true, message: "Tracking HB 1427", undo: true }));
    const onUndo = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, message: `Nothing was removed. ${HELD.detail}`, held: HELD })
      .mockResolvedValueOnce({ ok: true, message: "Stopped tracking HB 1427" });
    const props = { card, onRun, onUndo, onDismiss: () => undefined, onNavigate: () => undefined };
    click(elements(settled(ActionCard, props)).find((e) => e.type === "button" && words(e) === "Confirm"));
    await settle();
    click(elements(settled(ActionCard, props)).find((e) => e.type === "button" && words(e) === "Undo"));
    await settle();
    expect(onUndo).toHaveBeenLastCalledWith(expect.anything(), undefined);

    let tree = elements(settled(ActionCard, props));
    expect(words(tree.find((e) => e.props.role === "status"))).toContain(HELD.detail);
    const again = tree.find((e) => e.props["data-undo-held"] === "")!;
    expect(words(again)).toBe("Undo and delete them");
    click(again);
    await settle();
    expect(onUndo).toHaveBeenLastCalledWith(expect.anything(), "2");
    tree = elements(settled(ActionCard, props));
    expect(words(tree.find((e) => e.props.role === "status"))).toContain("Stopped tracking HB 1427 (Undone)");
  });
});

describe("the assistant card's Undo request", () => {
  const item = { kind: "add_to_list", label: "Add HB 1427", args: { slug: "acme" } };
  const answer = (body: unknown) => vi.fn(async () => new Response(JSON.stringify(body), { status: 200 })) as unknown as typeof fetch;

  it("sends the confirmed count only when there is one, and reads a held answer", async () => {
    const send = answer({ ok: false, message: "Nothing was removed.", held: HELD });
    expect(await undoConfirmedItem(item, send)).toEqual({ ok: false, message: "Nothing was removed.", held: HELD });
    const first = JSON.parse(String((send as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls[0]![1].body));
    expect(first).toEqual({ op: "undo", item });
    await undoConfirmedItem(item, send, "2");
    const second = JSON.parse(String((send as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls[1]![1].body));
    expect(second).toEqual({ op: "undo", item, dropPositions: "2" });
  });

  it("drops a held answer that does not carry a real count", async () => {
    const send = answer({ ok: false, message: "x", held: { positions: "all", detail: "d" } });
    expect(await undoConfirmedItem(item, send)).toEqual({ ok: false, message: "x" });
  });
});

describe("the inline position menu sends the row's stamp", () => {
  const choose = async (p: Parameters<typeof PositionSelect>[0], grade: string) => {
    click(elements(settled(PositionSelect, p)).find((e) => e.type === "button"));
    click(elements(render(PositionSelect, p)).find((e) => e.props.role === "option" && e.key === grade));
    await settle();
  };

  it("sends the stamp the row showed, then the stamp the server answered with", async () => {
    const onChange = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, stamp: "2027-02-01 10:00:05+00" })
      .mockResolvedValueOnce({ ok: true, stamp: "2027-02-01 10:00:09+00" });
    const p = { value: "support_if_amended" as const, stamp: "2027-02-01 10:00:00+00", label: "Position", onChange };
    await choose(p, "oppose");
    expect(onChange).toHaveBeenLastCalledWith("oppose", "2027-02-01 10:00:00+00");
    // A second change before the page re-reads carries this tab's own new stamp.
    await choose(p, "neutral");
    expect(onChange).toHaveBeenLastCalledWith("neutral", "2027-02-01 10:00:05+00");
  });

  it("sends \"\" for a row with no position, and the page's newer stamp after a live refresh", async () => {
    const onChange = vi.fn(async () => ({ ok: true }));
    await choose({ value: "monitor", stamp: null, label: "Position", onChange }, "support");
    expect(onChange).toHaveBeenLastCalledWith("support", "");
    harness.reset();
    const p = { value: "concerns" as const, stamp: "2027-02-01 10:00:00+00", label: "Position", onChange };
    settled(PositionSelect, p);
    // Another member changed only the condition: same grade, new stamp.
    await choose({ ...p, stamp: "2027-02-01 11:00:00+00" }, "oppose");
    expect(onChange).toHaveBeenLastCalledWith("oppose", "2027-02-01 11:00:00+00");
  });

  it("after a refusal, shows the other member's grade and sends their stamp with the next choice", async () => {
    const onChange = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, conflict: true, grade: "concerns", stamp: "2027-02-01 12:00:00+00", error: "Pat updated this position." })
      .mockResolvedValueOnce({ ok: true });
    const p = { value: "support_if_amended" as const, stamp: "2027-02-01 10:00:00+00", label: "Position", onChange };
    await choose(p, "oppose");
    const tree = elements(settled(PositionSelect, p));
    expect(tree.find((e) => e.type === "button")!.props["aria-label"]).toBe("Position: Concerns");
    await choose(p, "oppose");
    expect(onChange).toHaveBeenLastCalledWith("oppose", "2027-02-01 12:00:00+00");
  });
});

describe("the position edit form keeps the stamp it was opened on", () => {
  const position = (over: Partial<BillPosition> = {}): BillPosition =>
    ({
      clientId: null,
      clientName: null,
      lists: [],
      grade: "support",
      reason: "Alice's start",
      condition: null,
      draftId: null,
      tags: [],
      notes: null,
      setAt: "2027-02-01 10:00:00+00",
      setByName: "Alice",
      reviewDue: false,
      ...over,
    }) as BillPosition;
  type Props = { p: BillPosition; open: boolean; state: PositionFormState };
  const Snap = ({ p, open, state }: Props) => useEditSnapshot(p, open, state) as unknown as ReactNode;
  const snap = (props: Props) => settled(Snap, props) as unknown as ReturnType<typeof useEditSnapshot>;

  it("ignores a live refresh while open, so Bob's save is refused rather than overwritten", () => {
    const alice = position();
    expect(snap({ p: alice, open: false, state: null }).stamp).toBe("2027-02-01 10:00:00+00");
    // Alice opens the form and starts typing.
    const opened = snap({ p: alice, open: true, state: null });
    // Bob saves; live sync re-renders Alice's page with his position.
    const bob = position({ grade: "oppose", reason: "Bob's", setAt: "2027-02-01 10:05:00+00", setByName: "Bob" });
    const during = snap({ p: bob, open: true, state: null });
    expect(during.stamp).toBe("2027-02-01 10:00:00+00");
    expect(during.p).toBe(alice);
    // The form is not remounted, so what Alice typed stays.
    expect(during.n).toBe(opened.n);
  });

  it("moves the stamp only when the server answers a save or a refusal", () => {
    const alice = position();
    snap({ p: alice, open: true, state: null });
    const refused: PositionFormState = { ok: false, conflict: true, message: "Bob updated this position.", stamp: "2027-02-01 10:05:00+00" };
    expect(snap({ p: alice, open: true, state: refused }).stamp).toBe("2027-02-01 10:05:00+00");
    const saved: PositionFormState = { ok: true, message: "Position set to Support", stamp: "2027-02-01 10:06:00+00" };
    expect(snap({ p: alice, open: true, state: saved }).stamp).toBe("2027-02-01 10:06:00+00");
  });

  it("follows the page while closed, and starts afresh when opened again", () => {
    const alice = position();
    const first = snap({ p: alice, open: false, state: null });
    const bob = position({ grade: "oppose", setAt: "2027-02-01 10:05:00+00" });
    const after = snap({ p: bob, open: false, state: null });
    expect(after.stamp).toBe("2027-02-01 10:05:00+00");
    expect(after.p).toBe(bob);
    // A new form for the new position: its fields read Bob's values.
    expect(after.n).toBe(first.n + 1);
    expect(snap({ p: bob, open: true, state: null }).stamp).toBe("2027-02-01 10:05:00+00");
  });
});

describe("the draft's share confirm", () => {
  it("names the client and how many guests will read it before anything is sent", () => {
    const change = vi.fn(async () => ({ ok: true, status: "client" }));
    const props = { value: "draft", options: [], change, clientName: "Acme Health", guestCount: 2 };
    const menu = elements(settled(DraftStatusSelect, props)).find((e) => typeof e.props.onChange === "function")!;
    (menu.props.onChange as (v: string) => void)("client");
    const ask = elements(settled(DraftStatusSelect, props)).find((e) => e.type === ConfirmDialog)!;
    expect(ask.props.title).toBe("Share this draft with Acme Health?");
    expect(ask.props.detail).toContain("Shared with Acme Health client guests (currently 2 guests; future guests will also see this).");
    expect(change).not.toHaveBeenCalled();
  });
});
