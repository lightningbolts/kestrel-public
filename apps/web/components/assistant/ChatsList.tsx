"use client";
// The saved chat list inside the Ask Kestrel drawer (K-743, K-798). Pinned chats first, then
// newest, one keyset page at a time. Search (2 to 80 characters, debounced) replaces the list
// while a query is present; Rename edits in place. Delete removes the row at once and holds the
// DELETE behind a six-second Undo toast. Delete all keeps the site's confirm step. The search,
// toast, and More slots keep their height, so nothing moves when a state changes (decision 0526).
import { createContext, useContext, useReducer, useEffect, useId, useRef, useState, type FormEvent } from "react";
import { menuPlacement } from "@/lib/menuPlacement";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { ChatIcon } from "./ChatIcon";
import { useHoverGlide } from "@/lib/glide";
import { CHAT_COPY } from "@/lib/assistant/client/copy";
import { CHAT_TOOLS_COPY } from "@/lib/assistant/client/dialog-copy";
import { chatTitle, CHATS_INITIAL, chatsReducer, renameKey, withPin } from "@/lib/assistant/client/chats";
import type { ThreadListState, ThreadSearchResult, ThreadSummary } from "@/lib/assistant/client/history";
import {
  createSearchController,
  EMPTY_SEARCH,
  searchActive as searchIsActive,
  searchLine as searchLineFor,
  searchRows as searchRowList,
  type SearchState,
} from "@/lib/assistant/client/search";
import { createUndoController, withoutPending, type UndoEntry } from "@/lib/assistant/client/undo";

export type ChatsListProps = {
  state: ThreadListState;
  /** The chat open in the conversation, marked current in the sidebar (K-795). */
  currentId?: string | null;
  /** Where a "session ended" state's Sign in link goes, back to the current page (K-887). */
  signInHref?: string;
  onNew: () => void;
  onChoose: (id: string) => void;
  onMore: () => void;
  onRetry: () => void;
  onRename: (id: string, title: string) => Promise<boolean>;
  onDelete: (id: string) => Promise<boolean>;
  onDeleteAll: () => Promise<boolean>;
  /** Pin or unpin one chat (K-798). */
  onPin?: (id: string, pinned: boolean) => Promise<boolean>;
  /** Search the reader's chats; resolving with the matches (K-798). */
  onSearch?: (query: string) => Promise<ThreadSearchResult[]>;
  /** The row left the list now; the DELETE has not been sent yet (K-798). */
  onDeleteStart?: (id: string) => void;
  /** Undo put the row back; reopen the chat when it was the open one (K-798). */
  onUndo?: (id: string, wasOpen: boolean) => void;
};

/** One inline pushpin; filled when the chat is pinned. */
function PinIcon({ filled }: { filled: boolean }) {
  return (
    <svg
      className="ask-chat-pin-icon"
      viewBox="0 0 16 16"
      width="14"
      height="14"
      fill={filled ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M6.5 1.5h3l-.6 4 2.6 2.5V9H9v4.5l-1 1-1-1V9H3.5V8l2.6-2.5z" />
    </svg>
  );
}

/** A small, quiet pin at the start of a pinned row's title; unpinned rows keep an empty slot. */
function PinMark() {
  return (
    <svg
      className="ask-chat-pin-mark"
      viewBox="0 0 16 16"
      width="12"
      height="12"
      fill="currentColor"
      aria-hidden="true"
    >
      <path d="M6.5 1.5h3l-.6 4 2.6 2.5V9H9v4.5l-1 1-1-1V9H3.5V8l2.6-2.5z" />
    </svg>
  );
}

/** The two menus always enter the same six-second Undo window. */
export function deleteItem(thread: ThreadSummary, currentId: string | null, undo: ReturnType<typeof createUndoController>) {
  return (
    <button type="button" role="menuitem" className="ask-chat-menu-item danger"
      onClick={() => undo.start({ id: thread.id, title: thread.title, wasOpen: currentId === thread.id })}>
      <ChatIcon name="trash" />{CHAT_COPY.delete}
    </button>
  );
}

const ChatSlots = createContext<{ sidebar: React.ReactNode; title: React.ReactNode; feedback: React.ReactNode } | null>(null);

export function ChatSlot({ name }: { name: "sidebar" | "title" | "feedback" }) {
  return useContext(ChatSlots)![name];
}

/** One owner for search results, inline rename and deferred delete across both surfaces. */
export function ChatsList({
  children, download, collapsed,
  state,
  currentId = null,
  signInHref = "/sign-in",
  onNew,
  onChoose,
  onMore,
  onRetry,
  onRename,
  onDelete,
  onDeleteAll,
  onPin,
  onSearch,
  onDeleteStart,
  onUndo,
}: ChatsListProps & { children?: React.ReactNode; download?: React.ReactNode; collapsed?: boolean }) {
  const [renameInHead, setRenameInHead] = useState(false);
  const [ui, dispatch] = useReducer(chatsReducer, CHATS_INITIAL);
  // The site's sliding row highlight (lib/glide.ts) instead of a shade per row (K-802).
  // K-1027: one shade for New chat, Search chats and every row, clipped to the list's scroller.
  const chatsRoot = useRef<HTMLDivElement>(null);
  useHoverGlide(chatsRoot, ".ask-new, .ask-chats-search:not([data-open]), .ask-chat-row", undefined, ".ask-chats-list");
  const opener = useRef<HTMLElement | null>(null);
  const searchId = useId();
  const [searchOpen, setSearchOpen] = useState(false);
  // Opened from the keyboard, the field shows the focus ring; opened by a click, only its rim fades in.
  const [searchByKey, setSearchByKey] = useState(false);
  const searchInput = useRef<HTMLInputElement>(null);
  const searchButton = useRef<HTMLButtonElement>(null);
  const clearButton = useRef<HTMLButtonElement>(null);

  // Search state: the controller debounces the field, keeps one request in flight, and holds the
  // newest query for after it.
  const onSearchRef = useRef(onSearch);
  onSearchRef.current = onSearch;
  const [search, setSearch] = useState<SearchState>(EMPTY_SEARCH);
  const [searchControl] = useState(() =>
    createSearchController({
      search: onSearchRef.current ? (value) => onSearchRef.current!(value) : undefined,
      schedule: (run, ms) => setTimeout(run, ms),
      clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
      onChange: setSearch,
    }),
  );

  // Delete is optimistic: the row hides now, and the toast's six seconds decide whether DELETE
  // runs. One pending delete at a time; a second one flushes the first.
  const [pending, setPending] = useState<UndoEntry | null>(null);
  const [pinBusy, setPinBusy] = useState(false);
  const onDeleteRef = useRef(onDelete);
  onDeleteRef.current = onDelete;
  const onDeleteStartRef = useRef(onDeleteStart);
  onDeleteStartRef.current = onDeleteStart;
  const onUndoRef = useRef(onUndo);
  onUndoRef.current = onUndo;
  const [undoControl] = useState(() =>
    createUndoController({
      schedule: (run, ms) => setTimeout(run, ms),
      clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
      remove: async (id) => {
        const ok = await onDeleteRef.current(id);
        const rows = searchControl.state.results;
        if (ok && rows) searchControl.setResults(rows.filter((row) => row.id !== id));
        return ok;
      },
      onPending: setPending,
      onStart: (id) => { dispatch({ type: "note", note: null }); onDeleteStartRef.current?.(id); },
      onUndo: (id, wasOpen) => onUndoRef.current?.(id, wasOpen),
      onFailed: () => dispatch({ type: "note", note: CHAT_COPY.delete_failed }),
    }),
  );

  useEffect(() => {
    if (!ui.confirm && opener.current) {
      opener.current.focus({ preventScroll: true });
      opener.current = null;
    }
  }, [ui.confirm]);

  useEffect(() => () => searchControl.dispose(), [searchControl]);

  // Closing the dialog (this unmounts) and leaving the page both send the held DELETE.
  useEffect(() => {
    const leave = () => void undoControl.flush();
    window.addEventListener("pagehide", leave);
    return () => {
      window.removeEventListener("pagehide", leave);
      void undoControl.flush();
    };
  }, [undoControl]);

  function undoDelete() {
    undoControl.undo();
  }

  async function togglePin(thread: ThreadSummary) {
    if (!onPin || pinBusy) return;
    setPinBusy(true);
    const next = !thread.pinned;
    const ok = await onPin(thread.id, next);
    if (ok) {
      // A search result is its own list, so a successful pin updates it here too.
      searchControl.setResults(withPin(searchControl.state.results, thread.id, next));
    } else {
      dispatch({ type: "note", note: CHAT_TOOLS_COPY.pin_failed });
    }
    setPinBusy(false);
  }

  function startRename(thread: ThreadSummary, header: boolean) {
    setRenameInHead(header);
    dispatch({ type: "start-rename", id: thread.id, title: thread.title });
  }

  async function saveRename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ui.editing || ui.busy) return;
    const title = chatTitle(ui.editing.value);
    if (!title) return;
    dispatch({ type: "busy", busy: true });
    const ok = await onRename(ui.editing.id, title);
    if (ok) {
      const rows = searchControl.state.results;
      if (rows) searchControl.setResults(rows.map((row) => row.id === ui.editing?.id ? { ...row, title } : row));
      dispatch({ type: "commit-rename" });
    }
    else dispatch({ type: "note", note: CHAT_COPY.rename_failed });
    dispatch({ type: "busy", busy: false });
  }

  function onRenameKey(event: { key: string; preventDefault: () => void }) {
    if (renameKey(event.key) === "cancel") {
      event.preventDefault();
      dispatch({ type: "cancel-rename" });
    }
  }

  async function removeAll() {
    if (ui.busy) return;
    if (undoControl.pending()) await undoControl.flush();
    dispatch({ type: "busy", busy: true });
    const ok = await onDeleteAll();
    if (ok) dispatch({ type: "done" });
    else dispatch({ type: "note", note: CHAT_COPY.delete_all_failed });
    dispatch({ type: "busy", busy: false });
  }

  const loading = state.status === "loading";
  const moreShown = state.next !== null || (loading && state.threads.length > 0);

  const searchActive = searchIsActive(search);
  const searchRows = searchRowList(search);
  const searchLine = searchLineFor(search);
  const visibleThreads = withoutPending(state.threads, pending);

  const pins = visibleThreads.filter((thread) => thread.pinned);
  const groups = searchActive
    ? [{ heading: "", threads: withoutPending(searchRows, pending) }]
    : [
        ...(pins.length ? [{ heading: CHAT_TOOLS_COPY.pinned, threads: pins }] : []),
        { heading: CHAT_TOOLS_COPY.recents, threads: visibleThreads.filter((thread) => !thread.pinned) },
      ];

  function pinButton(thread: ThreadSummary) {
    if (!onPin) return null;
    return (
      <button
        type="button"
        role="menuitemcheckbox"
        className="ask-chat-menu-item ask-chat-pin"
        aria-checked={Boolean(thread.pinned)}
        aria-label={thread.pinned ? CHAT_TOOLS_COPY.unpin : CHAT_TOOLS_COPY.pin}
        title={thread.pinned ? CHAT_TOOLS_COPY.unpin : CHAT_TOOLS_COPY.pin}
        disabled={pinBusy}
        onClick={() => void togglePin(thread)}
      >
        <PinIcon filled={Boolean(thread.pinned)} />
        {thread.pinned ? CHAT_TOOLS_COPY.unpin : CHAT_TOOLS_COPY.pin}
      </button>
    );
  }

  const editor = ui.editing ? (
    <form className="ask-chat-rename" onSubmit={(event) => void saveRename(event)}>
      <label className="sr-only" htmlFor={`chat-rename-${ui.editing.id}`}>
        {CHAT_COPY.rename_label}
      </label>
      <input
        id={`chat-rename-${ui.editing.id}`}
        type="text"
        autoFocus
        onFocus={event => event.currentTarget.select()}
        maxLength={120}
        value={ui.editing.value}
        disabled={ui.busy}
        onChange={(event) => dispatch({ type: "edit", value: event.target.value })}
        onKeyDown={onRenameKey}
      />
    </form>
  ) : null;

  function menu(thread: ThreadSummary, header: boolean) {
    return (
      <ChatMenu key={thread.id} title={thread.title} header={header}>
        <button type="button" role="menuitem" className="ask-chat-menu-item" onClick={() => startRename(thread, header)}>
          <ChatIcon name="edit" />{CHAT_COPY.rename}
        </button>
        {pinButton(thread)}
        {header ? download : null}
        {deleteItem(thread, currentId, undoControl)}
      </ChatMenu>
    );
  }

  const toast = pending ? (
    <span className="ask-chat-toast-line">
      {CHAT_TOOLS_COPY.deleted}{" "}
      <button type="button" className="btn link small" onClick={undoDelete}>
        {CHAT_TOOLS_COPY.undo}
      </button>
    </span>
  ) : null;
  const current = visibleThreads.find(thread => thread.id === currentId);
  const title = current && (renameInHead && ui.editing?.id === current.id ? editor : menu(current, true));
  const sidebar = (
    <div className="ask-chats" ref={chatsRoot}>
      <button type="button" className="ask-new" onClick={onNew}>
        <ChatIcon name="edit" />{CHAT_COPY.new_chat}
      </button>
      {/* K-1027: the row becomes the field. The icon and the words stay where they are (the label
          is the placeholder, in the same place), and only the rim and the clear button fade in. */}
      <div className="ask-chats-search" data-open={searchOpen ? "" : undefined} data-key={searchOpen && searchByKey ? "" : undefined}>
        <span className="ask-chats-search-rim" aria-hidden="true" />
        <span className="ask-chats-search-icon" aria-hidden="true"><ChatIcon name="search" /></span>
        <button type="button" ref={searchButton} hidden={searchOpen} aria-expanded={searchOpen}
          aria-controls={searchId}
          onClick={(event) => {
            setSearchByKey(event.detail === 0);
            setSearchOpen(true);
            requestAnimationFrame(() => searchInput.current?.focus({ preventScroll: true }));
          }}>
          <span className="ask-chats-search-label">{CHAT_TOOLS_COPY.search_label}</span>
        </button>
        <label className="sr-only" htmlFor={searchId}>
          {CHAT_TOOLS_COPY.search_label}
        </label>
        <input
          id={searchId}
          ref={searchInput}
          hidden={!searchOpen}
          onBlur={(event) => {
            if (search.query || event.relatedTarget === clearButton.current) return;
            setSearchOpen(false);
          }}
          type="search"
          value={search.query}
          placeholder={CHAT_TOOLS_COPY.search_label}
          autoComplete="off"
          onChange={(event) => searchControl.setQuery(event.target.value)}
          // In the capture phase, so the dialog's own Escape (which closes it) never sees this one.
          onKeyDownCapture={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              event.stopPropagation();
              searchControl.setQuery("");
              setSearchOpen(false);
              requestAnimationFrame(() => searchButton.current?.focus({ preventScroll: true }));
            }
          }}
        />
        <button type="button" ref={clearButton} className="ask-chats-search-clear ask-icon-button"
          aria-label={CHAT_TOOLS_COPY.search_clear} tabIndex={searchOpen && search.query ? 0 : -1}
          data-shown={searchOpen && search.query ? "" : undefined} hidden={!searchOpen}
          onClick={() => {
            searchControl.setQuery("");
            searchInput.current?.focus({ preventScroll: true });
          }}>
          <ChatIcon name="close" />
        </button>
      </div>
      {state.nearCap && !searchActive ? <p className="note ask-chat-note">{CHAT_COPY.near_cap}</p> : null}
      <p className="note ask-chat-status" role="status" aria-live="polite">
        {ui.note}
      </p>
      {state.status === "session" ? (
        <p className="ask-state" role="status">
          <span>{CHAT_COPY.session_ended}</span>{" "}
          <a className="btn link" href={signInHref}>
            {CHAT_COPY.session_ended_action}
          </a>{" "}
          <button type="button" className="btn link" onClick={onRetry}>
            {CHAT_COPY.retry}
          </button>
        </p>
      ) : null}
      {state.status === "error" && !searchActive ? (
        <p className="ask-state" role="status">
          <span>{CHAT_COPY.error}</span>{" "}
          <button type="button" className="btn link" onClick={onRetry}>
            {CHAT_COPY.retry}
          </button>
        </p>
      ) : null}
      {!searchActive && loading && state.threads.length === 0 ? <p className="note ask-chat-status">{CHAT_COPY.loading}</p> : null}
      {!searchActive && state.status === "ready" && state.threads.length === 0 ? <p className="note ask-chat-status">{CHAT_COPY.empty}</p> : null}
      <div className="ask-chats-list">
        {/* The results take the list's place with a fade, so nothing above them moves (K-1027). */}
        <div className="ask-chats-search-state">
          <p className="note ask-chat-search-note" role="status" aria-live="polite">
            {searchLine}
            {searchActive && search.failed && !search.searching ? (
              <button type="button" className="btn link small" onClick={() => searchControl.retry()}>
                {CHAT_COPY.retry}
              </button>
            ) : null}
          </p>
        </div>
        <div className="ask-chats-view" key={searchActive ? "search" : "list"} data-search={searchActive ? "" : undefined}>
        {groups.map(({ heading, threads }) => (
          <section key={heading}>
            {heading ? (
              <div className="ask-chats-heading">
                <h3>{heading}</h3>
                {heading === CHAT_TOOLS_COPY.recents && state.threads.length > 0 ? (
                  <ChatMenu title={heading}>
                    <button type="button" role="menuitem" className="ask-chat-menu-item"
                      onClick={(event) => {
                        opener.current = event.currentTarget.closest(".ask-chat-row-actions")?.querySelector("button") ?? null;
                        dispatch({ type: "ask-delete-all" });
                      }}>
                      <ChatIcon name="trash" />{CHAT_COPY.delete_all}
                    </button>
                  </ChatMenu>
                ) : null}
              </div>
            ) : null}
            <ul>
              {threads.map((thread) => (
                <li className="ask-chat-row" key={thread.id} data-pinned={thread.pinned ? "" : undefined}>
                  {!renameInHead && ui.editing?.id === thread.id ? editor : (
                    <>
                      <button
                        type="button"
                        className="ask-chat-open"
                        aria-current={currentId === thread.id ? "true" : undefined}
                        onClick={() => onChoose(thread.id)}
                      >
                        <span className={searchActive ? "ask-chat-search-line" : "ask-chat-title-line"}>
                          <span className="ask-chat-pin-slot" aria-hidden="true">
                            {thread.pinned ? <PinMark /> : null}
                          </span>
                          <span className="ask-chat-title">{thread.title}</span>
                          {thread.snippet ? <span className="ask-chat-snippet">{thread.snippet}</span> : null}
                        </span>
                      </button>
                      {menu(thread, false)}
                    </>
                  )}
                </li>
              ))}
            </ul>
          </section>
        ))}
        </div>
        {/* More ends the list it adds to and scrolls with it, so it never sits over a half-shown row. */}
        <div className="ask-chats-more">
          {!searchActive && moreShown ? (
            <button type="button" className="btn small" disabled={loading} onClick={onMore}>
              {CHAT_COPY.more}
            </button>
          ) : null}
        </div>
      </div>
      <div className="ask-chats-toast" role="status" aria-live="polite">
        {collapsed ? null : toast}
      </div>
      <div className="ask-chats-actions">
        {state.threads.length > 0 && !searchActive ? (
          ui.confirm?.kind === "all" ? (
            <ConfirmDialog
              title={CHAT_COPY.delete_all_confirm}
              action={CHAT_COPY.delete_all}
              busy={ui.busy}
              onConfirm={() => {
                void removeAll();
                return false;
              }}
              onClose={() => dispatch({ type: "cancel-confirm" })}
            />
          ) : null
        ) : null}
      </div>
    </div>
  );
  if (!children) return sidebar;
  const feedback = collapsed && (toast ?? ui.note);
  return (
    <ChatSlots.Provider value={{
      sidebar,
      title: title ?? CHAT_COPY.new_chat,
      feedback: feedback ? <div className="ask-feedback" role="status">{feedback}</div> : null,
    }}>
      {children}
    </ChatSlots.Provider>
  );
}

/** A native popover escapes the scrolling list and returns focus on Escape. */
function ChatMenu({ title, children, header }: { title: string; header?: boolean; children: React.ReactNode }) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  useHoverGlide(menu, '[role^="menuitem"]');
  const [open, setOpen] = useState(false);
  // Opened with the pointer, the menu itself takes focus, so no item shows a keyboard ring (K-808).
  const byPointer = useRef(false);
  return (
    <div className={header ? "ask-title-menu" : "ask-chat-row-actions"}>
      <button type="button" className={header ? "ask-title-button" : "ask-icon ask-icon-button"} ref={trigger} popoverTarget={id}
        onPointerDown={() => { byPointer.current = true; }}
        onKeyDown={() => { byPointer.current = false; }}
        aria-haspopup="menu" aria-expanded={open} aria-label={header ? title : CHAT_TOOLS_COPY.actions + " for " + title}>
        {header ? <span>{title}</span> : <ChatIcon name="more" />}
      </button>
      <div id={id} ref={menu} className="ask-chat-menu" popover="auto" role="menu" aria-label={title} tabIndex={-1}
        onToggle={(event) => {
          const menu = event.currentTarget;
          const visible = menu.matches(":popover-open");
          setOpen(visible);
          if (!visible) return;
          const rect = trigger.current!.getBoundingClientRect();
          const { up, maxHeight } = menuPlacement(rect, window.innerHeight, menu.scrollHeight);
          menu.style.maxHeight = maxHeight + "px";
          const left = header ? rect.left : rect.right - menu.offsetWidth;
          menu.style.left = Math.max(8, Math.min(left, window.innerWidth - menu.offsetWidth - 8)) + "px";
          menu.style.top = (up ? rect.top - menu.offsetHeight - 4 : rect.bottom + 4) + "px";
          if (byPointer.current) menu.focus({ preventScroll: true });
          else menu.querySelector<HTMLButtonElement>("button:enabled")?.focus({ preventScroll: true });
          byPointer.current = false;
        }}
        onClick={(event) => event.currentTarget.hidePopover()}
        onKeyDown={(event) => {
          if (event.key === "Tab") {
            event.currentTarget.hidePopover();
            return;
          }
          if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
          event.preventDefault();
          const items = [...event.currentTarget.querySelectorAll<HTMLButtonElement>("button:enabled")];
          // From the menu itself (opened with the pointer), Down goes to the first item, Up to the last.
          const index = event.target === event.currentTarget ? (event.key === "ArrowUp" ? 0 : -1) : items.indexOf(event.target as HTMLButtonElement);
          const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1
            : (index + (event.key === "ArrowUp" ? -1 : 1) + items.length) % items.length;
          items[next]?.focus();
        }}>
        {children}
      </div>
    </div>
  );
}
