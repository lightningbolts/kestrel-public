// K-766 review: the on-device loop's lazy chunk can fail to load. The drawer must show the turn's
// failed line, stop running, leave the composer usable, and take the question back out of the
// conversation, exactly as a thrown turn does. This file has its own module registry: its mock of
// `@/lib/assistant/onDevice` throws on the first import and answers the next one.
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
    useId: when("useId", () => ":k766-import:"),
    useContext: when("useContext", (ctx: { _currentValue?: unknown }) => ctx._currentValue),
    useSyncExternalStore: when("useSyncExternalStore", (_s: unknown, client: () => unknown) => client()),
  };
}

type Saved = { provider: "anthropic"; model: string; key: string };
type Call = { input: Record<string, unknown>; deps: Record<string, unknown> };

const saved = vi.hoisted(() => ({ key: null as Saved | null, onDevice: false }));
const od = vi.hoisted(() => ({
  fail: true,
  calls: [] as Call[],
  run: null as null | ((input: Record<string, unknown>, deps: Record<string, unknown>) => Promise<unknown>),
}));

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));
vi.mock("@/lib/ai/client/keys", () => ({ getKey: () => saved.key }));
vi.mock("@/lib/assistant/client/turn", async (orig) => ({
  ...(await orig<object>()),
  runAssistantTurn: async () => ({ status: "done" as const }),
}));
// The first dynamic import rejects, like a chunk that failed to load. The next one answers.
vi.mock("@/lib/assistant/onDevice", () => {
  if (od.fail) {
    od.fail = false;
    throw new Error("Failed to fetch dynamically imported module");
  }
  return {
    runOnDeviceTurn: async (input: Record<string, unknown>, deps: Record<string, unknown>) => {
      od.calls.push({ input, deps });
      if (!od.run) throw new Error("no on-device stub");
      return od.run(input, deps);
    },
  };
});

const { Drawer } = await import("@/components/assistant/Drawer");
const { ON_DEVICE_COPY } = await import("@/lib/assistant/client/copy");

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

type ViewProps = Record<string, unknown> & {
  state: string;
  turns: Record<string, unknown>[];
  onSubmit: (text?: string, fromClick?: boolean) => void;
};

function view(tree: ReactNode): ReactElement<ViewProps> {
  const found = elements(tree).find((el) => Array.isArray(el.props.turns) && "question" in el.props);
  if (!found) throw new Error("no drawer view");
  return found as unknown as ReactElement<ViewProps>;
}

/** Enough turns of the event loop for the dynamic import, the stubbed turn, and the save. */
async function settle(): Promise<void> {
  for (let i = 0; i < 12; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

const CHECKS = {
  ok: true,
  nonEmpty: true,
  links: { checked: 1, unverified: [] },
  numbers: { checked: 1, missing: [] },
  voteWords: false,
};

function done(over: Record<string, unknown> = {}) {
  return {
    status: "done",
    answer: "See [HB 1000](/bills/wa/2025-2026/hb-1000).",
    checks: CHECKS,
    steps: ["Read a bill"],
    sources: ["/bills/wa/2025-2026/hb-1000"],
    model: "chrome-built-in",
    mode: "on_device",
    limited: true,
    availability: "available",
    ...over,
  };
}

function mount() {
  const props = { id: "ask", onClose: () => undefined };
  render(Drawer, props);
  runEffects();
  return render(Drawer, props);
}

beforeEach(() => {
  h.reset();
  od.calls.length = 0;
  od.run = null;
  saved.key = null;
  saved.onDevice = true;
  vi.stubGlobal("HTMLElement", class {});
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ id: "11111111-1111-4111-8111-111111111111" })));
  vi.stubGlobal("window", {
    scrollX: 0,
    scrollY: 0,
    scrollTo: () => undefined,
    location: { pathname: "/bills", search: "", origin: "https://kestrel.test" },
    matchMedia: () => ({ matches: false }),
    localStorage: { getItem: (key: string) => (key === "kestrel.ai.onDevice" ? "1" : null) },
  });
  vi.stubGlobal("document", {
    cookie: "sb-test-auth-token=1",
    activeElement: null,
    querySelector: () => null,
    documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("a lazy chunk that fails to load", () => {
  it("shows the failed line, leaves nothing running, and sends no dangling user message", async () => {
    od.run = async () => done();

    let tree = mount();
    view(tree).props.onSubmit("first", true);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    const turn = (view(tree).props.turns as Record<string, unknown>[])[0]!;
    expect(turn.running).toBe(false);
    expect(turn.outcome).toEqual({ line: ON_DEVICE_COPY.failed, action: "settings" });
    expect(view(tree).props.state).toBe("ready");
    expect(view(tree).props.question).toBe("");

    view(tree).props.onSubmit("second", true);
    await settle();
    expect(od.calls).toHaveLength(1);
    expect(od.calls[0]!.input.history).toEqual([]);
  });
});
