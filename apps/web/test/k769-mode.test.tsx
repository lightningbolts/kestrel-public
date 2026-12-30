// K-769: which model the drawer uses. A saved key is BYOK by default; with no key the availability
// probe decides between Chrome's built-in model and the old no_model wall. The picker appears only
// when both choices really exist, and switching it sends the next turn through the other path.
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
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
    useId: when("useId", () => ":k769:"),
    useContext: when("useContext", (ctx: { _currentValue?: unknown }) => ctx._currentValue),
    useSyncExternalStore: when("useSyncExternalStore", (_s: unknown, client: () => unknown) => client()),
  };
}

type Saved = { provider: "anthropic"; model: string; key: string };
type Call = { input: Record<string, unknown>; deps: Record<string, unknown> };
type ModelChoice = "key" | "on_device";

const saved = vi.hoisted(() => ({ key: null as Saved | null, onDevice: false }));
const byok = vi.hoisted(() => vi.fn(async () => ({ status: "done" as const })));
const od = vi.hoisted(() => ({
  calls: [] as Call[],
  run: null as null | ((input: Record<string, unknown>, deps: Record<string, unknown>) => Promise<unknown>),
}));

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));
vi.mock("@/lib/ai/client/keys", () => ({ getKey: () => saved.key }));
vi.mock("@/lib/assistant/client/turn", async (orig) => ({
  ...(await orig<object>()),
  runAssistantTurn: byok,
}));
vi.mock("@/lib/assistant/onDevice", () => ({
  runOnDeviceTurn: async (input: Record<string, unknown>, deps: Record<string, unknown>) => {
    od.calls.push({ input, deps });
    if (!od.run) throw new Error("no on-device stub");
    return od.run(input, deps);
  },
}));

const { Drawer } = await import("@/components/assistant/Drawer");
const { DrawerView } = await import("@/components/assistant/DrawerView");
const { ASK_COPY } = await import("@/lib/assistant/client/copy");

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
  modelPicker?: { choice: ModelChoice; keyLabel: string; onChange: (choice: ModelChoice) => void } | null;
  onSubmit: (text?: string, fromClick?: boolean) => void;
};

function view(tree: ReactNode): ReactElement<ViewProps> {
  const found = elements(tree).find((el) => Array.isArray(el.props.turns) && "question" in el.props);
  if (!found) throw new Error("no drawer view");
  return found as unknown as ReactElement<ViewProps>;
}

async function settle(): Promise<void> {
  for (let i = 0; i < 14; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

const KEY: Saved = { provider: "anthropic", model: "claude-haiku-5-5", key: "sk-test" };
const CHECKS = {
  ok: true,
  nonEmpty: true,
  links: { checked: 1, unverified: [] },
  numbers: { checked: 1, missing: [] },
  voteWords: false,
};

function done() {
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
  };
}

function signedIn() {
  vi.stubGlobal("document", {
    cookie: "sb-test-auth-token=1",
    activeElement: null,
    querySelector: () => null,
    documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
  });
}

function browser(answer?: "available" | "downloadable" | "downloading") {
  if (!answer) {
    vi.stubGlobal("LanguageModel", undefined);
    return;
  }
  vi.stubGlobal("LanguageModel", { availability: async () => answer });
}

function mountSync(over: Record<string, unknown> = {}) {
  const props = { id: "ask", onClose: () => undefined, ...over };
  render(Drawer, props);
  runEffects();
  return render(Drawer, props);
}

async function open(over: Record<string, unknown> = {}) {
  const props = { id: "ask", onClose: () => undefined, ...over };
  render(Drawer, props);
  runEffects();
  await settle();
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

describe("no key: the probe decides", () => {
  it("starts ready on Chrome's model when it is available, with no API-key wall", async () => {
    signedIn();
    browser("available");
    od.run = async () => done();
    const tree = await open();
    expect(view(tree).props.state).toBe("ready");
    expect(view(tree).props.modelPicker ?? null).toBeNull();
    const html = render(Drawer, { id: "ask", onClose: () => undefined });
    const body = render(DrawerView, view(html).props as Parameters<typeof DrawerView>[0]);
    expect(renderToStaticMarkup(body as ReactElement)).not.toContain(ASK_COPY.no_model);

    view(tree).props.onSubmit("How did HB 1000 vote?", true);
    await settle();
    expect(od.calls).toHaveLength(1);
    expect(byok).not.toHaveBeenCalled();
    const after = render(Drawer, { id: "ask", onClose: () => undefined });
    expect((view(after).props.turns as Record<string, unknown>[])[0]!.mode).toBe("on_device");
  });

  it("starts ready when the model can be downloaded", async () => {
    signedIn();
    browser("downloadable");
    const tree = await open();
    expect(view(tree).props.state).toBe("ready");
  });

  it("keeps today's no_model wall when the browser has no model", async () => {
    signedIn();
    const tree = await open();
    expect(view(tree).props.state).toBe("no_model");
  });

  it("shows the composer disabled with no wall while the probe is pending", () => {
    signedIn();
    browser("available");
    const tree = mountSync();
    expect(view(tree).props.state).toBe("probing");
    const body = render(DrawerView, view(tree).props as Parameters<typeof DrawerView>[0]);
    const html = renderToStaticMarkup(body as ReactElement);
    expect(html).not.toContain(ASK_COPY.no_model);
    expect(html).toMatch(/<textarea[^>]*\sdisabled/);
  });
});

describe("a saved key: BYOK by default", () => {
  it("shows the picker when the model is available, defaults to the key, and sends on the key", async () => {
    saved.key = KEY;
    signedIn();
    browser("available");
    od.run = async () => done();
    const tree = await open();
    expect(view(tree).props.state).toBe("ready");
    expect(view(tree).props.modelPicker).toMatchObject({ choice: "key", keyLabel: "Your key: Anthropic" });

    view(tree).props.onSubmit("How did HB 1000 vote?", true);
    await settle();
    expect(byok).toHaveBeenCalledTimes(1);
    expect(od.calls).toHaveLength(0);
  });

  it("sends the next turn through the loop when the picker switches", async () => {
    saved.key = KEY;
    signedIn();
    browser("available");
    od.run = async () => done();
    let tree: ReactNode = await open();
    view(tree).props.modelPicker!.onChange("on_device");
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.modelPicker).toMatchObject({ choice: "on_device" });

    view(tree).props.onSubmit("How did HB 1000 vote?", true);
    await settle();
    expect(od.calls).toHaveLength(1);
    expect(byok).not.toHaveBeenCalled();
  });

  it("shows no picker and keeps BYOK when the browser has no model", async () => {
    saved.key = KEY;
    signedIn();
    od.run = async () => done();
    const tree = await open();
    expect(view(tree).props.modelPicker ?? null).toBeNull();
    view(tree).props.onSubmit("How did HB 1000 vote?", true);
    await settle();
    expect(byok).toHaveBeenCalledTimes(1);
    expect(od.calls).toHaveLength(0);
  });
});

describe("the on-device switch still works without a probe answer", () => {
  it("starts ready on Chrome's model when the switch is on", async () => {
    signedIn();
    saved.onDevice = true;
    od.run = async () => done();
    const tree = mountSync();
    expect(view(tree).props.state).toBe("ready");
    view(tree).props.onSubmit("first", true);
    await settle();
    expect(od.calls).toHaveLength(1);
  });
});
