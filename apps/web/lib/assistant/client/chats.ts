// The saved chat list's own state (K-743): which row is being renamed, which confirm is open, and
// the one note line. Kept as a reducer so Enter, Esc, and the confirm step are testable without a
// browser.
import type { ThreadSearchResult } from "./history";

export type ChatsEdit = { id: string; value: string } | null;

export type ChatsConfirm = { kind: "one"; id: string; title: string } | { kind: "all" } | null;

export type ChatsState = {
  editing: ChatsEdit;
  confirm: ChatsConfirm;
  note: string | null;
  busy: boolean;
};

export const CHATS_INITIAL: ChatsState = { editing: null, confirm: null, note: null, busy: false };

export type ChatsEvent =
  | { type: "start-rename"; id: string; title: string }
  | { type: "edit"; value: string }
  | { type: "cancel-rename" }
  | { type: "commit-rename" }
  | { type: "ask-delete"; id: string; title: string }
  | { type: "ask-delete-all" }
  | { type: "cancel-confirm" }
  | { type: "note"; note: string | null }
  | { type: "busy"; busy: boolean }
  | { type: "done" };

/** A chat name is trimmed and 1 to 120 characters. */
export function chatTitle(value: string): string | null {
  const title = value.trim();
  return title.length >= 1 && title.length <= 120 ? title : null;
}

/** Esc cancels an inline rename; Enter is the form's own submit and saves it. */
export function renameKey(key: string): "cancel" | null {
  return key === "Escape" ? "cancel" : null;
}

/** A search result after its pin changed, without touching the other rows. */
export function withPin(
  rows: ThreadSearchResult[] | null,
  id: string,
  pinned: boolean,
): ThreadSearchResult[] | null {
  return rows?.map((row) => (row.id === id ? { ...row, pinned } : row)) ?? null;
}

/** Enter submits the edit; Esc cancels it. The form's submit and the input's key both land here. */
export function chatsReducer(state: ChatsState, event: ChatsEvent): ChatsState {
  switch (event.type) {
    case "start-rename":
      return { editing: { id: event.id, value: event.title }, confirm: null, note: null, busy: false };
    case "edit":
      return state.editing ? { ...state, editing: { ...state.editing, value: event.value } } : state;
    case "cancel-rename":
      return { ...state, editing: null };
    case "commit-rename":
      return state.editing && chatTitle(state.editing.value) !== null ? { ...state, editing: null } : state;
    case "ask-delete":
      return { ...state, editing: null, confirm: { kind: "one", id: event.id, title: event.title } };
    case "ask-delete-all":
      return { ...state, editing: null, confirm: { kind: "all" } };
    case "cancel-confirm":
      return { ...state, confirm: null };
    case "note":
      return { ...state, note: event.note };
    case "busy":
      return { ...state, busy: event.busy };
    case "done":
      return { ...state, editing: null, confirm: null, busy: false };
    default:
      return state;
  }
}
