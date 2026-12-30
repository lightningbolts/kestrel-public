// K-795: the dialog's two-column frame. The saved chats live in a sidebar with New chat at its
// top; choosing one loads it and marks it current; the header toggle opens and closes the sidebar;
// the old "Chats" text button and the old side-drawer shape are gone.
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
    useId: when("useId", () => ":k795:"),
    useContext: when("useContext", (ctx: { _currentValue?: unknown }) => ctx._currentValue),
    useSyncExternalStore: when("useSyncExternalStore", (_s: unknown, client: () => unknown) => client()),
  };
}

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));
vi.mock("@/lib/ai/client/keys", () => ({ getKey: () => null }));

const { Drawer } = await import("@/components/assistant/Drawer");
const { DrawerView } = await import("@/components/assistant/DrawerView");
const { CHAT_COPY } = await import("@/lib/assistant/client/copy");

const THREAD = {
  id: "11111111-1111-4111-8111-111111111111",
  title: "Chat one",
  updatedAt: "2026-12-11T10:00:00.000Z",
  messageCount: 2,
  workspaceId: null,
};

const MESSAGES = {
  messages: [
    {
      id: "m1",
      role: "user",
      body: "How did HB 1000 vote?",
      sources: [],
      steps: [],
      checks: null,
      provider: "anthropic",
      model: "claude-haiku-5-5",
      mode: "byok",
      createdAt: "2026-12-10T18:00:00.000Z",
    },
    {
      id: "m2",
      role: "assistant",
      body: "It passed.",
      sources: [],
      steps: ["Read a bill"],
      checks: null,
      provider: "anthropic",
      model: "claude-haiku-5-5",
      mode: "byok",
      createdAt: "2026-12-10T18:01:00.000Z",
    },
  ],
  next: null,
};

function render<P>(component: (props: P) => ReactNode, props: P): ReactElement {
  h.on = true;
  h.at = 0;
  h.mAt = 0;
  h.cAt = 0;
  h.eAt = 0;
  h.pending = [];
  try {
    return component(props) as ReactElement;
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
  signedIn: boolean;
  listShown: boolean;
  list: { threads: { title: string; pinned?: boolean }[] };
  onPinThread: (id: string, pinned: boolean) => Promise<boolean>;
  activeThreadId: string | null;
  turns: Record<string, unknown>[];
  onNewThread: () => void;
  onChooseThread: (id: string) => void;
  onToggleList: () => void;
};

function view(tree: ReactNode): ReactElement<ViewProps> {
  const found = elements(tree).find((el) => Array.isArray(el.props.turns) && "question" in el.props);
  if (!found) throw new Error("no drawer view");
  return found as unknown as ReactElement<ViewProps>;
}

async function settle(): Promise<void> {
  for (let i = 0; i < 14; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

function matchMedia(query: string): { matches: boolean } {
  if (query.includes("min-width: 768px")) return { matches: true };
  if (query.includes("prefers-reduced-motion")) return { matches: true };
  return { matches: false };
}

beforeEach(() => {
  h.reset();
  vi.stubGlobal("HTMLElement", class {});
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    return Response.json(url.includes("/messages") ? MESSAGES : { threads: [THREAD], next: null, nearCap: false });
  }));
  vi.stubGlobal("window", {
    scrollX: 0,
    scrollY: 0,
    scrollTo: () => undefined,
    innerWidth: 1440,
    location: { pathname: "/bills", search: "", origin: "https://kestrel.test" },
    matchMedia,
    localStorage: { getItem: (key: string) => (key === "kestrel.ai.onDevice" ? "1" : null) },
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  });
  vi.stubGlobal("document", {
    cookie: "sb-test-auth-token=1",
    activeElement: null,
    querySelector: () => null,
    getElementById: () => null,
    documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function open() {
  const props = { id: "ask", onClose: () => undefined };
  render(Drawer, props);
  runEffects();
  await settle();
  return render(Drawer, props);
}

describe("the saved chats sidebar", () => {
  it("shows New chat and the saved chats, with no Chats text button", async () => {
    const tree = await open();
    const html = renderToStaticMarkup(
      <DrawerView {...(view(tree).props as Parameters<typeof DrawerView>[0])} listShown list={view(tree).props.list as never} />,
    );
    expect(html).toContain(CHAT_COPY.new_chat);
    expect(html).toContain(THREAD.title);
    expect(html).not.toContain(`>${CHAT_COPY.chats}</button>`);
    expect(html).toContain('aria-controls="ask-chats"');
  });

  it("loads a chosen chat and marks it current", async () => {
    let tree = await open();
    view(tree).props.onChooseThread(THREAD.id);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    const props = view(tree).props;
    expect(props.activeThreadId).toBe(THREAD.id);
    expect(props.turns[0]!.question).toBe("How did HB 1000 vote?");
    const html = renderToStaticMarkup(<DrawerView {...(props as Parameters<typeof DrawerView>[0])} listShown />);
    expect(html).toContain('aria-current="true"');
  });

  it("starts an empty conversation from New chat", async () => {
    let tree = await open();
    view(tree).props.onChooseThread(THREAD.id);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    view(tree).props.onNewThread();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.turns).toEqual([]);
    expect(view(tree).props.activeThreadId).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("persists Pin and Unpin and updates the visible thread", async () => {
    let tree = await open();
    for (const pinned of [true, false]) {
      expect(await view(tree).props.onPinThread(THREAD.id, pinned)).toBe(true);
      expect(fetch).toHaveBeenCalledWith("/api/assistant/threads/" + THREAD.id, expect.objectContaining({
        method: "PATCH", body: JSON.stringify({ pinned }),
      }));
      tree = render(Drawer, { id: "ask", onClose: () => undefined });
      expect(view(tree).props.list.threads[0]?.pinned).toBe(pinned);
    }
  });

  it("opens over the chat below 768px and closes on selection", async () => {
    window.matchMedia = ((query: string) => ({ matches: query.includes("max-width: 767px") })) as typeof window.matchMedia;
    let tree = await open();
    expect(view(tree).props.listShown).toBe(false);
    view(tree).props.onToggleList();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.listShown).toBe(true);
    const html = renderToStaticMarkup(<DrawerView {...(view(tree).props as Parameters<typeof DrawerView>[0])} />);
    expect(html).toContain("ask-side-scrim");
    view(tree).props.onChooseThread(THREAD.id);
    await settle();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.listShown).toBe(false);
    expect(view(tree).props.activeThreadId).toBe(THREAD.id);
  });

  it("toggles the sidebar from the header button", async () => {
    let tree = await open();
    expect(view(tree).props.listShown).toBe(true);
    view(tree).props.onToggleList();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.listShown).toBe(false);
    view(tree).props.onToggleList();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.listShown).toBe(true);
  });
});

describe("the sidebar's own animations", () => {
  it("stays open when its opening slide ends", async () => {
    let tree = await open();
    expect(view(tree).props.listShown).toBe(true);
    const end = view(tree).props.onSidebarEnd as (() => void) | undefined;
    end?.();
    tree = render(Drawer, { id: "ask", onClose: () => undefined });
    expect(view(tree).props.listShown).toBe(true);
  });
});

describe("the composer keyboard", () => {
  it("submits on Enter and leaves Shift+Enter and composition alone", async () => {
    const props = view(await open()).props as Parameters<typeof DrawerView>[0];
    h.reset();
    const drawn = render(DrawerView, { ...props, question: "Who voted Nay?" });
    const field = elements(drawn).find((el) => el.type === "textarea")!;
    const requestSubmit = vi.fn();
    const preventDefault = vi.fn();
    const press = (shiftKey: boolean, isComposing: boolean) => (field.props.onKeyDown as (e: unknown) => void)({
      key: "Enter", shiftKey, nativeEvent: { isComposing }, preventDefault, currentTarget: { form: { requestSubmit } },
    });
    press(true, false);
    press(false, true);
    expect(requestSubmit).not.toHaveBeenCalled();
    expect(preventDefault).not.toHaveBeenCalled();
    press(false, false);
    expect(requestSubmit).toHaveBeenCalledOnce();
    expect(preventDefault).toHaveBeenCalledOnce();
  });
});

describe("the header", () => {
  it("draws a labelled close button and its own title", async () => {
    const tree = await open();
    const props = view(tree).props as Parameters<typeof DrawerView>[0];
    const onClose = vi.fn();
    const drawn = render(DrawerView, { ...props, onClose });
    const close = elements(drawn).find((el) => typeof el.props.className === "string" && el.props.className.includes("ask-close"));
    expect(close?.props["aria-label"]).toBe("Close Ask Kestrel");
    (close!.props.onClick as () => void)();
    expect(onClose).toHaveBeenCalledOnce();
    const html = renderToStaticMarkup(<DrawerView {...props} onClose={onClose} />);
    expect(html).toContain("Ask Kestrel");
  });
});
