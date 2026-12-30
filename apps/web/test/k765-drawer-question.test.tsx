// K-765: a question chosen in the search dialog rides along with the open. The drawer puts it in the
// input for the reader to send; it never runs a turn on its own, ready or not, so searching spends no
// key. Signed out or with no model, the question still waits in the input, so nothing is lost.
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

const saved = vi.hoisted(() => ({ key: null as null | { provider: "anthropic"; model: string; key: string } }));
const ran = vi.hoisted(() => vi.fn(async () => ({ status: "done" as const })));

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));
vi.mock("@/lib/ai/client/keys", () => ({ getKey: () => saved.key }));
vi.mock("@/lib/assistant/client/turn", async (orig) => ({
  ...(await orig<object>()),
  runAssistantTurn: ran,
}));

const { Drawer } = await import("@/components/assistant/Drawer");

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

/** The view element the drawer hands its state to. */
function view(tree: ReactNode): ReactElement<Record<string, unknown>> {
  const found = elements(tree).find((el) => Array.isArray(el.props.turns) && "question" in el.props);
  if (!found) throw new Error("no drawer view");
  return found;
}

const KEY = { provider: "anthropic" as const, model: "claude-haiku-5-5", key: "sk-test" };

beforeEach(() => {
  h.reset();
  ran.mockClear();
  saved.key = null;
  vi.stubGlobal("HTMLElement", class {});
  vi.stubGlobal("window", {
    scrollX: 0,
    scrollY: 0,
    scrollTo: () => undefined,
    location: { pathname: "/bills", search: "" },
    matchMedia: () => ({ matches: true }),
  });
  vi.stubGlobal("document", {
    cookie: "",
    activeElement: null,
    querySelector: () => null,
    documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the drawer's first question", () => {
  it("fills the input but never sends on its own when the reader is ready", () => {
    saved.key = KEY;
    vi.stubGlobal("document", {
      cookie: "sb-test-auth-token=1",
      activeElement: null,
      querySelector: () => null,
      documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
    });
    render(Drawer, { id: "ask", onClose: () => undefined, initialQuestion: "who voted on HB 1000" });
    runEffects();
    const tree = render(Drawer, { id: "ask", onClose: () => undefined, initialQuestion: "who voted on HB 1000" });
    runEffects();
    expect(ran).not.toHaveBeenCalled();
    expect(view(tree).props.state).toBe("ready");
    expect(view(tree).props.question).toBe("who voted on HB 1000");
  });

  it("keeps the question in the input when signed out", () => {
    render(Drawer, { id: "ask", onClose: () => undefined, initialQuestion: "who voted" });
    runEffects();
    const tree = render(Drawer, { id: "ask", onClose: () => undefined, initialQuestion: "who voted" });
    runEffects();
    expect(ran).not.toHaveBeenCalled();
    expect(view(tree).props.state).toBe("signed_out");
    expect(view(tree).props.question).toBe("who voted");
  });

  it("keeps the question in the input when no model is set up", async () => {
    vi.stubGlobal("document", {
      cookie: "sb-test-auth-token=1",
      activeElement: null,
      querySelector: () => null,
      documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
    });
    render(Drawer, { id: "ask", onClose: () => undefined, initialQuestion: "who voted" });
    runEffects();
    // K-769: the availability probe is async; no LanguageModel is stubbed, so it answers
    // "unavailable" and today's no_model wall stands.
    for (let i = 0; i < 12; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
    const tree = render(Drawer, { id: "ask", onClose: () => undefined, initialQuestion: "who voted" });
    runEffects();
    expect(ran).not.toHaveBeenCalled();
    expect(view(tree).props.state).toBe("no_model");
    expect(view(tree).props.question).toBe("who voted");
  });

  it("opens with an empty input when no question came with it", () => {
    saved.key = KEY;
    vi.stubGlobal("document", {
      cookie: "sb-test-auth-token=1",
      activeElement: null,
      querySelector: () => null,
      documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
    });
    render(Drawer, { id: "ask", onClose: () => undefined });
    runEffects();
    const tree = render(Drawer, { id: "ask", onClose: () => undefined });
    runEffects();
    expect(ran).not.toHaveBeenCalled();
    expect(view(tree).props.question).toBe("");
  });
});
