// K-920 (decision 0821): the search dialog's actions, its new-tab key, and the signed-out reader's
// recent pages, then the X and P keys on a workspace table row. The components run under a small
// stand-in for React's hooks, as test/k765-dialog.test.tsx does, since the tests have no browser.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { interpretKey, shortcutsFor, SHORTCUTS } from "@/lib/keys";
import type { SearchItem } from "@/lib/search";

/** The link addresses Enter clicked, in order. */
const clicked = vi.fn();
const nav = { path: "/" };
const store = { signedIn: false };
const watch = vi.fn<(path: string) => () => void>(() => () => undefined);
const recentRows: SearchItem[] = [];
const bills = { rows: [] as SearchItem[] };
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => nav.path }));
vi.mock("@/lib/actions/views", () => ({ recentBillsAction: async () => bills.rows }));
vi.mock("@/components/assistant/AssistantProvider", () => ({ useAssistantStore: () => store }));
vi.mock("@/components/useModal", () => ({ useModal: () => ({ current: null }), closeDialog: (_d: unknown, done: () => void) => done() }));
vi.mock("@/lib/glide", () => ({ useMarkedGlide: () => undefined, useListGlide: () => undefined }));
vi.mock("@/lib/recentPublic", async (orig) => ({
  ...(await orig<typeof import("@/lib/recentPublic")>()),
  readRecentPublic: () => recentRows,
  watchRecentView: (path: string) => watch(path),
}));

const h = { on: false, slots: [] as unknown[], at: 0, effects: [] as (() => unknown)[] };
vi.mock("react", async (orig) => {
  const real = await orig<Record<string, unknown>>();
  const when = (name: string, fake: (...a: never[]) => unknown) => (...args: never[]) =>
    h.on ? fake(...args) : (real[name] as (...a: never[]) => unknown)(...args);
  const effect = (fn: () => unknown) => void h.effects.push(fn);
  return {
    ...real,
    useState: when("useState", (init: unknown) => {
      const i = h.at++;
      if (!(i in h.slots)) h.slots[i] = typeof init === "function" ? (init as () => unknown)() : init;
      return [h.slots[i], (v: unknown) => void (h.slots[i] = typeof v === "function" ? (v as (p: unknown) => unknown)(h.slots[i]) : v)];
    }),
    useRef: when("useRef", (init: unknown) => {
      const i = h.at++;
      return (h.slots[i] ??= { current: init });
    }),
    useMemo: when("useMemo", (fn: () => unknown) => fn()),
    useId: when("useId", () => "k920"),
    useEffect: when("useEffect", effect),
    useLayoutEffect: when("useLayoutEffect", effect),
  };
});

const { SearchDialog, SearchList, matchActions, searchActions, switchTheme, viewHref } = await import("@/components/SearchDialog");
const { KeyboardShortcuts, KeysHelp } = await import("@/components/Keyboard");
const { PositionSelect } = await import("@/components/PositionSelect");

function draw<P>(component: (props: P) => ReactNode, props: P): ReactNode {
  h.on = true;
  h.at = 0;
  h.effects = [];
  try {
    return component(props);
  } finally {
    h.on = false;
  }
}
function elements(node: ReactNode): ReactElement<Record<string, unknown>>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (typeof node !== "object" || node === null || !("props" in node)) return [];
  const el = node as ReactElement<Record<string, unknown>>;
  return [el, ...elements(el.props.children as ReactNode)];
}
const strip = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&gt;/g, ">");

const LIST = "/w/acme/lists/11111111-1111-4111-8111-111111111111";
const onClose = vi.fn();
const open = vi.fn();
let conflicts = true;

/** Opens the dialog, runs its effects once, and returns the ways a reader uses it. */
function dialog(workspace: string | null) {
  const props = { onClose, workspace };
  draw(SearchDialog, props);
  // The page is read before first paint; the focus, fetch, and scroll effects need a browser.
  const reads = h.effects.filter((fn) => String(fn).includes("setPlace"));
  expect(reads).toHaveLength(1);
  reads[0]!();
  const tree = () => elements(draw(SearchDialog, props));
  const input = () => tree().find((el) => el.props.role === "combobox")!;
  const list = () => tree().find((el) => el.type === SearchList)!.props as Parameters<typeof SearchList>[0];
  // The drawn list: a row's click is the link's own, as SidePanel and next/link would see it.
  list().listRef.current = {
    querySelector: (s: string) => {
      const id = /\[id="(.+)"\]/.exec(s)![1];
      const row = elements(SearchList(list())).find((el) => el.props.id === id);
      return row && { click: () => (clicked(row.props.href), (row.props.onClick as (e: object) => void)({})) };
    },
  } as unknown as HTMLDivElement;
  return {
    /** Runs the effect that asks for the workspace's recent bills, and waits for its answer. */
    loadRecent: async () => {
      h.effects.filter((fn) => String(fn).includes("prefetchRecentBills")).forEach((fn) => fn());
      await new Promise((resolve) => setTimeout(resolve, 0));
    },
    active: () => {
      const { active, groups, actions } = list();
      return [...groups.flatMap((g) => g.items.map((i) => i.title)), ...actions!.map((a) => a.label)][active];
    },
    rows: () => [...renderToStaticMarkup(<SearchList {...list()} />).matchAll(/class="search-title">(.*?)<\/span>/g)].map((m) => strip(m[1]!)),
    list,
    type: (value: string) => (input().props.onChange as (e: unknown) => void)({ target: { value } }),
    press: (key: string, extra: object = {}) =>
      (input().props.onKeyDown as (e: unknown) => void)({ key, ctrlKey: false, metaKey: false, preventDefault: () => undefined, ...extra }),
  };
}

beforeEach(() => {
  h.slots = [];
  store.signedIn = false;
  recentRows.length = 0;
  bills.rows = [];
  conflicts = true;
  nav.path = "/";
  for (const f of [clicked, onClose, open, watch]) f.mockClear();
  vi.stubGlobal("CSS", { escape: (s: string) => s });
  vi.stubGlobal("window", {
    location: { pathname: LIST, search: "?view=table&pos=oppose&page=3" },
    matchMedia: () => ({ matches: false }),
    open,
  });
  vi.stubGlobal("document", {
    documentElement: { dataset: {} },
    querySelector: (s: string) => (s === 'a[href="/w/acme/conflicts"]' && conflicts ? {} : null),
    querySelectorAll: () => [],
  });
});
afterEach(() => vi.unstubAllGlobals());

describe("the Actions group", () => {
  const ALL = [
    "Show Activity view", "Show Table view", "Show Board view", "Show Timeline view",
    "Go to Hearings", "Go to Client conflicts", "Go to Your alerts", "Go to Reports", "Switch to dark theme",
  ];

  it("shows on an empty query and after >, and not under a search", () => {
    const d = dialog("/w/acme");
    expect(d.rows()).toEqual(ALL);
    d.type(">");
    expect(d.rows()).toEqual(ALL);
    d.type("> go to re");
    expect(d.rows()).toEqual(["Go to Reports"]);
    d.type("housing");
    expect(d.rows()).toEqual([]);
  });

  it("never reads a command as a question for Ask Kestrel", () => {
    const d = dialog("/w/acme");
    d.type("> who voted on HB 1000");
    expect(d.rows()).toEqual([]);
  });

  it("leaves conflicts out where the workspace menu does, and workspace pages out of the public site", () => {
    conflicts = false;
    expect(dialog("/w/acme").rows()).not.toContain("Go to Client conflicts");
    h.slots = [];
    expect(dialog(null).rows()).toEqual(["Go to Hearings", "Switch to dark theme"]);
  });

  it("switches the open folder's view with its filters, from its first page", () => {
    expect(viewHref("/w/acme", "board", LIST, "?view=table&pos=oppose&page=3&before=x")).toBe(`${LIST}?pos=oppose&view=board`);
    expect(viewHref("/w/acme", "board", "/w/acme/reports", "?pos=oppose")).toBe("/w/acme?view=board");
    const d = dialog("/w/acme");
    d.press("Enter");
    expect(clicked).toHaveBeenCalledWith(`${LIST}?pos=oppose&view=activity`);
    expect(onClose).toHaveBeenCalled();
  });

  it("switches the theme through the footer's switch, or saves the same choice without one", () => {
    const click = vi.fn();
    vi.stubGlobal("document", { documentElement: { dataset: {} }, querySelectorAll: () => [{ textContent: "Light", click: vi.fn() }, { textContent: "Dark", click }] });
    switchTheme("dark");
    expect(click).toHaveBeenCalledTimes(1);
    const setItem = vi.fn();
    const root = { dataset: {} as Record<string, string> };
    vi.stubGlobal("localStorage", { setItem });
    vi.stubGlobal("document", { documentElement: root, querySelectorAll: () => [] });
    switchTheme("dark");
    expect(root.dataset.theme).toBe("dark");
    expect(setItem).toHaveBeenCalledWith("kestrel-theme", "dark");
    const place = { path: "/", search: "", theme: "dark" as const, conflicts: false };
    expect(matchActions(searchActions(null, place), "theme").map((a) => a.label)).toEqual(["Switch to light theme"]);
  });
});

describe("Cmd-Enter and Ctrl-Enter", () => {
  it("open the row's full page in a new tab and leave the dialog and page as they are", () => {
    recentRows.push({ kind: "bills", id: "1", href: "/bills/wa/2025-2026/hb-1427", number: "HB 1427", title: "Housing", context: "WA" });
    const d = dialog(null);
    d.press("Enter", { metaKey: true });
    d.press("Enter", { ctrlKey: true });
    expect(open.mock.calls).toEqual([
      ["/bills/wa/2025-2026/hb-1427", "_blank", "noopener"],
      ["/bills/wa/2025-2026/hb-1427", "_blank", "noopener"],
    ]);
    expect(clicked).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    d.press("Enter");
    expect(clicked).toHaveBeenCalledWith("/bills/wa/2025-2026/hb-1427");
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("Enter", () => {
  it("clicks the active row's own link, so the side panel opens it as it opens a click", () => {
    recentRows.push(
      { kind: "bills", id: "1", href: "/bills/wa/2025-2026/hb-1427", number: "HB 1427", title: "Housing", context: "WA" },
      { kind: "legislators", id: "2", href: "/people/2", title: "Ann Example", context: "WA" },
    );
    const d = dialog(null);
    d.press("ArrowDown");
    d.press("Enter");
    expect(clicked.mock.calls).toEqual([["/people/2"]]);
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(open).not.toHaveBeenCalled();
    // Nothing in the dialog goes around the link.
    expect(readFileSync(join(__dirname, "../components/SearchDialog.tsx"), "utf8")).not.toMatch(/useRouter|router\./);
  });
});

describe("recent bills that arrive late", () => {
  const late = (id: string): SearchItem => ({ kind: "bills", id, href: `/bills/${id}`, number: `HB ${id}`, title: `Bill ${id}`, context: "WA" });

  it("go above the actions and leave the marked action marked", async () => {
    bills.rows = [late("1"), late("2")];
    const d = dialog("/w/late-moved");
    d.press("ArrowDown");
    d.press("ArrowDown");
    expect(d.active()).toBe("Show Board view");
    await d.loadRecent();
    expect(d.rows().slice(0, 3)).toEqual(["Bill 1", "Bill 2", "Show Activity view"]);
    expect(d.active()).toBe("Show Board view");
    d.press("Enter");
    expect(clicked).toHaveBeenCalledWith(`${LIST}?pos=oppose&view=board`);
  });

  it("leave the first row marked too, and a row that is gone gives way to the first", async () => {
    bills.rows = [late("1")];
    const d = dialog("/w/late-first");
    await d.loadRecent();
    expect(d.active()).toBe("Show Activity view");
    d.press("ArrowUp");
    expect(d.active()).toBe("Bill 1");
    d.type(">");
    expect(d.active()).toBe("Show Activity view");
  });
});

describe("a signed-out reader's recent pages", () => {
  const row: SearchItem = { kind: "votes", id: "v", href: "/votes/v", number: "HB 1", title: "Final passage", context: "House" };

  it("show above the actions, for a signed-out reader on the public site only", () => {
    recentRows.push(row);
    expect(dialog(null).rows()).toEqual(["Final passage", "Go to Hearings", "Switch to dark theme"]);
    h.slots = [];
    store.signedIn = true;
    expect(dialog(null).rows()).toEqual(["Go to Hearings", "Switch to dark theme"]);
    h.slots = [];
    store.signedIn = false;
    expect(dialog("/w/acme").rows()).not.toContain("Final passage");
  });

  it("are recorded for a signed-out reader's bill, vote, or legislator page only", () => {
    const visit = (path: string) => {
      nav.path = path;
      draw(KeyboardShortcuts, undefined as never);
      h.effects.filter((fn) => String(fn).includes("watchRecentView")).forEach((fn) => fn());
    };
    visit("/bills/wa/2025-2026/hb-1427");
    expect(watch).toHaveBeenCalledWith("/bills/wa/2025-2026/hb-1427");
    visit("/hearings");
    store.signedIn = true;
    visit("/bills/wa/2025-2026/hb-1");
    expect(watch).toHaveBeenCalledTimes(1);
  });
});

describe("X and P on a workspace table row", () => {
  const key = (k: string, target: object = { tagName: "A" }) => ({ key: k, metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, target });

  it("are read only in a workspace, outside fields, and M does nothing", () => {
    const ws = { pathname: "/w/acme" };
    expect(interpretKey(key("x"), null, ws).action).toEqual({ type: "pick" });
    expect(interpretKey(key("p"), null, ws).action).toEqual({ type: "position" });
    expect(interpretKey(key("m"), null, ws).action).toBeNull();
    for (const k of ["x", "p"]) {
      expect(interpretKey(key(k), null, { pathname: "/bills" }).action).toBeNull();
      expect(interpretKey(key(k, { tagName: "INPUT", type: "text" }), null, ws).action).toBeNull();
      expect(interpretKey({ ...key(k), metaKey: true }, null, ws).action).toBeNull();
    }
  });

  /** Presses `k` with focus in a row holding `parts`, through the real document listener. */
  function pressIn(parts: Record<string, unknown> | null, k: string, repeat = false) {
    nav.path = "/w/acme";
    let listener: (e: unknown) => void = () => undefined;
    const row = parts && { querySelector: (s: string) => parts[s] ?? null };
    vi.stubGlobal("window", { addEventListener: () => undefined });
    vi.stubGlobal("document", {
      activeElement: { closest: (s: string) => (s === "main table.t tbody tr" ? row : null) },
      querySelectorAll: () => [],
      addEventListener: (type: string, fn: (e: unknown) => void) => void (type === "keydown" && (listener = fn)),
    });
    draw(KeyboardShortcuts, undefined as never);
    h.effects.filter((fn) => String(fn).includes("onKey")).forEach((fn) => fn());
    const preventDefault = vi.fn();
    listener({ ...key(k), repeat, preventDefault });
    return preventDefault;
  }
  const BOX = "input[data-bulk-row]";
  const MENU = 'button.pos-mark[aria-haspopup="listbox"]';
  const menu = (expanded: string) => ({ getAttribute: () => expanded, scrollIntoView: vi.fn(), focus: vi.fn(), dispatchEvent: vi.fn(), click: vi.fn() });

  it("X clicks the row's box, so the bulk bar counts it, once per press", () => {
    const box = { click: vi.fn() };
    expect(pressIn({ [BOX]: box }, "x")).toHaveBeenCalled();
    expect(box.click).toHaveBeenCalledTimes(1);
    pressIn({ [BOX]: box }, "x", true);
    expect(box.click).toHaveBeenCalledTimes(1);
  });

  it("P focuses the row's position menu and opens it on the current grade, never by a click", () => {
    vi.stubGlobal("KeyboardEvent", class { constructor(public type: string, public init: { key: string }) {} });
    const closed = menu("false");
    expect(pressIn({ [MENU]: closed }, "p")).toHaveBeenCalled();
    expect(closed.focus).toHaveBeenCalled();
    expect(closed.dispatchEvent.mock.calls[0]![0]).toMatchObject({ type: "keydown", init: { key: "ArrowDown", bubbles: true } });
    expect(closed.click).not.toHaveBeenCalled();
    const opened = menu("true");
    pressIn({ [MENU]: opened }, "p");
    expect(opened.dispatchEvent).not.toHaveBeenCalled();
  });

  it("leave the key alone with no row in focus, or a row without the control", () => {
    for (const k of ["x", "p"]) {
      expect(pressIn(null, k)).not.toHaveBeenCalled();
      expect(pressIn({}, k)).not.toHaveBeenCalled();
    }
  });

  it("find the controls the table really draws", () => {
    const html = renderToStaticMarkup(<PositionSelect value="support" stamp={null} label="Position" onChange={async () => ({ ok: true })} />);
    expect(html).toMatch(/<button type="button" aria-haspopup="listbox"[^>]*class="pos-mark /);
    expect(readFileSync(join(__dirname, "../components/BillTable.tsx"), "utf8")).toMatch(/type="checkbox"[^>]*data-bulk-row=""/);
  });

  it("are in the shortcuts dialog inside a workspace only, after J and K", () => {
    const keys = (inWorkspace: boolean) => shortcutsFor("page", inWorkspace).map((s) => s.keys[0]);
    expect(keys(true).slice(2, 6)).toEqual(["J", "K", "X", "P"]);
    expect(keys(false)).toEqual(SHORTCUTS.map((s) => s.keys[0]));
    nav.path = "/w/acme";
    expect(renderToStaticMarkup(<KeysHelp onClose={() => undefined} />)).toContain("<kbd>P</kbd>");
    nav.path = "/bills";
    expect(renderToStaticMarkup(<KeysHelp onClose={() => undefined} />)).not.toContain("<kbd>X</kbd>");
  });
});
