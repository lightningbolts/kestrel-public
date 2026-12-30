// K-765: one window event opens the Ask Kestrel drawer from anywhere. The search dialog and the
// bills page dispatch it; HeaderCapsule hears it and opens the same lazy drawer its own button
// opens, passing the question through.
import type { ReactElement, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Slot = { value: unknown };
type Effect = { deps?: unknown[]; cleanup?: void | (() => void) };

const h = {
  on: false,
  slots: [] as Slot[],
  memos: [] as { deps?: unknown[]; value: unknown }[],
  callbacks: [] as { deps?: unknown[]; fn: unknown }[],
  effects: [] as Effect[],
  at: 0,
  mAt: 0,
  cAt: 0,
  eAt: 0,
  pending: [] as (() => void)[],
  reset() {
    this.slots = [];
    this.memos = [];
    this.callbacks = [];
    this.effects = [];
    this.at = 0;
    this.mAt = 0;
    this.cAt = 0;
    this.eAt = 0;
    this.pending = [];
  },
};

function changed(next?: unknown[], prev?: unknown[]): boolean {
  if (!prev || !next || next.length !== prev.length) return true;
  return next.some((value, i) => !Object.is(value, prev[i]));
}

function mockReact(real: Record<string, unknown>): Record<string, unknown> {
  const when =
    <F extends (...a: never[]) => unknown>(name: string, fake: F) =>
    (...args: Parameters<F>) =>
      h.on ? fake(...args) : (real[name] as F)(...args);
  const effect =
    (fake: (fn: () => void | (() => void), deps?: unknown[]) => void) =>
    (fn: () => void | (() => void), deps?: unknown[]) => {
      if (!h.on) return fake(fn, deps);
      const i = h.eAt++;
      const prev = h.effects[i];
      if (prev && !changed(deps, prev.deps)) return;
      prev?.cleanup?.();
      h.effects[i] = { deps };
      h.pending.push(() => {
        h.effects[i]!.cleanup = fn();
      });
    };
  return {
    ...real,
    useState: when("useState", (init: unknown) => {
      const i = h.at++;
      if (!h.slots[i]) h.slots[i] = { value: typeof init === "function" ? (init as () => unknown)() : init };
      const slot = h.slots[i]!;
      return [
        slot.value,
        (value: unknown) => {
          slot.value = typeof value === "function" ? (value as (p: unknown) => unknown)(slot.value) : value;
        },
      ];
    }),
    useRef: when("useRef", (init: unknown) => {
      const i = h.at++;
      if (!h.slots[i]) h.slots[i] = { value: { current: init } };
      return h.slots[i]!.value;
    }),
    useMemo: when("useMemo", (fn: () => unknown, deps?: unknown[]) => {
      const i = h.mAt++;
      const prev = h.memos[i];
      if (prev && !changed(deps, prev.deps)) return prev.value;
      const value = fn();
      h.memos[i] = { deps, value };
      return value;
    }),
    useCallback: when("useCallback", (fn: unknown, deps?: unknown[]) => {
      const i = h.cAt++;
      const prev = h.callbacks[i];
      if (prev && !changed(deps, prev.deps)) return prev.fn;
      h.callbacks[i] = { deps, fn };
      return fn;
    }),
    useEffect: when("useEffect", effect((fn) => void fn())),
    useLayoutEffect: when("useLayoutEffect", effect((fn) => void fn())),
    useId: when("useId", () => ":k765:"),
    useContext: when("useContext", (ctx: { _currentValue?: unknown }) => ctx._currentValue),
    useSyncExternalStore: when("useSyncExternalStore", (_s: unknown, client: () => unknown) => client()),
  };
}

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));
vi.mock("@/components/assistant/Drawer", () => ({ Drawer: () => null }));

const { HeaderCapsule } = await import("@/components/assistant/HeaderCapsule");
const { DrawerShell } = await import("@/components/assistant/DrawerShell");
const { openAsk } = await import("@/lib/assistant/open");
const { ASK_HEADER_COPY } = await import("@/lib/assistant/client/copy");

function render<P>(component: (props: P) => ReactNode, props: P): ReactNode {
  h.on = true;
  h.at = 0;
  h.mAt = 0;
  h.cAt = 0;
  h.eAt = 0;
  h.pending = [];
  try {
    return component(props);
  } finally {
    h.on = false;
  }
}

function runEffects(): void {
  const pending = h.pending;
  h.pending = [];
  for (const run of pending) run();
}

function elements(node: ReactNode): ReactElement<Record<string, unknown>>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (typeof node !== "object" || node === null || !("props" in node)) return [];
  const element = node as ReactElement<Record<string, unknown>>;
  return [element, ...elements(element.props.children as ReactNode)];
}

type Listener = (event: FakeEvent) => void;
class FakeEvent {
  detail?: { question?: string };
  constructor(
    public type: string,
    init?: { detail?: { question?: string } },
  ) {
    this.detail = init?.detail;
  }
}
class FakeWindow {
  listeners = new Map<string, Set<Listener>>();
  focused = vi.fn();
  addEventListener(type: string, listener: Listener) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)!.add(listener);
  }
  removeEventListener(type: string, listener: Listener) {
    this.listeners.get(type)?.delete(listener);
  }
  dispatchEvent(event: FakeEvent) {
    for (const listener of this.listeners.get(event.type) ?? []) listener(event);
    return true;
  }
  requestAnimationFrame(fn: () => void) {
    fn();
    return 1;
  }
}

let win: FakeWindow;

beforeEach(() => {
  h.reset();
  win = new FakeWindow();
  vi.stubGlobal("window", win);
  vi.stubGlobal("CustomEvent", FakeEvent);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("openAsk", () => {
  it("dispatches kestrel:ask with the question, and without one when none is given", () => {
    const seen: Array<{ question?: string } | undefined> = [];
    win.addEventListener("kestrel:ask", (event) => seen.push((event as FakeEvent).detail));
    openAsk("who voted on HB 1000");
    openAsk();
    expect(seen).toEqual([{ question: "who voted on HB 1000" }, { question: undefined }]);
  });
});

describe("HeaderCapsule hears the event", () => {
  it("opens the lazy drawer at once and passes the question when the chunk arrives", async () => {
    let tree = render(HeaderCapsule, {});
    runEffects();
    expect(win.listeners.get("kestrel:ask")?.size).toBe(1);

    win.dispatchEvent(new FakeEvent("kestrel:ask", { detail: { question: "who voted on HB 1000" } }));
    // The first commit shows the shell while the lazy chunk loads.
    tree = render(HeaderCapsule, {});
    runEffects();
    expect(elements(tree).some((el) => el.type === DrawerShell)).toBe(true);

    // The chunk arrives; the real drawer takes the question.
    for (let i = 0; i < 50 && elements(tree).some((el) => el.type === DrawerShell); i++) {
      await new Promise((resolve) => setTimeout(resolve, 2));
      tree = render(HeaderCapsule, {});
      runEffects();
    }
    expect(elements(tree).some((el) => el.type === DrawerShell)).toBe(false);
    const drawer = elements(tree).find((el) => el.props.id === "ask-kestrel-drawer");
    expect(drawer?.props.initialQuestion).toBe("who voted on HB 1000");
  });

  it("opens with no question when the event carries none", async () => {
    let tree = render(HeaderCapsule, {});
    runEffects();
    win.dispatchEvent(new FakeEvent("kestrel:ask", {}));
    tree = render(HeaderCapsule, {});
    runEffects();
    for (let i = 0; i < 50 && elements(tree).some((el) => el.type === DrawerShell); i++) {
      await new Promise((resolve) => setTimeout(resolve, 2));
      tree = render(HeaderCapsule, {});
      runEffects();
    }
    const drawer = elements(tree).find((el) => el.props.id === "ask-kestrel-drawer");
    expect(drawer?.type).not.toBe(DrawerShell);
    expect(drawer?.props.initialQuestion).toBeUndefined();
  });

  it("still returns focus to the Ask button on close", async () => {
    let tree = render(HeaderCapsule, {});
    runEffects();
    win.dispatchEvent(new FakeEvent("kestrel:ask", { detail: { question: "who voted" } }));
    tree = render(HeaderCapsule, {});
    runEffects();
    for (let i = 0; i < 50 && elements(tree).some((el) => el.type === DrawerShell); i++) {
      await new Promise((resolve) => setTimeout(resolve, 2));
      tree = render(HeaderCapsule, {});
      runEffects();
    }
    const askButton = elements(tree).find((el) => el.props.buttonRef);
    const buttonRef = askButton!.props.buttonRef as { current: unknown };
    const focus = vi.fn();
    buttonRef.current = { focus };
    const drawer = elements(tree).find((el) => el.props.id === "ask-kestrel-drawer");
    (drawer!.props.onClose as () => void)();
    expect(focus).toHaveBeenCalledWith({ preventScroll: true });
    expect(ASK_HEADER_COPY.title).toBe("Ask Kestrel");
  });
});
