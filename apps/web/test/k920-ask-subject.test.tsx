// K-920 (decision 0821): a page's own Ask button starts a new chat about that page. The real button,
// open event, header capsule, drawer, and turn launcher run together here; only the request to the
// model is a stand-in, so each test reads the exact subject, page, and question that would be sent.
import type { ReactElement, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Hooks = { cells: { value?: unknown; deps?: unknown[]; cleanup?: unknown }[]; at: number; pending: (() => void)[] };
const h = vi.hoisted(() => ({ now: null as Hooks | null }));

vi.mock("react", async (orig) => {
  const real = await orig<Record<string, unknown>>();
  const when = (name: string, fake: (...a: never[]) => unknown) => (...args: never[]) =>
    h.now ? fake(...args) : (real[name] as (...a: never[]) => unknown)(...args);
  const cell = () => (h.now!.cells[h.now!.at++] ??= {});
  const same = (a?: unknown[], b?: unknown[]) => !!a && !!b && a.length === b.length && a.every((v, i) => Object.is(v, b[i]));
  const state = (init: unknown) => {
    const c = cell();
    if (!("value" in c)) c.value = typeof init === "function" ? (init as () => unknown)() : init;
    return [c.value, (v: unknown) => void (c.value = typeof v === "function" ? (v as (p: unknown) => unknown)(c.value) : v)];
  };
  const memo = (fn: () => unknown, deps?: unknown[]) => {
    const c = cell();
    if (!same(deps, c.deps)) Object.assign(c, { value: fn(), deps });
    return c.value;
  };
  const effect = (fn: () => unknown, deps?: unknown[]) => {
    const c = cell();
    if (same(deps, c.deps)) return;
    c.deps = deps;
    h.now!.pending.push(() => {
      if (typeof c.cleanup === "function") c.cleanup();
      c.cleanup = fn();
    });
  };
  return {
    ...real,
    useState: when("useState", state),
    useRef: when("useRef", (init: unknown) => {
      const c = cell();
      if (!("value" in c)) c.value = { current: init };
      return c.value;
    }),
    useMemo: when("useMemo", memo),
    useCallback: when("useCallback", (fn: unknown, deps?: unknown[]) => memo(() => fn, deps)),
    useEffect: when("useEffect", effect),
    useLayoutEffect: when("useLayoutEffect", effect),
    useId: when("useId", () => "k920"),
  };
});

type Sent = { page: string | null; subject: unknown; messages: { role: string; text: string }[] };
const sent = vi.hoisted(() => [] as unknown[]);
const shared = vi.hoisted(() => ({ store: null as unknown }));
vi.mock("@/components/assistant/AssistantProvider", () => ({ useAssistantStore: () => shared.store }));
vi.mock("@/lib/ai/client/keys", () => ({ getKey: () => ({ provider: "anthropic", model: "claude-haiku-5-5", key: "sk-test" }) }));
vi.mock("@/lib/assistant/client/turn", async (orig) => ({
  ...(await orig<object>()),
  runAssistantTurn: async ({ request }: { request: unknown }) => {
    sent.push(request);
    return { status: "stopped" };
  },
}));
vi.mock("@/lib/glide", () => ({ useHoverGlide: () => undefined }));

const { AssistantStore } = await import("@/lib/assistant/client/store");
const { AskAboutButton } = await import("@/components/assistant/AskAboutButton");
const { HeaderCapsule } = await import("@/components/assistant/HeaderCapsule");
const { Drawer } = await import("@/components/assistant/Drawer");

const BILL_A = "11111111-1111-4111-8111-111111111111";
const VOTE_B = "22222222-2222-4222-8222-222222222222";
const VOTE_C = "33333333-3333-4333-8333-333333333333";

type El = ReactElement<Record<string, unknown>>;
function elements(node: ReactNode): El[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (typeof node !== "object" || node === null || !("props" in node)) return [];
  const el = node as El;
  return [el, ...elements(el.props.children as ReactNode)];
}

/** One mounted component: draws it, then runs the effects whose inputs changed. */
function mount() {
  const hooks: Hooks = { cells: [], at: 0, pending: [] };
  return {
    draw(component: (props: never) => ReactNode, props: object): El[] {
      h.now = hooks;
      hooks.at = 0;
      let tree: ReactNode;
      try {
        tree = component(props as never);
      } finally {
        h.now = null;
      }
      for (const run of hooks.pending.splice(0)) run();
      return elements(tree);
    },
    unmount: () => hooks.cells.forEach((c) => typeof c.cleanup === "function" && c.cleanup()),
  };
}

let shown = { path: "", id: "", heading: "", number: "" };
let session: Map<string, string>;
let header: ReturnType<typeof mount>;
let drawer: ReturnType<typeof mount> | null;
const store = () => shared.store as InstanceType<typeof AssistantStore>;

/** The drawer's view, as the reader sees it now, or null while it is closed. */
function view(): Record<string, unknown> | null {
  const open = header.draw(HeaderCapsule, {}).find((el) => el.type === Drawer);
  if (!open) {
    drawer?.unmount();
    drawer = null;
    return null;
  }
  drawer ??= mount();
  const find = () => drawer!.draw(Drawer, open.props).find((el) => "turns" in el.props && "question" in el.props)!.props;
  find();
  return find();
}
async function opened(): Promise<Record<string, unknown>> {
  await vi.waitFor(() => expect(view()).not.toBeNull());
  return view()!;
}
const visit = (path: string, id: string, heading: string, number = "") => {
  shown = { path, id, heading, number };
  Object.assign(window.location, { pathname: path });
};
const askAbout = (question: string) => (AskAboutButton({ question }).props.onClick as () => void)();
const askHeader = () =>
  (header.draw(HeaderCapsule, {}).find((el) => "buttonRef" in el.props)!.props.onClick as () => void)();
const type = (text: string) => (view()!.onQuestion as (t: string) => void)(text);
const close = () => {
  (header.draw(HeaderCapsule, {}).find((el) => el.type === Drawer)!.props.onClose as () => void)();
  expect(view()).toBeNull();
};
async function send(): Promise<Sent> {
  const before = sent.length;
  (view()!.onSubmit as () => void)();
  await vi.waitFor(() => expect(sent.length).toBe(before + 1));
  return sent.at(-1) as Sent;
}
const threads = () => (view()!.list as { threads: { id: string; title: string }[] }).threads;

beforeEach(() => {
  sent.length = 0;
  session = new Map();
  shared.store = new AssistantStore();
  header = mount();
  drawer = null;
  const events = new EventTarget();
  vi.stubGlobal("HTMLElement", class {});
  vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ threads: [], nextCursor: null })));
  vi.stubGlobal("window", {
    addEventListener: events.addEventListener.bind(events),
    removeEventListener: events.removeEventListener.bind(events),
    dispatchEvent: events.dispatchEvent.bind(events),
    requestAnimationFrame: () => 1,
    cancelAnimationFrame: () => undefined,
    scrollX: 0,
    scrollY: 0,
    scrollTo: () => undefined,
    location: { pathname: "/", search: "", origin: "https://kestrel.example" },
    matchMedia: () => ({ matches: false }),
    sessionStorage: {
      getItem: (k: string) => session.get(k) ?? null,
      setItem: (k: string, v: string) => void session.set(k, v),
      removeItem: (k: string) => void session.delete(k),
    },
  });
  vi.stubGlobal("document", {
    cookie: "sb-test-auth-token=1",
    activeElement: null,
    getElementById: () => null,
    documentElement: { style: {}, classList: { add: () => undefined, remove: () => undefined } },
    querySelector: (s: string) => {
      if (s === "[data-subject-id]") return { getAttribute: () => shown.id };
      if (s.includes("h1")) return { textContent: shown.heading };
      return s.includes(".bill-no") && shown.number ? { textContent: shown.number } : null;
    },
  });
  header.draw(HeaderCapsule, {});
});
afterEach(() => {
  drawer?.unmount();
  header.unmount();
  vi.unstubAllGlobals();
});

describe("Ask Kestrel from two different subjects", () => {
  it("sends each page's own subject, page, and question", async () => {
    visit("/bills/wa/2025-2026/hb-1000", BILL_A, "Bill A", "HB 1000");
    askAbout("What changed in bill A?");
    await opened();
    const a = await send();
    expect(a.subject).toEqual({ type: "bill", id: BILL_A, title: "HB 1000" });
    expect(a.page).toBe("/bills/wa/2025-2026/hb-1000");
    expect(a.messages).toEqual([{ role: "user", text: "What changed in bill A?" }]);
    close();

    visit(`/votes/${VOTE_B}`, VOTE_B, "HB 2000 final passage");
    askAbout("Who broke with their party on B?");
    expect((await opened()).question).toBe("Who broke with their party on B?");
    const b = await send();
    expect(b.subject).toEqual({ type: "vote", id: VOTE_B, title: "HB 2000 final passage" });
    expect(b.page).toBe(`/votes/${VOTE_B}`);
    expect(b.messages).toEqual([{ role: "user", text: "Who broke with their party on B?" }]);
    expect(store().all().map((c) => c.subject?.id)).toEqual([BILL_A, VOTE_B]);
  });

  it("keeps an unsent draft in its own chat, and the reader can go back to it", async () => {
    visit("/bills/wa/2025-2026/hb-1000", BILL_A, "Bill A", "HB 1000");
    askHeader();
    await opened();
    type("My half-written question");
    const first = view()!.conversationId as string;
    close();
    expect(session.get("kestrel.ask.draft.new")).toBe("My half-written question");

    visit(`/votes/${VOTE_B}`, VOTE_B, "HB 2000 final passage");
    askAbout("Who broke with their party on B?");
    expect((await opened()).question).toBe("Who broke with their party on B?");
    expect(threads().map((t) => t.id)).toEqual([first]);
    close();
    expect(session.get("kestrel.ask.draft.new")).toBe("My half-written question");

    askAbout("Who broke with their party on B?");
    await opened();
    (view()!.onChooseThread as (id: string) => void)(first);
    await vi.waitFor(() => expect(view()!.conversationId).toBe(first));
    expect(view()!.question).toBe("My half-written question");
    // K-1027 review: a chat opened from the sidebar asks about the page on screen (vote B, whose
    // About line shows), never the page it was last used on.
    expect((await send()).subject).toMatchObject({ id: VOTE_B });
  });

  it("drops a page question left as it was, and keeps one the reader changed", async () => {
    visit(`/votes/${VOTE_B}`, VOTE_B, "Vote B");
    askAbout("About B?");
    await opened();
    close();
    visit(`/votes/${VOTE_C}`, VOTE_C, "Vote C");
    askAbout("About C?");
    await opened();
    expect(store().all().map((c) => c.question)).toEqual(["About C?"]);
    type("About C, and the House?");
    close();
    askAbout("About C?");
    await opened();
    expect(store().all().map((c) => c.question)).toEqual(["About C, and the House?", "About C?"]);
  });

  it("leaves a plain open on the chat that is already there", async () => {
    visit("/bills/wa/2025-2026/hb-1000", BILL_A, "Bill A", "HB 1000");
    askHeader();
    const id = (await opened()).conversationId;
    close();
    visit(`/votes/${VOTE_B}`, VOTE_B, "Vote B");
    askHeader();
    expect((await opened()).conversationId).toBe(id);
  });
});
