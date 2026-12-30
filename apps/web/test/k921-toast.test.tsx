// K-921 (decision 0822): one actionable toast API. Plain toasts stay 2.2 seconds; an actionable
// toast stays 4.5 seconds and pauses while the pointer is over it or keyboard focus is inside it.
// A failed action stays available to retry, and the shared copy button confirms in the toast.
// K-1030 (decision 0901): the clock lives in ToastSurface and counts from when the toast is fully
// shown (after its 180 ms rise); the end starts a 140 ms exit, and the surface unmounts when the
// exit ends. The timing cases below wait for the rise and the exit around the same lifetimes.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ComponentProps, ReactElement, ReactNode } from "react";

type StateSlot = { kind: "state"; value: unknown };
type RefSlot = { kind: "ref"; current: unknown };
type EffectSlot = {
  kind: "effect";
  deps: unknown[] | undefined;
  cleanup?: () => void;
  pending?: { fn: () => void | (() => void); deps: unknown[] | undefined };
};

const rt = vi.hoisted(() => ({
  live: false,
  slots: [] as unknown[],
  index: 0,
  pending: [] as EffectSlot[],
  root: null as null | (() => ReactNode),
  props: null as unknown,
  busy: false,
  dirty: false,
  tree: null as ReactNode,
}));

vi.mock("react", async (orig) => {
  const real = await orig<typeof import("react")>();
  return {
    ...real,
    useState(init: unknown) {
      if (!rt.live) return real.useState(init);
      const i = rt.index++;
      let slot = rt.slots[i] as StateSlot | undefined;
      if (!slot) {
        slot = { kind: "state", value: typeof init === "function" ? (init as () => unknown)() : init };
        rt.slots[i] = slot;
      }
      const own = slot;
      return [
        own.value,
        (next: unknown) => {
          const value = typeof next === "function" ? (next as (prev: unknown) => unknown)(own.value) : next;
          if (Object.is(value, own.value)) return;
          own.value = value;
          if (rt.busy) rt.dirty = true;
          else draw();
        },
      ];
    },
    useRef(init: unknown) {
      if (!rt.live) return real.useRef(init);
      const i = rt.index++;
      let slot = rt.slots[i] as RefSlot | undefined;
      if (!slot) {
        slot = { kind: "ref", current: init };
        rt.slots[i] = slot;
      }
      return slot;
    },
    useLayoutEffect(fn: () => void | (() => void), deps?: unknown[]) {
      if (!rt.live) return real.useLayoutEffect(fn, deps);
      const i = rt.index++;
      let slot = rt.slots[i] as EffectSlot | undefined;
      if (!slot) {
        slot = { kind: "effect", deps: undefined };
        rt.slots[i] = slot;
      }
      slot.pending = { fn, deps };
      rt.pending.push(slot);
    },
    useEffect(fn: () => void | (() => void), deps?: unknown[]) {
      if (!rt.live) return real.useEffect(fn, deps);
      const i = rt.index++;
      let slot = rt.slots[i] as EffectSlot | undefined;
      if (!slot) {
        slot = { kind: "effect", deps: undefined };
        rt.slots[i] = slot;
      }
      slot.pending = { fn, deps };
      rt.pending.push(slot);
    },
  };
});

const { CopyButton, Toast, ToastSurface, TOAST_ACTION_MS, TOAST_ENTER_MS, TOAST_EXIT_MS, TOAST_MS, TOAST_SLACK_MS, showToast, toastNow } =
  await import("@/components/Toast");

/** The rise ends: the reading time starts. */
const risen = () => vi.advanceTimersByTime(TOAST_ENTER_MS);
/** The exit's timer fallback ends (no transitionend outside a browser). */
const exited = () => vi.advanceTimersByTime(TOAST_EXIT_MS + TOAST_SLACK_MS);
const phase = () => (rt.tree as ReactElement<Record<string, unknown>> | null)?.props["data-phase"];

function draw(): ReactNode {
  rt.busy = true;
  rt.index = 0;
  rt.pending = [];
  const tree = rt.root!();
  const pending = rt.pending;
  rt.pending = [];
  for (const slot of pending) {
    const next = slot.pending;
    if (!next) continue;
    const changed = slot.deps === undefined || next.deps === undefined || slot.deps.length !== next.deps.length || !slot.deps.every((v, i) => Object.is(v, next.deps![i]));
    if (changed) {
      slot.cleanup?.();
      const cleanup = next.fn();
      slot.cleanup = typeof cleanup === "function" ? cleanup : undefined;
      slot.deps = next.deps;
    }
    slot.pending = undefined;
  }
  rt.busy = false;
  rt.tree = tree;
  if (rt.dirty) {
    rt.dirty = false;
    return draw();
  }
  return tree;
}

function mount(props: ComponentProps<typeof ToastSurface>): ReactNode {
  rt.live = true;
  rt.props = props;
  rt.root = () => ToastSurface(rt.props as ComponentProps<typeof ToastSurface>);
  return draw();
}

/** New props for the mounted surface, as a parent's re-render gives them. */
function update(props: ComponentProps<typeof ToastSurface>): ReactNode {
  rt.props = props;
  return draw();
}

function unmount(): void {
  for (const slot of rt.slots) {
    const s = slot as Partial<EffectSlot>;
    if (s.kind === "effect") s.cleanup?.();
  }
  rt.live = false;
  rt.slots = [];
  rt.index = 0;
  rt.pending = [];
  rt.root = null;
  rt.props = null;
  rt.busy = false;
  rt.dirty = false;
  rt.tree = null;
}

function buttonIn(tree: ReactNode): ReactElement<Record<string, unknown>> | undefined {
  const visit = (node: ReactNode): ReactElement<Record<string, unknown>> | undefined => {
    if (Array.isArray(node)) {
      for (const child of node) {
        const found = visit(child);
        if (found) return found;
      }
      return undefined;
    }
    if (!node || typeof node !== "object" || !("props" in node)) return undefined;
    const el = node as ReactElement<Record<string, unknown>>;
    if (el.type === "button") return el;
    return visit(el.props.children as ReactNode);
  };
  return visit(tree);
}

beforeEach(() => {
  vi.useFakeTimers();
  unmount();
});

afterEach(() => {
  unmount();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the standardized toast", () => {
  it("renders a plain message without an action and keeps the 2.2-second default", () => {
    expect(TOAST_MS).toBe(2200);
    expect(TOAST_ACTION_MS).toBe(4500);
    const html = renderToStaticMarkup(<Toast message="Position set" />);
    expect(html).toContain('role="status"');
    expect(html).toContain("Position set");
    expect(html).not.toContain("toast-action");
    expect(html).not.toContain("<button");
  });

  it("renders an action label as a quiet button", () => {
    const html = renderToStaticMarkup(<Toast message="Removed" action={{ label: "Undo", onAction: () => undefined }} />);
    expect(html).toContain('<button type="button" class="toast-action js-only">Undo</button>');
  });

  it("stores an optional action on showToast and leaves plain toasts unchanged", () => {
    const onAction = () => undefined;
    showToast("Saved");
    expect(toastNow()).toEqual({ n: expect.any(Number), text: "Saved" });
    expect(toastNow()).not.toHaveProperty("action");
    showToast("Removed", { action: { label: "Undo", onAction } });
    const shown = toastNow();
    expect(shown?.text).toBe("Removed");
    expect(shown?.action?.label).toBe("Undo");
    expect(shown?.action?.onAction).toBe(onAction);
  });

  it("reads a plain toast for 2.2 seconds once fully shown, then leaves and unmounts after its exit", () => {
    const onDone = vi.fn();
    mount({ message: "Saved", onDone });
    risen();
    vi.advanceTimersByTime(TOAST_MS - 1);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(1);
    expect(phase()).toBe("out");
    expect(rt.tree).not.toBeNull();
    expect(onDone).not.toHaveBeenCalled();
    exited();
    expect(rt.tree).toBeNull();
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("keeps an actionable toast for 4.5 seconds, not 2.2", () => {
    mount({ message: "Removed", action: { label: "Undo", onAction: () => undefined } });
    risen();
    vi.advanceTimersByTime(TOAST_MS + 100);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(TOAST_ACTION_MS - TOAST_MS - 101);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(1);
    expect(phase()).toBe("out");
    exited();
    expect(rt.tree).toBeNull();
  });

  it("pauses while the pointer is over it and resumes with the time left", () => {
    const tree = mount({ message: "Removed", action: { label: "Undo", onAction: () => undefined } }) as ReactElement<Record<string, unknown>>;
    risen();
    vi.advanceTimersByTime(1000);
    (tree.props.onMouseEnter as () => void)();
    vi.advanceTimersByTime(10000);
    expect(phase()).toBeUndefined();
    (tree.props.onMouseLeave as () => void)();
    vi.advanceTimersByTime(3499);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(1);
    expect(phase()).toBe("out");
  });

  it("pauses while keyboard focus is inside it and resumes after focus leaves", () => {
    const tree = mount({ message: "Removed", action: { label: "Undo", onAction: () => undefined } }) as ReactElement<Record<string, unknown>>;
    risen();
    vi.advanceTimersByTime(500);
    (tree.props.onFocus as () => void)();
    vi.advanceTimersByTime(10000);
    expect(rt.tree).not.toBeNull();
    (tree.props.onBlur as (e: { currentTarget: { contains: () => boolean }; relatedTarget: null }) => void)({
      currentTarget: { contains: () => false },
      relatedTarget: null,
    });
    vi.advanceTimersByTime(3999);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(1);
    expect(phase()).toBe("out");
  });

  it("runs the action once for a double click and dismisses after it finishes", async () => {
    let release!: () => void;
    const onAction = vi.fn(() => new Promise<void>((resolve) => (release = resolve)));
    const onDone = vi.fn();
    mount({ message: "Removed", action: { label: "Undo", onAction }, onDone });
    const button = buttonIn(rt.tree)!;
    const click = button.props.onClick as () => void;
    click();
    click();
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(buttonIn(rt.tree)?.props.disabled).toBe(true);
    release();
    await Promise.resolve();
    await Promise.resolve();
    expect(phase()).toBe("out");
    exited();
    expect(rt.tree).toBeNull();
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("keeps a failed action on screen, re-enabled, with its full time to retry", async () => {
    const onAction = vi
      .fn<() => Promise<void>>()
      .mockRejectedValueOnce(new Error("denied"))
      .mockResolvedValueOnce(undefined);
    mount({ message: "Removed", action: { label: "Undo", onAction } });
    risen();
    (buttonIn(rt.tree)!.props.onClick as () => void)();
    await Promise.resolve();
    await Promise.resolve();
    expect(rt.tree).not.toBeNull();
    expect(buttonIn(rt.tree)?.props.disabled).toBe(false);
    vi.advanceTimersByTime(TOAST_ACTION_MS - 1);
    expect(phase()).toBeUndefined();
    (buttonIn(rt.tree)!.props.onClick as () => void)();
    await Promise.resolve();
    await Promise.resolve();
    expect(onAction).toHaveBeenCalledTimes(2);
    expect(phase()).toBe("out");
    exited();
    expect(rt.tree).toBeNull();
  });

  it("keeps a toast alive while its action promise is pending beyond 4.5 seconds, then dismisses on success", async () => {
    let release!: () => void;
    const onAction = vi.fn(() => new Promise<void>((resolve) => (release = resolve)));
    mount({ message: "Removed", action: { label: "Undo", onAction } });
    (buttonIn(rt.tree)!.props.onClick as () => void)();
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(buttonIn(rt.tree)?.props.disabled).toBe(true);
    vi.advanceTimersByTime(TOAST_ACTION_MS + 5000);
    expect(rt.tree).not.toBeNull();
    expect(buttonIn(rt.tree)?.props.disabled).toBe(true);
    release();
    await Promise.resolve();
    await Promise.resolve();
    exited();
    expect(rt.tree).toBeNull();
  });

  it("restores the full 4.5-second retry interval when a slow pending action rejects", async () => {
    let reject!: (error: Error) => void;
    const onAction = vi.fn(() => new Promise<void>((_resolve, fail) => (reject = fail)));
    mount({ message: "Removed", action: { label: "Undo", onAction } });
    risen();
    (buttonIn(rt.tree)!.props.onClick as () => void)();
    vi.advanceTimersByTime(TOAST_ACTION_MS + 3000);
    expect(rt.tree).not.toBeNull();
    reject(new Error("denied"));
    await Promise.resolve();
    await Promise.resolve();
    expect(rt.tree).not.toBeNull();
    expect(buttonIn(rt.tree)?.props.disabled).toBe(false);
    vi.advanceTimersByTime(TOAST_ACTION_MS - 1);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(1);
    expect(phase()).toBe("out");
  });

  it("stays on screen while an action is pending even if the pointer leaves", async () => {
    let release!: () => void;
    const onAction = vi.fn(() => new Promise<void>((resolve) => (release = resolve)));
    const tree = mount({
      message: "Removed",
      action: { label: "Undo", onAction },
    }) as ReactElement<Record<string, unknown>>;
    (tree.props.onMouseEnter as () => void)();
    (buttonIn(rt.tree)!.props.onClick as () => void)();
    const updated = rt.tree as ReactElement<Record<string, unknown>>;
    (updated.props.onMouseLeave as () => void)();
    vi.advanceTimersByTime(TOAST_ACTION_MS + 5000);
    expect(rt.tree).not.toBeNull();
    release();
    await Promise.resolve();
    await Promise.resolve();
    exited();
    expect(rt.tree).toBeNull();
  });
});

describe("K-1030: the toast moves like the rest of the site", () => {
  type El = ReactElement<Record<string, unknown>>;
  const items = () => ((rt.tree as El).props.children as El[]).filter(Boolean);
  const words = (item: El) => ((item.props.children as El[])[0]!.props.children as string);

  it("does not count the rise as reading time", () => {
    mount({ message: "Saved" });
    vi.advanceTimersByTime(TOAST_ENTER_MS + TOAST_MS - 1);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(1);
    expect(phase()).toBe("out");
  });

  it("replaces a shown toast on the one surface: the old words fade over the new, and the time restarts", () => {
    const onDone = vi.fn();
    mount({ message: "Saved", seq: 1, onDone });
    risen();
    vi.advanceTimersByTime(1500);
    update({ message: "Citation copied", seq: 2, onDone });
    const [old, now] = items();
    expect(old!.props["data-old"]).toBe("");
    expect(old!.props["aria-hidden"]).toBe("true");
    expect(old!.props.inert).toBe(true);
    expect(words(old!)).toBe("Saved");
    expect(now!.props["data-old"]).toBeUndefined();
    expect(words(now!)).toBe("Citation copied");
    vi.advanceTimersByTime(TOAST_ENTER_MS + TOAST_SLACK_MS);
    expect(items()).toHaveLength(1);
    vi.advanceTimersByTime(TOAST_MS - TOAST_SLACK_MS - 1);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(1);
    expect(phase()).toBe("out");
    exited();
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("turns an exiting toast round when another arrives, without unmounting or calling onDone", () => {
    const onDone = vi.fn();
    mount({ message: "Saved", seq: 1, onDone });
    risen();
    vi.advanceTimersByTime(TOAST_MS + 60);
    expect(phase()).toBe("out");
    update({ message: "Removed", seq: 2, onDone });
    expect(rt.tree).not.toBeNull();
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(TOAST_EXIT_MS + TOAST_SLACK_MS);
    expect(rt.tree).not.toBeNull();
    expect(onDone).not.toHaveBeenCalled();
    vi.advanceTimersByTime(TOAST_ENTER_MS + TOAST_MS - TOAST_EXIT_MS - TOAST_SLACK_MS - 1);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(1);
    expect(phase()).toBe("out");
  });

  it("says the same words again as a new line, with a 4 px nudge of the whole toast, so a second copy is noticed and announced", () => {
    mount({ message: "Citation copied", seq: 1 });
    risen();
    const first = items()[0]!.key;
    update({ message: "Citation copied", seq: 2 });
    const now = items();
    expect(now).toHaveLength(1);
    expect(now[0]!.key).not.toBe(first);
    // The words have no fade of their own; the box carries the cue, and each repeat starts it afresh.
    expect(now[0]!.props["data-again"]).toBeUndefined();
    expect((rt.tree as El).props["data-again"]).toBe("a");
    update({ message: "Citation copied", seq: 3 });
    expect((rt.tree as El).props["data-again"]).toBe("b");
  });

  it("lets words arrive with the box while it is still rising: no cross-fade and no nudge (K-1030 review flicker)", () => {
    mount({ message: "Citation copied", seq: 1 });
    vi.advanceTimersByTime(TOAST_ENTER_MS / 2);
    update({ message: "Citation copied", seq: 2 });
    expect(items()).toHaveLength(1);
    expect((rt.tree as El).props["data-again"]).toBeUndefined();
    update({ message: "Saved", seq: 3 });
    expect(items()).toHaveLength(1);
    expect(items()[0]!.props["data-old"]).toBeUndefined();
    expect(words(items()[0]!)).toBe("Saved");
  });

  it("lets new words arrive with the box when they turn an exit round", () => {
    mount({ message: "Saved", seq: 1 });
    risen();
    vi.advanceTimersByTime(TOAST_MS + 40);
    update({ message: "Removed", seq: 2 });
    expect(items()).toHaveLength(1);
    expect(words(items()[0]!)).toBe("Removed");
  });

  it("is no live region itself when the host shows it, and is the page's status when the server drew it", () => {
    mount({ message: "Saved" });
    expect((rt.tree as El).props.role).toBeUndefined();
    unmount();
    mount({ message: "Saved", page: true });
    expect((rt.tree as El).props.role).toBe("status");
  });

  it("stops holding the clock when Undo, clicked under the pointer, is replaced by its plain Restored", async () => {
    let release!: () => void;
    const onAction = vi.fn(() => {
      update({ message: "Restored 2 bills.", seq: 2 });
      return new Promise<void>((resolve) => (release = resolve));
    });
    mount({ message: "Removed 2 bills from the list.", seq: 1, action: { label: "Undo", onAction } });
    risen();
    ((rt.tree as El).props.onMouseEnter as () => void)();
    (buttonIn(rt.tree)!.props.onClick as () => void)();
    release();
    await Promise.resolve();
    await Promise.resolve();
    // The pointer has not left: the plain toast still reads for its 2.2 seconds and goes.
    vi.advanceTimersByTime(TOAST_ENTER_MS + TOAST_MS);
    expect(phase()).toBe("out");
  });

  it("brings an actionable toast back when keyboard focus arrives during its exit", () => {
    const onAction = vi.fn();
    mount({ message: "Removed", action: { label: "Undo", onAction } });
    risen();
    vi.advanceTimersByTime(TOAST_ACTION_MS);
    expect(phase()).toBe("out");
    ((rt.tree as El).props.onFocus as () => void)();
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(20000);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(TOAST_ENTER_MS);
    (buttonIn(rt.tree)!.props.onClick as () => void)();
    expect(onAction).toHaveBeenCalledTimes(1);
  });

  it("leaves with its exit when the parent clears the message", () => {
    mount({ message: "Position set to support" });
    risen();
    update({ message: undefined });
    expect(phase()).toBe("out");
    exited();
    expect(rt.tree).toBeNull();
  });

  it("calls onDone once when the exit's transitionend and its timer fallback both arrive", () => {
    const onDone = vi.fn();
    mount({ message: "Saved", onDone });
    risen();
    vi.advanceTimersByTime(TOAST_MS);
    const el = rt.tree as El;
    const target = {};
    (el.props.onTransitionEnd as (e: unknown) => void)({ target, currentTarget: target, propertyName: "opacity" });
    exited();
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(rt.tree).toBeNull();
  });

  it("ignores a child's transitionend, such as the words' fade", () => {
    mount({ message: "Saved" });
    risen();
    vi.advanceTimersByTime(TOAST_MS);
    (( rt.tree as El).props.onTransitionEnd as (e: unknown) => void)({ target: {}, currentTarget: {}, propertyName: "opacity" });
    expect(rt.tree).not.toBeNull();
  });

  it("brings an actionable toast back when hovered during its exit, with its full time", () => {
    mount({ message: "Removed", action: { label: "Undo", onAction: () => undefined } });
    risen();
    vi.advanceTimersByTime(TOAST_ACTION_MS + 40);
    expect(phase()).toBe("out");
    ((rt.tree as El).props.onMouseEnter as () => void)();
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(20000);
    expect(phase()).toBeUndefined();
    ((rt.tree as El).props.onMouseLeave as () => void)();
    vi.advanceTimersByTime(TOAST_ACTION_MS - 1);
    expect(phase()).toBeUndefined();
    vi.advanceTimersByTime(1);
    expect(phase()).toBe("out");
  });

  it("lets a plain toast leave even if the pointer passes over it", () => {
    mount({ message: "Saved" });
    risen();
    vi.advanceTimersByTime(TOAST_MS);
    ((rt.tree as El).props.onMouseEnter as () => void)();
    expect(phase()).toBe("out");
    exited();
    expect(rt.tree).toBeNull();
  });

  it("takes no click on its action while it is on its way out", () => {
    const onAction = vi.fn();
    mount({ message: "Removed", action: { label: "Undo", onAction } });
    risen();
    vi.advanceTimersByTime(TOAST_ACTION_MS);
    expect(phase()).toBe("out");
    expect((rt.tree as El).props["data-actionable"]).toBe("");
    (buttonIn(rt.tree)!.props.onClick as () => void)();
    expect(onAction).not.toHaveBeenCalled();
  });

  it("keeps the toast an action shows for itself (Undo says Restored) on screen for its own time", async () => {
    let release!: () => void;
    const onAction = vi.fn(() => {
      update({ message: "Restored 2 bills.", seq: 2 });
      return new Promise<void>((resolve) => (release = resolve));
    });
    mount({ message: "Removed 2 bills from the list.", seq: 1, action: { label: "Undo", onAction } });
    risen();
    (buttonIn(rt.tree)!.props.onClick as () => void)();
    release();
    await Promise.resolve();
    await Promise.resolve();
    expect(phase()).toBeUndefined();
    expect(words(items().at(-1)!)).toBe("Restored 2 bills.");
  });

  it("takes ?done= out of the address and marks the history entry, so Back does not show it again", () => {
    const replaceState = vi.fn();
    vi.stubGlobal("window", {
      location: { href: "https://kestrel.test/w/acme/history?done=Removed%20from%20history&tab=2#list" },
      history: { state: { __NA: true }, replaceState },
      matchMedia: () => ({ matches: false }),
    });
    mount({ message: "Removed from history", page: true });
    expect(replaceState).toHaveBeenCalledWith({ __NA: true, kToast: "Removed from history" }, "", "/w/acme/history?tab=2#list");
  });

  it("does not move under reduced motion: no rise to wait for, and the exit ends at once", () => {
    vi.stubGlobal("window", { matchMedia: () => ({ matches: true }) });
    mount({ message: "Saved" });
    vi.advanceTimersByTime(0);
    vi.advanceTimersByTime(TOAST_MS);
    expect(phase()).toBe("out");
    // A zero-delay timer set inside a fake-timer tick runs 1 ms later.
    vi.advanceTimersByTime(1);
    expect(rt.tree).toBeNull();
  });
});

describe("the shared copy control", () => {
  it("renders a quiet button and confirms through the toast", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const html = renderToStaticMarkup(<CopyButton text="nora@example.org" label="Copy email" done="Email address copied" />);
    expect(html).toContain('<button type="button" class="btn link small js-only copy-btn">Copy email</button>');
    const tree = CopyButton({ text: "nora@example.org", label: "Copy email", done: "Email address copied" }) as ReactElement<Record<string, unknown>>;
    await (tree.props.onClick as () => Promise<void>)();
    expect(writeText).toHaveBeenCalledWith("nora@example.org");
    expect(toastNow()?.text).toBe("Email address copied");
  });

  it("names a failed copy in the toast", async () => {
    vi.stubGlobal("navigator", { clipboard: { writeText: async () => Promise.reject(new Error("denied")) } });
    const tree = CopyButton({ text: "555-0100", label: "Copy phone", done: "Phone number copied" }) as ReactElement<Record<string, unknown>>;
    await (tree.props.onClick as () => Promise<void>)();
    expect(toastNow()?.text).toBe("Could not copy to the clipboard");
  });
});
