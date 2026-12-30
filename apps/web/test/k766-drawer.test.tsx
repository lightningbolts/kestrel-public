// K-766: the drawer's on-device mode. A saved key keeps the BYOK path byte for byte; with no key
// and the account switch on, the loop is imported on the first send and only a click on Send, Try
// again, or Download may allow the one-time model download. The same events feed the same view, and
// a stopped turn leaves the conversation free of a dangling user message.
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
    useId: when("useId", () => ":k766:"),
    useContext: when("useContext", (ctx: { _currentValue?: unknown }) => ctx._currentValue),
    useSyncExternalStore: when("useSyncExternalStore", (_s: unknown, client: () => unknown) => client()),
  };
}

type Saved = { provider: "anthropic"; model: string; key: string };
type Call = { input: Record<string, unknown>; deps: Record<string, unknown> };

const saved = vi.hoisted(() => ({ key: null as Saved | null, onDevice: false }));
const byok = vi.hoisted(() => vi.fn(async () => ({ status: "done" as const })));
const od = vi.hoisted(() => ({
  loads: 0,
  calls: [] as Call[],
  run: null as null | ((input: Record<string, unknown>, deps: Record<string, unknown>) => Promise<unknown>),
}));

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));
vi.mock("@/lib/ai/client/keys", () => ({ getKey: () => saved.key }));
vi.mock("@/lib/assistant/client/turn", async (orig) => ({
  ...(await orig<object>()),
  runAssistantTurn: byok,
}));
vi.mock("@/lib/assistant/onDevice", () => {
  od.loads += 1;
  return {
    runOnDeviceTurn: async (input: Record<string, unknown>, deps: Record<string, unknown>) => {
      od.calls.push({ input, deps });
      if (!od.run) throw new Error("no on-device stub");
      return od.run(input, deps);
    },
  };
});

const { Drawer } = await import("@/components/assistant/Drawer");
const { DrawerView } = await import("@/components/assistant/DrawerView");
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
  onDownloadQuestion: (question: string) => void;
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

const KEY: Saved = { provider: "anthropic", model: "claude-haiku-5-5", key: "sk-test" };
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

function stopped(reason: string) {
  return done({ status: "stopped", stopped: reason, answer: undefined, checks: undefined });
}

function signedIn() {
  vi.stubGlobal("document", {
    cookie: "sb-test-auth-token=1",
    activeElement: null,
    querySelector: () => null,
    documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
  });
}

function mount(over: Record<string, unknown> = {}) {
  const props = { id: "ask", onClose: () => undefined, ...over };
  render(Drawer, props);
  runEffects();
  return render(Drawer, props);
}

beforeEach(() => {
  h.reset();
  byok.mockClear();
  od.calls.length = 0;
  od.run = null;
  saved.key = null;
  saved.onDevice = false;
  vi.stubGlobal("HTMLElement", class {});
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ id: "11111111-1111-4111-8111-111111111111" })));
  vi.stubGlobal("window", {
    scrollX: 0,
    scrollY: 0,
    scrollTo: () => undefined,
    location: { pathname: "/bills", search: "", origin: "https://kestrel.test" },
    matchMedia: () => ({ matches: false }),
    localStorage: { getItem: (key: string) => (key === "kestrel.ai.onDevice" && saved.onDevice ? "1" : null) },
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

describe("which mode the drawer uses", () => {
  it("never loads the loop in BYOK mode, and loads it on the first on-device send", async () => {
    saved.key = KEY;
    saved.onDevice = true; // A saved key wins over the switch.
    signedIn();
    expect(od.loads).toBe(0);

    let tree = mount();
    expect(view(tree).props.state).toBe("ready");
    view(tree).props.onSubmit("How did HB 1000 vote?", true);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(byok).toHaveBeenCalledTimes(1);
    expect(od.loads).toBe(0);
    expect(od.calls).toHaveLength(0);

    h.reset();
    saved.key = null;
    saved.onDevice = true;
    od.run = async () => done();
    tree = mount();
    expect(view(tree).props.state).toBe("ready");
    expect(od.loads).toBe(0);
    view(tree).props.onSubmit("How did HB 1000 vote?", true);
    await settle();
    expect(od.loads).toBe(1);
    expect(od.calls).toHaveLength(1);
  });

  it("says no model when there is neither a key nor the switch", async () => {
    signedIn();
    // K-769: availability is async, so the state settles after the probe's promise. No LanguageModel
    // is stubbed, so the probe answers "unavailable" and today's no_model wall stands.
    mount();
    await settle();
    const tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.state).toBe("no_model");
    expect(od.calls).toHaveLength(0);
  });
});

describe("only a click may allow the one-time download", () => {
  it("passes allowDownload true for Send and false for a programmatic send", async () => {
    signedIn();
    saved.onDevice = true;
    od.run = async () => done();

    let tree = mount();
    view(tree).props.onSubmit("first", true);
    await settle();
    expect(od.calls[0]!.input.allowDownload).toBe(true);

    h.reset();
    tree = mount();
    view(tree).props.onSubmit("second", false);
    await settle();
    expect(od.calls[1]!.input.allowDownload).toBe(false);
  });

  it("sends the page's suggestion as the reader's click", async () => {
    vi.stubGlobal("window", {
      scrollX: 0,
      scrollY: 0,
      scrollTo: () => undefined,
      location: { pathname: "/bills/wa/2025-2026/hb-1000", search: "", origin: "https://kestrel.test" },
      matchMedia: () => ({ matches: false }),
      localStorage: { getItem: (key: string) => (key === "kestrel.ai.onDevice" ? "1" : null) },
    });
    vi.stubGlobal("document", {
      cookie: "sb-test-auth-token=1",
      activeElement: null,
      querySelector: (selector: string) => ({
        textContent: selector.includes("bill-no") ? "HB 1000" : "A long official title",
      }),
      documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
    });
    saved.onDevice = true;
    od.run = async () => done();

    const tree = mount();
    expect(view(tree).props.suggestion).toBe("Ask about HB 1000");
    const body = render(DrawerView, view(tree).props as Parameters<typeof DrawerView>[0]);
    const button = elements(body).find((el) => el.props.className === "btn ask-suggestion");
    expect(button).toBeTruthy();
    (button!.props.onClick as () => void)();
    await settle();
    expect(od.calls).toHaveLength(1);
    expect(od.calls[0]!.input.question).toBe("Ask about HB 1000");
    expect(od.calls[0]!.input.allowDownload).toBe(true);
  });

  it("re-sends the question from the Download action with allowDownload true", async () => {
    signedIn();
    saved.onDevice = true;
    od.run = async () => stopped("downloadable");

    let tree = mount();
    view(tree).props.onSubmit("the question", true);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    const turn = (view(tree).props.turns as Record<string, unknown>[])[0]!;
    expect((turn.outcome as Record<string, unknown>).action).toBe("download");
    expect(view(tree).props.state).toBe("ready");

    view(tree).props.onDownloadQuestion("the question");
    await settle();
    expect(od.calls).toHaveLength(2);
    expect(od.calls[1]!.input.question).toBe("the question");
    expect(od.calls[1]!.input.allowDownload).toBe(true);
  });
});

describe("the on-device turn uses the drawer's own view", () => {
  it("feeds step, tool, and done events, and shows the Limited label", async () => {
    signedIn();
    saved.onDevice = true;
    od.run = async (_input, deps) => {
      const emit = deps.onEvent as (event: unknown) => void;
      emit({ type: "step", step: 1, maxSteps: 4, elapsedMs: 5 });
      emit({ type: "activity", activity: { id: "search", label: "Searched bills for HB 1000", active: "Searching bills for HB 1000...", status: "done" } });
      emit({ type: "tool", name: "search_bills", ok: true });
      emit({ type: "done", answer: "See [HB 1000](/bills/wa/2025-2026/hb-1000).", checks: CHECKS });
      return done();
    };

    const tree = mount();
    view(tree).props.onSubmit("How did HB 1000 vote?", true);
    await settle();
    const after = render(Drawer, { id: "ask", onClose: () => undefined });
    const turn = (view(after).props.turns as Record<string, unknown>[])[0]!;
    expect(turn.steps).toEqual(["Searched bills for HB 1000"]);
    expect(turn.answer).toBe("See [HB 1000](/bills/wa/2025-2026/hb-1000).");
    expect(turn.mode).toBe("on_device");
    expect(turn.limited).toBe(true);
    expect(turn.model).toBe("chrome-built-in");
    expect(turn.sources).toEqual([{ href: "/bills/wa/2025-2026/hb-1000", label: "HB 1000" }]);
  });

  it("sets the turn's download from a download event", async () => {
    signedIn();
    saved.onDevice = true;
    let release!: () => void;
    od.run = async (_input, deps) => {
      (deps.onEvent as (event: unknown) => void)({ type: "download", loaded: 0.42 });
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      return done();
    };

    let tree = mount();
    view(tree).props.onSubmit("first", true);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    const turn = (view(tree).props.turns as Record<string, unknown>[])[0]!;
    expect(turn.download).toBe(0.42);
    expect(turn.running).toBe(true);

    release();
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect((view(tree).props.turns as Record<string, unknown>[])[0]!.download).toBeUndefined();
  });

  it("names every blocked and per-turn outcome", async () => {
    signedIn();
    saved.onDevice = true;
    od.run = async () => stopped("rate");
    let tree = mount();
    view(tree).props.onSubmit("first", true);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.state).toBe("daily_limit");

    h.reset();
    od.run = async () => stopped("cap");
    tree = mount();
    view(tree).props.onSubmit("second", true);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.state).toBe("ready");
    const turn = (view(tree).props.turns as Record<string, unknown>[])[0]!;
    expect(turn.error).toBe("tool_cap");
  });
});

describe("the conversation after a stopped on-device turn", () => {
  it("carries no dangling user message into the next turn's history", async () => {
    signedIn();
    saved.onDevice = true;
    let n = 0;
    od.run = async (_input, deps) => {
      n += 1;
      if (n === 1) {
        // The loop emits a synthetic done with TOO_LARGE on a step-limit stop.
        (deps.onEvent as (event: unknown) => void)({
          type: "done",
          answer: "Too large for the on-device model. Use your own key for this question.",
          checks: CHECKS,
        });
        return stopped("steps");
      }
      return done();
    };

    let tree = mount();
    view(tree).props.onSubmit("first", true);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.state).toBe("ready");
    expect((view(tree).props.turns as Record<string, unknown>[])[0]!.outcome).toMatchObject({ action: "try_again" });

    view(tree).props.onSubmit("second", true);
    await settle();
    expect(od.calls).toHaveLength(2);
    expect(od.calls[1]!.input.history).toEqual([]);
  });

  it("keeps a finished answer in the next turn's history", async () => {
    signedIn();
    saved.onDevice = true;
    od.run = async () => done();
    let tree = mount();
    view(tree).props.onSubmit("first", true);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    view(tree).props.onSubmit("second", true);
    await settle();
    expect(od.calls[1]!.input.history).toEqual([
      { role: "user", content: "first" },
      { role: "assistant", content: "See [HB 1000](/bills/wa/2025-2026/hb-1000)." },
    ]);
  });
});

describe("a load or a turn that throws", () => {
  it("shows the failed line, leaves nothing running, and sends no dangling user message", async () => {
    signedIn();
    saved.onDevice = true;
    let n = 0;
    od.run = async () => {
      n += 1;
      if (n === 1) throw new Error("the loop threw");
      return done();
    };

    let tree = mount();
    view(tree).props.onSubmit("first", true);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    const turn = (view(tree).props.turns as Record<string, unknown>[])[0]!;
    expect(turn.running).toBe(false);
    expect(turn.outcome).toEqual({ line: ON_DEVICE_COPY.failed, action: "settings" });
    expect(view(tree).props.state).toBe("ready");

    view(tree).props.onSubmit("second", true);
    await settle();
    expect(od.calls).toHaveLength(2);
    expect(od.calls[1]!.input.history).toEqual([]);
  });

  it("treats a throw after Stop as the Stop line", async () => {
    signedIn();
    saved.onDevice = true;
    let release!: () => void;
    od.run = async () => {
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      throw new Error("the loop stopped");
    };

    let tree = mount();
    view(tree).props.onSubmit("first", true);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    (view(tree).props.onStop as () => void)();
    release();
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    const turn = (view(tree).props.turns as Record<string, unknown>[])[0]!;
    expect(turn.running).toBe(false);
    expect(turn.stopped).toBe(true);
    expect(turn.outcome).toBeUndefined();
  });
});
