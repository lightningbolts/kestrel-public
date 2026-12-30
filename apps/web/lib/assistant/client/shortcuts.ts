// Ask Kestrel's keyboard map (K-798). Pure, so every key and modifier combination is tested
// without a DOM; the drawer installs the one listener while it is mounted.
//
// Mod is Cmd on a Mac and Ctrl elsewhere. Typing keys are ignored inside an input, textarea, or
// contenteditable, except previous/next chat, which work from the composer too.

export type ShortcutAction = "toggle" | "new_chat" | "previous_chat" | "next_chat" | "help";

export type ShortcutInput = {
  key: string;
  metaKey?: boolean;
  ctrlKey?: boolean;
  altKey?: boolean;
  shiftKey?: boolean;
  /** The event's target is an input, a textarea, or a contenteditable. */
  typing?: boolean;
  /** Cmd is the modifier on a Mac; Ctrl everywhere else. */
  mac?: boolean;
};

/** True for an element that consumes ordinary typing. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!target || typeof target !== "object") return false;
  const element = target as { tagName?: string; isContentEditable?: boolean };
  return element.isContentEditable === true || element.tagName === "INPUT" || element.tagName === "TEXTAREA";
}

/** Cmd on a Mac, Ctrl everywhere else, from the browser's platform string. */
export function isMacPlatform(platform: string | undefined = typeof navigator === "undefined" ? "" : navigator.platform): boolean {
  return /mac|iphone|ipad|ipod/i.test(platform ?? "");
}

/** A Mod shortcut as the popover shows it: ⌘K / ⌘⇧O on a Mac, Ctrl+K / Ctrl+Shift+O elsewhere. */
export function modKey(key: string, shift: boolean, mac: boolean): string {
  if (mac) return `⌘${shift ? "⇧" : ""}${key}`;
  return `Ctrl+${shift ? "Shift+" : ""}${key}`;
}

/**
 * One keydown as one action, or null. A modifier set that does not match exactly is ignored; the
 * `?` key allows Shift, because most layouts type it with Shift.
 */
export function shortcutFor(input: ShortcutInput): ShortcutAction | null {
  const key = input.key;
  const mod = input.mac ? Boolean(input.metaKey) : Boolean(input.ctrlKey);
  const otherMod = input.mac ? Boolean(input.ctrlKey) : Boolean(input.metaKey);
  const typing = input.typing === true;

  if (mod && !otherMod && !input.altKey) {
    if (!input.shiftKey && key.toLowerCase() === "k") return typing ? null : "toggle";
    if (input.shiftKey && key.toLowerCase() === "o") return typing ? null : "new_chat";
    return null;
  }

  if (input.altKey && !mod && !otherMod && !input.shiftKey) {
    if (key === "ArrowUp") return "previous_chat";
    if (key === "ArrowDown") return "next_chat";
  }

  if (!typing && !mod && !otherMod && !input.altKey && key === "?") return "help";
  return null;
}

/** The chat before (-1) or after (1) the open one, without wrapping at either end. */
export function chatStep(ids: readonly string[], current: string | null, direction: -1 | 1): string | null {
  if (ids.length === 0) return null;
  const at = current ? ids.indexOf(current) : -1;
  if (at < 0) return direction > 0 ? (ids[0] ?? null) : (ids[ids.length - 1] ?? null);
  return ids[at + direction] ?? null;
}

/** What the drawer does with one keydown, and whether the browser's own action is cancelled. */
export type ShortcutCommand = {
  action: ShortcutAction;
  preventDefault: boolean;
  /** The chat Alt+ArrowUp/Down opens; null at either end, so nothing moves. */
  threadId?: string;
};

export type ShortcutState = {
  /** The event's target consumes typing. */
  typing: boolean;
  mac: boolean;
  /** The saved chats, in the sidebar's order. */
  threadIds: readonly string[];
  currentId: string | null;
};

/**
 * One keydown as one command. `toggle` is the header capsule's (it works before this chunk loads),
 * so the drawer sees it and does nothing. A chat step with no neighbour is null, exactly as if the
 * key were not a shortcut.
 */
export function handleShortcut(input: ShortcutInput, state: ShortcutState): ShortcutCommand | null {
  const action = shortcutFor({ ...input, typing: state.typing, mac: state.mac });
  if (!action) return null;
  if (action === "toggle") return { action, preventDefault: false };
  if (action === "help" || action === "new_chat") return { action, preventDefault: true };
  const threadId = chatStep(state.threadIds, state.currentId, action === "previous_chat" ? -1 : 1);
  if (!threadId) return null;
  return { action, preventDefault: true, threadId };
}

export type HelpFocus = "popover" | "trigger";

export type HelpDeps = {
  onClose: () => void;
  focus: (target: HelpFocus) => void;
};

/**
 * The shortcuts popover's open/close decisions: Esc and a click outside close it, a click inside or
 * on its button leaves it alone, and closing returns focus to the button. The DOM listeners and the
 * focus calls are injected; the component supplies the refs.
 */
export function createHelpController(deps: HelpDeps) {
  let open = false;

  function close(): void {
    if (!open) return;
    open = false;
    deps.onClose();
    deps.focus("trigger");
  }

  return {
    open(): void {
      open = true;
      deps.focus("popover");
    },
    close,
    /** Escape closes; every other key is left for the page. */
    key(key: string): void {
      if (key === "Escape") close();
    },
    /** A pointer inside the popover or its button keeps it open; anywhere else closes it. */
    pointer(inside: boolean): void {
      if (!inside) close();
    },
    get isOpen(): boolean {
      return open;
    },
  };
}
