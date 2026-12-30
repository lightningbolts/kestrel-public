// K-765: the search dialog grows one "Ask Kestrel: ..." row under its results. The row appears
// only for question-shaped text, is reached by the same arrow keys as a result, and choosing it
// closes the dialog and dispatches the open event. Typing still asks only /api/search, and choosing
// the row asks no route at all.
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const openAsk = vi.fn();
vi.mock("@/lib/assistant/open", () => ({ openAsk: (question?: string) => openAsk(question) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/actions/views", () => ({ recentBillsAction: async () => [] }));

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
    useSyncExternalStore: when("useSyncExternalStore", (_subscribe: unknown, client: () => unknown) => client()),
  };
}

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));

const { SearchDialog, SearchList, askQuestion, searchChoices, searchMove, chooseSearchChoice } =
  await import("@/components/SearchDialog");
const { ASK_HEADER_COPY, fill } = await import("@/lib/assistant/client/copy");
type SearchGroup = import("@/lib/search").SearchGroup;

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

function text(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(text).join("");
  if (typeof node !== "object" || node === null || !("props" in node)) return "";
  return text((node as ReactElement<{ children?: ReactNode }>).props.children);
}

function inputOf(tree: ReactNode) {
  const input = elements(tree).find((el) => el.props.role === "combobox");
  if (!input) throw new Error("no search input");
  return input;
}

/** SearchDialog delegates its listbox to SearchList; render that child so its rows appear. */
function listBox(tree: ReactNode): ReactNode {
  const list = elements(tree).find((el) => el.type === SearchList);
  return list ? SearchList(list.props as Parameters<typeof SearchList>[0]) : null;
}

function options(tree: ReactNode) {
  return elements([tree, listBox(tree)]).filter((el) => el.props.role === "option");
}

function change(tree: ReactNode, value: string): void {
  (inputOf(tree).props.onChange as (event: { target: { value: string } }) => void)({ target: { value } });
}

const props = { onClose: vi.fn(), workspace: null };
const groups: SearchGroup[] = [
  {
    kind: "bills",
    label: "Bills",
    items: [
      { kind: "bills", id: "1", href: "/bills/1", title: "A housing bill", context: "Washington" },
      { kind: "bills", id: "2", href: "/bills/2", title: "Another housing bill", context: "Oregon" },
    ],
  },
  {
    kind: "legislators",
    label: "Legislators",
    items: [{ kind: "legislators", id: "3", href: "/people/3", title: "Ann Example", context: "Rep. D-1" }],
  },
];

beforeEach(() => {
  h.reset();
  props.onClose.mockReset();
  openAsk.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the Ask row", () => {
  it("is drawn only for question-shaped text, with the exact label", () => {
    let tree = render(SearchDialog, props);
    expect(options(tree).length).toBe(0);

    // Askable text: one plain row after the (here empty) results.
    change(tree, "who voted on HB 1000");
    tree = render(SearchDialog, props);
    const row = options(tree).find((el) => text(el).includes("Ask Kestrel"));
    expect(row).toBeTruthy();
    expect(text(row!)).toBe(fill(ASK_HEADER_COPY.ask_row, { text: "who voted on HB 1000" }));
    expect(row!.props.className).toContain("search-ask");
    expect(row!.props.tabIndex).toBe(-1);
  });

  it("is absent for a bill number, a single word, and a two-word name", () => {
    for (const value of ["HB 1000", "housing", "Jay Inslee"]) {
      h.reset();
      let tree = render(SearchDialog, props);
      change(tree, value);
      tree = render(SearchDialog, props);
      expect(options(tree).some((el) => text(el).includes("Ask Kestrel")), value).toBe(false);
    }
  });

  it("keeps the results and their order unchanged with and without the row", () => {
    const renderList = (value: string) =>
      renderToStaticMarkup(
        <SearchList
          id="s"
          groups={groups}
          text={value}
          shownQ="housing"
          active={0}
          onActive={() => undefined}
          onCloseClick={() => undefined}
          onAsk={() => undefined}
          listRef={{ current: null }}
          loading={false}
          workspace={null}
        />,
      );
    const without = renderList("housing");
    const withRow = renderList("who voted on housing");
    const strip = (html: string) => html.replace(/<[^>]+>/g, "");
    const titles = (html: string) => [...html.matchAll(/class="search-title"[^>]*>(.*?)<\/span>/g)].map((m) => strip(m[1]!));
    expect(titles(withRow).slice(0, 3)).toEqual(["A housing bill", "Another housing bill", "Ann Example"]);
    expect(titles(without)).toEqual(titles(withRow).slice(0, 3));
    expect(withRow).toContain("Ask Kestrel: who voted on housing");
    expect(titles(withRow)[3]).toBe("Ask Kestrel: who voted on housing");
  });
});

describe("the row's keys", () => {
  it("ArrowDown reaches the row after the last result, and ArrowUp returns to the results", () => {
    const choices = searchChoices("who voted", groups);
    expect(choices.at(-1)).toEqual({ kind: "ask", question: "who voted" });
    const lastResult = choices.length - 2;
    expect(searchMove("ArrowDown", false, lastResult, choices.length)).toEqual({ active: choices.length - 1 });
    expect(searchMove("ArrowUp", false, choices.length - 1, choices.length)).toEqual({ active: lastResult });
  });

  it("Enter chooses the row and calls the ask action, while a result opens", () => {
    const choices = searchChoices("who voted", groups);
    const ask = vi.fn();
    const open = vi.fn();
    chooseSearchChoice(choices.at(-1), { ask, open });
    expect(ask).toHaveBeenCalledWith("who voted");
    expect(open).not.toHaveBeenCalled();
    chooseSearchChoice(choices[0], { ask, open });
    expect(open).toHaveBeenCalledWith(groups[0]!.items[0]);
  });

  it("Enter on the real dialog closes it and opens Ask with the typed text", () => {
    const tree = render(SearchDialog, props);
    change(tree, "who voted on HB 1000");
    const next = render(SearchDialog, props);
    const key = inputOf(next).props.onKeyDown as (e: Record<string, unknown>) => void;
    key({ key: "Enter", ctrlKey: false, preventDefault: vi.fn() });
    expect(props.onClose).toHaveBeenCalledTimes(1);
    expect(openAsk).toHaveBeenCalledWith("who voted on HB 1000");
  });
});

describe("search itself is unchanged", () => {
  async function type(value: string): Promise<void> {
    change(render(SearchDialog, props), value);
    render(SearchDialog, props);
    runEffects();
    await vi.advanceTimersByTimeAsync(200);
    for (let i = 0; i < 6; i++) await Promise.resolve();
    render(SearchDialog, props);
    runEffects();
  }

  it("asks /api/search for typing, and asks no route at all for choosing the row", async () => {
    vi.useFakeTimers();
    const fetchSpy = vi.fn(async (url: string) => {
      if (!url.startsWith("/api/search?q=")) throw new Error(`unexpected request: ${url}`);
      return {
        status: 200,
        ok: true,
        json: async () => ({ q: "who voted", groups }),
      };
    });
    vi.stubGlobal("fetch", fetchSpy);
    vi.stubGlobal("window", { matchMedia: () => ({ matches: true }) });

    let tree = render(SearchDialog, props);
    runEffects();
    await type("who voted");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(String(fetchSpy.mock.calls[0]![0])).toBe("/api/search?q=who%20voted");

    // The stubbed results are on screen, so the row sits after the last of them.
    tree = render(SearchDialog, props);
    const rows = options(tree);
    expect(rows.length).toBe(4);
    expect(text(rows[3]!)).toBe("Ask Kestrel: who voted");

    // Arrow from the last result reaches the row. Each press renders again, as a keypress does.
    const press = (key: string) => {
      const handler = inputOf(render(SearchDialog, props)).props.onKeyDown as (e: Record<string, unknown>) => void;
      handler({ key, ctrlKey: false, preventDefault: vi.fn() });
    };
    press("ArrowDown");
    press("ArrowDown");
    press("ArrowDown");
    tree = render(SearchDialog, props);
    expect(text(options(tree)[3]!)).toBe("Ask Kestrel: who voted");
    expect(options(tree)[3]!.props["aria-selected"]).toBe(true);

    // Choosing the row opens Ask, closes the dialog, and calls no route.
    press("Enter");
    expect(openAsk).toHaveBeenCalledWith("who voted");
    expect(props.onClose).toHaveBeenCalled();
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    // A plain search still asks only /api/search.
    await type("housing bill");
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(String(fetchSpy.mock.calls[1]![0])).toBe("/api/search?q=housing%20bill");
    for (const call of fetchSpy.mock.calls) expect(String(call[0]).startsWith("/api/search?q=")).toBe(true);
  });
});

describe("Escape still closes the dialog", () => {
  it("lets the modal's own Escape handler close it", () => {
    const onClose = vi.fn();
    const listeners: Record<string, (event: Record<string, unknown>) => void> = {};
    const dialog = {
      open: true,
      hasAttribute: () => false,
      setAttribute: () => undefined,
      removeAttribute: () => undefined,
      addEventListener: (type: string, fn: (event: Record<string, unknown>) => void) => void (listeners[type] = fn),
      removeEventListener: () => undefined,
      getBoundingClientRect: () => ({ left: 0, right: 0, top: 0, bottom: 0 }),
    };
    vi.stubGlobal("HTMLElement", class {});
    vi.stubGlobal("document", { activeElement: null });
    vi.stubGlobal("window", { matchMedia: () => ({ matches: true }) });

    const tree = render(SearchDialog, { onClose, workspace: null });
    const dialogEl = elements(tree).find((el) => el.type === "dialog")!;
    (dialogEl.props.ref as { current: unknown }).current = dialog;
    runEffects();
    expect(listeners.keydown).toBeTypeOf("function");
    listeners.keydown!({ key: "Escape", isComposing: false, preventDefault: vi.fn() });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("the row's question rule", () => {
  it("is the same pure rule the bills page uses", () => {
    expect(askQuestion("  who voted? ")).toBe("who voted?");
    expect(askQuestion("SB 5001")).toBeNull();
  });
});
