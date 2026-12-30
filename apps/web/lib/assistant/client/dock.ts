// Ask Kestrel stays open while the reader uses the page (K-1027, decision 0898). Above 768 px the
// dialog is docked: a non-modal panel that stays open across client navigation, between the public
// site and a workspace, and after a full load in the same tab. Its open state, chat, scroll and
// sidebar live here in sessionStorage. A tab token in `window.name` ties them to this tab, because
// a tab opened from a link can start with a copy of the opener's sessionStorage: such a tab has no
// token and never opens the dialog by itself. First-load safe: no imports.

export type DockState = {
  /** The dialog is open (docked, or the phone sheet). */
  open: boolean;
  /** At 768 px and below: the chat is kept in a small bar at the bottom. */
  minimized: boolean;
  /** The live chat on screen, so a reload shows the same one. */
  chat: string | null;
  /** The conversation's scrollTop. */
  scroll: number;
  /** Whether the saved-chats sidebar was shown. */
  side: boolean | null;
  /** The model the reader picked: their key or the browser's own (K-1027 review). */
  model: "key" | "on_device" | null;
  /** Editing the last question, and the draft Esc puts back. */
  editing: boolean;
  restore: string;
};

export const DOCK_KEY = "kestrel.assistant.dock";
const NAME_PREFIX = "kestrel-ask:";
/** The dialog docks, without a scrim or a focus trap, above this width. */
export const DOCK_QUERY = "(min-width: 769px)";
/**
 * Where the docked dialog (360 px at its narrowest) and the bill side panel (480 px) both fit side
 * by side with their 16 px gaps. Narrower, the panel is a true modal over the dialog (K-1027 review).
 */
export const BESIDE_QUERY = "(min-width: 888px)";

/** The docked dialog, when it is open and has room beside the bill side panel. */
export function askBeside(): HTMLElement | null {
  if (typeof document === "undefined" || typeof window.matchMedia !== "function") return null;
  if (!window.matchMedia(BESIDE_QUERY).matches) return null;
  return document.querySelector<HTMLElement>(".ask-drawer[data-dock][open]");
}

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;
type Win = { name: string };

const CLOSED: DockState = { open: false, minimized: false, chat: null, scroll: 0, side: null, model: null, editing: false, restore: "" };

/** True where the dialog is docked (above 768 px). */
export function dockWide(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  return window.matchMedia(DOCK_QUERY).matches;
}

function token(win: Win): string | null {
  return win.name.startsWith(NAME_PREFIX) ? win.name.slice(NAME_PREFIX.length) : null;
}

/** This tab's saved state, or null when there is none or it was copied from another tab. */
export function readDock(storage: Store, win: Win): DockState | null {
  try {
    const raw = storage.getItem(DOCK_KEY);
    if (!raw) return null;
    const saved = JSON.parse(raw) as Partial<DockState> & { tab?: string };
    const mine = token(win);
    if (!mine || saved.tab !== mine) return null;
    return {
      open: saved.open === true,
      minimized: saved.minimized === true,
      chat: typeof saved.chat === "string" ? saved.chat : null,
      scroll: typeof saved.scroll === "number" && Number.isFinite(saved.scroll) ? Math.max(0, saved.scroll) : 0,
      side: typeof saved.side === "boolean" ? saved.side : null,
      model: saved.model === "key" || saved.model === "on_device" ? saved.model : null,
      editing: saved.editing === true,
      restore: typeof saved.restore === "string" ? saved.restore : "",
    };
  } catch {
    return null;
  }
}

/** Merge a change into this tab's state; storage that is full or disabled keeps nothing. */
export function writeDock(storage: Store, win: Win, change: Partial<DockState>): void {
  try {
    let mine = token(win);
    if (!mine) {
      mine = Math.random().toString(36).slice(2, 10);
      // Only a name this file set, or none, is replaced; a page that names its window keeps it.
      if (win.name && !win.name.startsWith(NAME_PREFIX)) return;
      win.name = NAME_PREFIX + mine;
    }
    const next = { ...CLOSED, ...(readDock(storage, win) ?? {}), ...change, tab: mine };
    if (!next.open && !next.minimized) {
      storage.removeItem(DOCK_KEY);
      return;
    }
    storage.setItem(DOCK_KEY, JSON.stringify(next));
  } catch {
    // No storage: the dialog still works, it just does not come back after a full load.
  }
}

/**
 * Which chat an opening shows (K-1027 review). A plain open goes to an answer that finished while
 * the dialog was shut; a dialog coming back (after a navigation or a reload, or from the minimized
 * bar) shows the chat it had, and a question from the page shows the current one.
 */
export function chatToOpen(input: { returning: boolean; question?: string; unreadId: string | null; currentId: string | null }): string | null {
  if (input.returning || input.question) return input.currentId;
  return input.unreadId ?? input.currentId;
}

/** The browser's own session storage and window, or null on the server or when refused. */
export function dockStorage(): { storage: Store; win: Win } | null {
  try {
    if (typeof window === "undefined" || !window.sessionStorage) return null;
    return { storage: window.sessionStorage, win: window };
  } catch {
    return null;
  }
}

export function patchDock(change: Partial<DockState>): void {
  const where = dockStorage();
  if (where) writeDock(where.storage, where.win, change);
}

export function loadDock(): DockState | null {
  const where = dockStorage();
  return where ? readDock(where.storage, where.win) : null;
}
