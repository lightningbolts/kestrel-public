// K-798 sidebar: the search field debounces and replaces the list, a pin toggles and moves a row,
// Delete waits behind a six-second Undo toast (and flushes on a second delete, close, or pagehide),
// and Rename still saves on Enter and cancels on Esc. The controllers are plain modules, and the
// markup is rendered to a string, so this file needs no DOM.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ChatsList, type ChatsListProps } from "@/components/assistant/ChatsList";
import { CHAT_COPY } from "@/lib/assistant/client/copy";
import { CHAT_TOOLS_COPY } from "@/lib/assistant/client/dialog-copy";
import { chatTitle, CHATS_INITIAL, chatsReducer, renameKey, withPin } from "@/lib/assistant/client/chats";
import type { ThreadListState, ThreadSearchResult, ThreadSummary } from "@/lib/assistant/client/history";
import {
  createSearchController,
  EMPTY_SEARCH,
  searchActive,
  searchLine,
  searchRows,
  type SearchState,
} from "@/lib/assistant/client/search";
import {
  createUndoController,
  withoutPending,
  type UndoEntry,
  type UndoUpdate,
} from "@/lib/assistant/client/undo";

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

function thread(n: number, pinned = false): ThreadSummary {
  return {
    id: id(n),
    title: `Chat ${n}`,
    updatedAt: `2026-12-${String(10 + n).padStart(2, "0")}T10:00:00.000Z`,
    messageCount: 2,
    workspaceId: null,
    pinned,
  };
}

function list(threads: ThreadSummary[] = [thread(1), thread(2)]): ThreadListState {
  return { status: "ready", threads, next: null, nearCap: false };
}

function result(n: number, snippet: string | null): ThreadSearchResult {
  return { ...thread(n), title: `Housing result ${n}`, snippet };
}

function props(over: Partial<ChatsListProps> = {}): ChatsListProps {
  return {
    state: list(),
    onNew: () => undefined,
    onChoose: () => undefined,
    onMore: () => undefined,
    onRetry: () => undefined,
    onRename: async () => true,
    onDelete: async () => true,
    onDeleteAll: async () => true,
    ...over,
  };
}

const timers = {
  schedule: (run: () => void, ms: number) => setTimeout(run, ms) as unknown,
  clear: (handle: unknown) => clearTimeout(handle as ReturnType<typeof setTimeout>),
};

describe("the sidebar markup", () => {
  it("draws a labelled search field, the row actions, and the reserved slots", () => {
    const html = renderToStaticMarkup(<ChatsList {...props({ onPin: async () => true })} />);
    expect(html).toContain('type="search"');
    expect(html).toContain(`placeholder="${CHAT_TOOLS_COPY.search_label}"`);
    expect(html).toContain(CHAT_TOOLS_COPY.search_label);
    expect(html).toContain('class="ask-chats-search-state"');
    expect(html).toContain('class="ask-chats-toast"');
    expect(html).toContain('class="ask-chats-more"');
    expect(html).toContain(CHAT_COPY.rename);
    expect(html).not.toContain("Pinned</h3>");
    expect(html).toContain("Recents</h3>");
    expect(html).toContain('aria-haspopup="menu"');
    expect(html).not.toContain("<time");
    expect(html).toContain(CHAT_COPY.delete);
  });

  it("says Pin or Unpin, presses the right state, and fills a pinned pin", () => {
    const html = renderToStaticMarkup(
      <ChatsList {...props({ state: list([thread(1, true), thread(2)]), onPin: async () => true })} />,
    );
    expect(html).toContain("Pinned</h3>");
    expect(html).toContain('aria-checked="true"');
    expect(html).toContain('aria-checked="false"');
    expect(html).toContain(`title="${CHAT_TOOLS_COPY.unpin}"`);
    expect(html).toContain(`title="${CHAT_TOOLS_COPY.pin}"`);
    expect(html).toContain('fill="currentColor"');
    expect(html.match(/data-pinned=""/g)).toHaveLength(1);
  });

  it("keeps the title-line pin slot on every row, filled only when pinned", () => {
    const html = renderToStaticMarkup(
      <ChatsList {...props({ state: list([thread(1, true), thread(2)]), onPin: async () => true })} />,
    );
    expect(html.match(/class="ask-chat-pin-slot"/g)).toHaveLength(2);
    expect(html.match(/class="ask-chat-pin-mark"/g)).toHaveLength(1);
  });

  it("shows no pin button when the list cannot pin", () => {
    const html = renderToStaticMarkup(<ChatsList {...props()} />);
    expect(html).not.toContain('class="btn link small ask-chat-pin"');
    expect(html).not.toContain("ask-chat-pin-icon");
  });
});

describe("the search field", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  function controller(search: (query: string) => Promise<ThreadSearchResult[]>) {
    let state: SearchState = EMPTY_SEARCH;
    const control = createSearchController({
      search,
      ...timers,
      onChange: (next) => {
        state = next;
      },
    });
    return {
      control,
      get state() {
        return state;
      },
    };
  }

  it("waits 250 ms, replaces the list, and clears without another fetch", async () => {
    const search = vi.fn(async () => [result(9, "the housing levy passed")]);
    const view = controller(search);
    view.control.setQuery("levy");
    await vi.advanceTimersByTimeAsync(249);
    expect(search).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(search).toHaveBeenCalledWith("levy");
    expect(searchActive(view.state)).toBe(true);
    expect(searchRows(view.state)[0]?.title).toBe("Housing result 9");
    expect(searchRows(view.state)[0]?.snippet).toBe("the housing levy passed");

    view.control.setQuery("");
    expect(view.state.results).toBeNull();
    expect(searchActive(view.state)).toBe(false);
    await vi.advanceTimersByTimeAsync(250);
    expect(search).toHaveBeenCalledTimes(1);
  });

  it("says one line when nothing matches and one while the field is too short", async () => {
    const search = vi.fn(async () => []);
    const view = controller(search);
    view.control.setQuery("zzz");
    await vi.advanceTimersByTimeAsync(250);
    expect(searchRows(view.state)).toEqual([]);
    expect(searchLine(view.state)).toBe(CHAT_TOOLS_COPY.search_empty);

    view.control.setQuery("z");
    await vi.advanceTimersByTimeAsync(250);
    expect(search).toHaveBeenCalledTimes(1);
    expect(searchLine(view.state)).toBe(CHAT_TOOLS_COPY.search_short);
  });

  it("keeps one request in flight and runs the newest query after it", async () => {
    const pending: { release?: (rows: ThreadSearchResult[]) => void } = {};
    let calls = 0;
    const search = vi.fn(async () => {
      calls += 1;
      if (calls === 1) {
        return new Promise<ThreadSearchResult[]>((resolve) => {
          pending.release = resolve;
        });
      }
      return [result(9, "second")];
    });
    const view = controller(search);
    view.control.setQuery("levy");
    await vi.advanceTimersByTimeAsync(250);
    expect(search).toHaveBeenCalledTimes(1);

    view.control.setQuery("housing");
    await vi.advanceTimersByTimeAsync(250);
    expect(search).toHaveBeenCalledTimes(1);

    pending.release?.([result(8, "first")]);
    await vi.advanceTimersByTimeAsync(0);
    await Promise.resolve();
    expect(search).toHaveBeenCalledTimes(2);
    expect(search.mock.calls[1]).toEqual(["housing"]);
  });
});

describe("delete with Undo", () => {
  const entry = (n: number, wasOpen = false): UndoEntry => ({ id: id(n), title: `Chat ${n}`, wasOpen });

  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  function harness(remove = vi.fn(async () => true)) {
    let pending: UndoEntry | null = null;
    const onPending = vi.fn((update: UndoUpdate) => {
      pending = typeof update === "function" ? update(pending) : update;
    });
    const onStart = vi.fn();
    const onUndo = vi.fn();
    const onFailed = vi.fn();
    const control = createUndoController({
      remove,
      ...timers,
      onPending,
      onStart,
      onUndo,
      onFailed,
    });
    return {
      control,
      remove,
      onStart,
      onUndo,
      onFailed,
      get pending() {
        return pending;
      },
    };
  }

  it("hides the row at once, sends nothing for six seconds, then deletes", async () => {
    const view = harness();
    view.control.start(entry(1));
    expect(view.pending).toEqual(entry(1));
    expect(view.onStart).toHaveBeenCalledWith(id(1));
    expect(withoutPending(list().threads, view.pending).map((item) => item.id)).toEqual([id(2)]);
    expect(view.remove).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(5_999);
    expect(view.remove).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(view.remove).toHaveBeenCalledWith(id(1));
    expect(view.pending).toBeNull();
  });

  it("Undo puts the row back and sends nothing", async () => {
    const view = harness();
    view.control.start(entry(1, true));
    view.control.undo();
    expect(view.pending).toBeNull();
    expect(view.onUndo).toHaveBeenCalledWith(id(1), true);
    expect(withoutPending(list().threads, view.pending).map((item) => item.id)).toEqual([id(1), id(2)]);
    await vi.advanceTimersByTimeAsync(7_000);
    expect(view.remove).not.toHaveBeenCalled();
  });

  it("flushes the first delete when another starts", async () => {
    const view = harness();
    view.control.start(entry(1));
    view.control.start(entry(2));
    expect(view.remove).toHaveBeenCalledWith(id(1));
    await vi.advanceTimersByTimeAsync(6_000);
    expect(view.remove).toHaveBeenCalledWith(id(2));
    expect(view.remove).toHaveBeenCalledTimes(2);
  });

  it("flushes on pagehide and on close", async () => {
    const view = harness();
    view.control.start(entry(1));
    await view.control.flush();
    expect(view.remove).toHaveBeenCalledWith(id(1));

    const second = harness();
    second.control.start(entry(1));
    await second.control.flush();
    expect(second.remove).toHaveBeenCalledWith(id(1));
    expect(second.onFailed).not.toHaveBeenCalled();
  });

  it("puts the row back and says so when the DELETE fails", async () => {
    const view = harness(vi.fn(async () => false));
    view.control.start(entry(1));
    expect(withoutPending(list().threads, view.pending).map((item) => item.id)).toEqual([id(2)]);
    await vi.advanceTimersByTimeAsync(6_000);
    expect(view.pending).toBeNull();
    expect(withoutPending(list().threads, view.pending).map((item) => item.id)).toEqual([id(1), id(2)]);
    expect(view.onFailed).toHaveBeenCalledTimes(1);
    expect(view.control.failureNote).toBe(CHAT_COPY.delete_failed);
  });
});

describe("rename stays inline", () => {
  it("saves on Enter (the form submit) and cancels on Esc", () => {
    const start = chatsReducer(CHATS_INITIAL, { type: "start-rename", id: id(1), title: "Chat 1" });
    expect(start.editing).toEqual({ id: id(1), value: "Chat 1" });

    const typed = chatsReducer(start, { type: "edit", value: "  A better name  " });
    const saved = chatsReducer(typed, { type: "commit-rename" });
    expect(chatTitle("  A better name  ")).toBe("A better name");
    expect(saved.editing).toBeNull();

    expect(renameKey("Escape")).toBe("cancel");
    expect(renameKey("Enter")).toBeNull();
    expect(chatsReducer(start, { type: "cancel-rename" }).editing).toBeNull();
  });

  it("updates a pin in a search result too", () => {
    const rows = [result(9, null)];
    const pinned = withPin(rows, id(9), true);
    expect(pinned?.[0]?.pinned).toBe(true);
    expect(rows[0]?.pinned).not.toBe(true);
    expect(withPin(null, id(9), true)).toBeNull();
  });
});
