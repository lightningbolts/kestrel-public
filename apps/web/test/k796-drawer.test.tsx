// K-796: the drawer reads the page's subject once, shows it as a chip, and sends it with every turn
// until the reader removes it. Removing it drops both the page and the subject from later requests,
// moves focus to the input, and a New chat brings the chip back on the same page.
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
    useId: when("useId", () => ":k796:"),
    useContext: when("useContext", (ctx: { _currentValue?: unknown }) => ctx._currentValue),
    useSyncExternalStore: when("useSyncExternalStore", (_s: unknown, client: () => unknown) => client()),
  };
}

const saved = vi.hoisted(() => ({ key: null as { provider: "anthropic"; model: string; key: string } | null }));
const byok = vi.hoisted(() =>
  vi.fn(async (options: { signal?: AbortSignal; onEvent?: (event: unknown) => void }) => {
    options.onEvent?.({
      type: "done",
      answer: "It passed.",
      checks: { ok: true, nonEmpty: true, links: { checked: 0, unverified: [] }, numbers: { checked: 0, missing: [] }, voteWords: false },
    });
    return { status: "done" as const };
  }),
);

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));
vi.mock("@/lib/ai/client/keys", () => ({ getKey: () => saved.key }));
vi.mock("@/lib/assistant/client/turn", async (orig) => ({
  ...(await orig<object>()),
  runAssistantTurn: byok,
}));

const { Drawer } = await import("@/components/assistant/Drawer");
const { DrawerView } = await import("@/components/assistant/DrawerView");

const KEY = { provider: "anthropic" as const, model: "claude-haiku-5-5", key: "sk-test" };
const PATH = "/bills/us/2025-2026/HR1520";
const SUBJECT = { type: "bill", id: "us/2025-2026/HR1520", title: "H.R. 1520" };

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
  subject: unknown;
  subjectRemoved: boolean;
  onSubmit: (text?: string, fromClick?: boolean) => void;
  onRemoveSubject: () => void;
  onNewThread: () => void;
};

function view(tree: ReactNode): ReactElement<ViewProps> {
  const found = elements(tree).find((el) => Array.isArray(el.props.turns) && "question" in el.props);
  if (!found) throw new Error("no drawer view");
  return found as unknown as ReactElement<ViewProps>;
}

async function settle(): Promise<void> {
  for (let i = 0; i < 12; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

class FakeHTMLElement {
  focused = false;
  focus() {
    this.focused = true;
  }
}

const input = new FakeHTMLElement();

function signedIn() {
  vi.stubGlobal("document", {
    cookie: "sb-test-auth-token=1",
    activeElement: null,
    querySelector: (selector: string) => {
      if (selector.includes("bill-no")) return { textContent: "H.R. 1520" };
      if (selector.includes("h1")) return { textContent: "An act relating to something long" };
      return null;
    },
    getElementById: (id: string) => (id === "ask-question" ? input : null),
    documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
  });
}

function mount() {
  const props = { id: "ask", onClose: () => undefined };
  render(Drawer, props);
  runEffects();
  return render(Drawer, props);
}

beforeEach(() => {
  h.reset();
  byok.mockClear();
  saved.key = null;
  input.focused = false;
  vi.stubGlobal("HTMLElement", FakeHTMLElement);
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ id: "11111111-1111-4111-8111-111111111111" })));
  vi.stubGlobal("window", {
    scrollX: 0,
    scrollY: 0,
    scrollTo: () => undefined,
    location: { pathname: PATH, search: "", origin: "https://kestrel.test" },
    matchMedia: () => ({ matches: false }),
    localStorage: { getItem: () => null },
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  });
  vi.stubGlobal("document", {
    cookie: "",
    activeElement: null,
    querySelector: () => null,
    getElementById: () => null,
    documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the page in the turn", () => {
  it("shows the chip, sends both page and subject, then drops both when it is removed", async () => {
    saved.key = KEY;
    signedIn();
    let tree = mount();

    expect(view(tree).props.subject).toEqual(SUBJECT);
    expect(view(tree).props.subjectRemoved).toBe(false);

    view(tree).props.onSubmit("before", true);
    await settle();
    expect(byok.mock.calls[0]![0]).toMatchObject({ request: { page: PATH, subject: SUBJECT } });
    expect(byok.mock.calls[0]![0].signal?.aborted).toBe(false);

    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    view(tree).props.onRemoveSubject();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.subjectRemoved).toBe(true);
    expect(input.focused).toBe(true);

    view(tree).props.onSubmit("after", true);
    await settle();
    expect(byok.mock.calls[1]![0]).toMatchObject({ request: { page: null, subject: null } });
  });

  it("brings the chip back on a New chat", async () => {
    saved.key = KEY;
    signedIn();
    let tree = mount();
    view(tree).props.onRemoveSubject();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.subjectRemoved).toBe(true);

    view(tree).props.onNewThread();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.subjectRemoved).toBe(false);
    expect(view(tree).props.subject).toEqual(SUBJECT);

    const html = renderToStaticMarkup(<DrawerView {...(view(tree).props as Parameters<typeof DrawerView>[0])} />);
    expect(html).toContain("ask-page-chip");
    expect(html).toContain("About H.R. 1520");
  });
});
