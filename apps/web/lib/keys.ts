// Keyboard shortcuts (design spec section 10; K-34, decision 0041). The decision logic is pure so
// tests can drive it; components/Keyboard.tsx wires it to the document.

/** The parts of a KeyboardEvent the handler reads. */
export type KeyInput = {
  key: string;
  metaKey: boolean;
  ctrlKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
  target: unknown;
};

export type KeyAction =
  | { type: "search" }
  | { type: "help" }
  | { type: "row"; delta: 1 | -1 }
  /** On the focused workspace table row (K-920): tick its box, or open its position menu. */
  | { type: "pick" }
  | { type: "position" }
  | { type: "go"; href: string };

type TargetLike = {
  tagName?: string;
  type?: string;
  isContentEditable?: boolean;
  getAttribute?: (name: string) => string | null;
};

const NON_TEXT_INPUTS = new Set(["button", "checkbox", "radio", "submit", "reset", "range", "color", "file", "image"]);
const TEXT_ROLES = new Set(["textbox", "searchbox", "combobox", "spinbutton"]);

/** True when a key press on `target` is someone typing, so shortcuts must stay out of the way. */
export function isTypingTarget(target: unknown): boolean {
  if (!target || typeof target !== "object") return false;
  const t = target as TargetLike;
  if (t.isContentEditable) return true;
  const tag = (t.tagName ?? "").toUpperCase();
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag === "INPUT") return !NON_TEXT_INPUTS.has((t.type ?? "text").toLowerCase());
  const role = t.getAttribute?.("role");
  return role ? TEXT_ROLES.has(role) : false;
}

/** "/w/acme" for any page inside the acme workspace, or null outside one. */
export function workspaceBase(pathname: string): string | null {
  const m = /^\/w\/([^/]+)/.exec(pathname);
  return m ? `/w/${m[1]}` : null;
}

/**
 * The second key after G. G then V goes to the floor vote list, /votes (decision 0396; the home
 * page no longer has a votes section). Today is the workspace home, its activity feed.
 */
function goTarget(letter: string, pathname: string): string | null {
  const ws = workspaceBase(pathname);
  switch (letter) {
    case "w":
    case "t":
      return ws ?? "/w";
    case "v":
      return "/votes";
    case "h":
      return "/";
    default:
      return null;
  }
}

/**
 * Decide one key press. `pending` is "g" while a G sequence waits for its second key. Returns the
 * action to take, if any, and the new pending state.
 */
export function interpretKey(
  e: KeyInput,
  pending: string | null,
  ctx: { pathname: string },
): { action: KeyAction | null; pending: string | null } {
  const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
  // Cmd-K on a Mac, Ctrl-K elsewhere, works even from inside a field: it is not typing.
  if ((e.metaKey || e.ctrlKey) && !e.altKey && k === "k") return { action: { type: "search" }, pending: null };
  if (e.metaKey || e.ctrlKey || e.altKey) return { action: null, pending: null };
  if (isTypingTarget(e.target)) return { action: null, pending: null };
  if (pending === "g") {
    const href = goTarget(k, ctx.pathname);
    return { action: href ? { type: "go", href } : null, pending: null };
  }
  // Shift and / is ? on a US layout; some keyboards and drivers report the unshifted key.
  if (k === "/" && e.shiftKey) return { action: { type: "help" }, pending: null };
  switch (k) {
    case "/":
      return { action: { type: "search" }, pending: null };
    case "?":
      return { action: { type: "help" }, pending: null };
    case "j":
      return { action: { type: "row", delta: 1 }, pending: null };
    case "k":
      return { action: { type: "row", delta: -1 }, pending: null };
    // Only a workspace table has row boxes and position menus. The caller does nothing, and leaves
    // the key alone, when no such row has focus.
    case "x":
      return { action: workspaceBase(ctx.pathname) ? { type: "pick" } : null, pending: null };
    case "p":
      return { action: workspaceBase(ctx.pathname) ? { type: "position" } : null, pending: null };
    case "g":
      return { action: null, pending: "g" };
    default:
      return { action: null, pending: null };
  }
}

/** What owns the keyboard while open: a native dialog, or a modal like the phone folder drawer. */
export const MODAL_SELECTOR = 'dialog[open], [aria-modal="true"]';

type ModalRoot = { querySelectorAll(selector: string): ArrayLike<{ getClientRects(): ArrayLike<unknown> }> };

/**
 * True while a dialog or modal is on screen. A match that is in the page but not shown does not
 * count (K-448): the public site menu's panel keeps aria-modal="true" inside its closed details, and
 * counting it turned off every shortcut on the public pages.
 */
export function modalOpen(root: ModalRoot): boolean {
  return Array.from(root.querySelectorAll(MODAL_SELECTOR)).some((el) => el.getClientRects().length > 0);
}

/** How long a G waits for its second key. */
export const SEQUENCE_MS = 1200;

/** The row J or K moves to: the first or last when none has focus, and no wrap at the ends. */
export function nextRow(count: number, current: number, delta: 1 | -1): number | null {
  if (count <= 0) return null;
  if (current < 0) return delta > 0 ? 0 : count - 1;
  return Math.min(count - 1, Math.max(0, current + delta));
}

/** The part of a focused table row that X and P read. */
type RowLike = { querySelector(selector: string): unknown };

/** The row's box for the bulk bar (BillTable `select`), or null on a table with none. */
export function rowPickBox(row: RowLike): HTMLInputElement | null {
  return row.querySelector("input[data-bulk-row]") as HTMLInputElement | null;
}

/** The row's position menu button (PositionSelect), or null for a reader who cannot set one. */
export function rowPositionButton(row: RowLike): HTMLButtonElement | null {
  return row.querySelector('button.pos-mark[aria-haspopup="listbox"]') as HTMLButtonElement | null;
}

/**
 * The shortcuts as the help dialog shows them to a reader with this "Open bills in" choice
 * (K-164, decision 0222): Enter on a bill row does what a click on it does. Inside a workspace the
 * table row keys follow the row keys (K-920); elsewhere they do nothing, so they are not listed.
 */
export function shortcutsFor(billOpen: "page" | "panel", inWorkspace = false): { keys: string[]; label: string }[] {
  const enter =
    billOpen === "panel"
      ? "Open the focused row or result; a bill opens in the preview"
      : "Open the focused row or result; a bill opens as a full page";
  return SHORTCUTS.flatMap((s) => {
    if (s.keys[0] === "Enter") return [{ ...s, label: enter }];
    return inWorkspace && s.keys[0] === "K" ? [s, ...WORKSPACE_SHORTCUTS] : [s];
  });
}

/** The keys that act on a workspace table's focused row (K-920). */
export const WORKSPACE_SHORTCUTS: { keys: string[]; label: string }[] = [
  { keys: ["X"], label: "Select or clear the focused row, in a list's table" },
  { keys: ["P"], label: "Open the focused row's position menu, in a table you can edit" },
];

/** Every shortcut that works on every page, for the help dialog. */
export const SHORTCUTS: { keys: string[]; label: string }[] = [
  { keys: ["/"], label: "Search" },
  { keys: ["Cmd K"], label: "Search (Ctrl K on Windows and Linux)" },
  { keys: ["J"], label: "Next row in a list" },
  { keys: ["K"], label: "Previous row in a list" },
  { keys: ["Enter"], label: "Open the focused row or result" },
  { keys: ["Cmd Enter"], label: "Open the focused row's full page in a new tab (Ctrl Enter on Windows and Linux)" },
  { keys: ["G W"], label: "Go to the workspace" },
  { keys: ["G T"], label: "Go to Today, the workspace home" },
  { keys: ["G V"], label: "Go to recent floor votes" },
  { keys: ["G H"], label: "Go to the public home" },
  { keys: ["?"], label: "Show these shortcuts" },
  { keys: ["Esc"], label: "Close a menu or dialog" },
];
