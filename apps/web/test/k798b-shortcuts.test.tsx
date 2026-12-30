// K-798: the shortcut map, the draft store, and the shortcuts popover. Mod maps from Cmd on a Mac
// to Ctrl elsewhere; typing keys stay out of inputs except the chat steps; drafts survive a round
// trip and a storage that throws; the popover opens, closes on Esc or an outside click, and gives
// focus back to its button. Every decision is a plain module and the popover is markup.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { ShortcutsHelp } from "@/components/assistant/ShortcutsHelp";
import { createDraftStore, draftKey, readDraft, type DraftStore } from "@/lib/assistant/client/draft";
import {
  chatStep,
  createHelpController,
  handleShortcut,
  isTypingTarget,
  modKey,
  shortcutFor,
} from "@/lib/assistant/client/shortcuts";

describe("the shortcut map", () => {
  it("toggles on Mod+K, Cmd on a Mac and Ctrl elsewhere", () => {
    expect(shortcutFor({ key: "k", metaKey: true, mac: true })).toBe("toggle");
    expect(shortcutFor({ key: "K", ctrlKey: true, mac: false })).toBe("toggle");
    expect(shortcutFor({ key: "k", ctrlKey: true, mac: true })).toBeNull();
    expect(shortcutFor({ key: "k", metaKey: true, mac: false })).toBeNull();
  });

  it("ignores a modifier set that does not match exactly", () => {
    expect(shortcutFor({ key: "k", ctrlKey: true, shiftKey: true, mac: false })).toBeNull();
    expect(shortcutFor({ key: "k", ctrlKey: true, altKey: true, mac: false })).toBeNull();
    expect(shortcutFor({ key: "k", mac: false })).toBeNull();
    expect(shortcutFor({ key: "k", metaKey: true, ctrlKey: true, mac: false })).toBeNull();
  });

  it("starts a new chat on Mod+Shift+O", () => {
    expect(shortcutFor({ key: "o", ctrlKey: true, shiftKey: true, mac: false })).toBe("new_chat");
    expect(shortcutFor({ key: "O", metaKey: true, shiftKey: true, mac: true })).toBe("new_chat");
    expect(shortcutFor({ key: "o", ctrlKey: true, mac: false })).toBeNull();
    expect(shortcutFor({ key: "o", shiftKey: true, mac: false })).toBeNull();
  });

  it("steps chats on Alt+ArrowUp and Alt+ArrowDown, even from the composer", () => {
    expect(shortcutFor({ key: "ArrowUp", altKey: true, typing: true })).toBe("previous_chat");
    expect(shortcutFor({ key: "ArrowDown", altKey: true, typing: true })).toBe("next_chat");
    expect(shortcutFor({ key: "ArrowUp" })).toBeNull();
    expect(shortcutFor({ key: "ArrowDown", altKey: true, ctrlKey: true, mac: false })).toBeNull();
  });

  it("opens help on ? outside an input, and nowhere else", () => {
    expect(shortcutFor({ key: "?", shiftKey: true })).toBe("help");
    expect(shortcutFor({ key: "?", shiftKey: true, typing: true })).toBeNull();
    expect(shortcutFor({ key: "?", shiftKey: true, ctrlKey: true, mac: false })).toBeNull();
    expect(shortcutFor({ key: "/" })).toBeNull();
  });

  it("keeps Mod+K, Mod+Shift+O, and ? out of inputs, textareas, and contenteditable", () => {
    expect(shortcutFor({ key: "k", ctrlKey: true, mac: false, typing: true })).toBeNull();
    expect(shortcutFor({ key: "o", ctrlKey: true, shiftKey: true, mac: false, typing: true })).toBeNull();
    expect(shortcutFor({ key: "?", shiftKey: true, typing: true })).toBeNull();
  });

  it("recognises the elements that consume typing", () => {
    expect(isTypingTarget({ tagName: "INPUT" } as unknown as EventTarget)).toBe(true);
    expect(isTypingTarget({ tagName: "TEXTAREA" } as unknown as EventTarget)).toBe(true);
    expect(isTypingTarget({ tagName: "DIV", isContentEditable: true } as unknown as EventTarget)).toBe(true);
    expect(isTypingTarget({ tagName: "BUTTON" } as unknown as EventTarget)).toBe(false);
    expect(isTypingTarget(null)).toBe(false);
  });
});

describe("stepping through the chats", () => {
  const ids = ["a", "b", "c"];
  const state = { typing: false, mac: false, threadIds: ids, currentId: "b" };

  it("goes to the neighbouring chat and stops at either end", () => {
    expect(chatStep(ids, "b", -1)).toBe("a");
    expect(chatStep(ids, "b", 1)).toBe("c");
    expect(chatStep(ids, "a", -1)).toBeNull();
    expect(chatStep(ids, "c", 1)).toBeNull();
  });

  it("starts at the first chat for Next and the last for Previous", () => {
    expect(chatStep(ids, null, 1)).toBe("a");
    expect(chatStep(ids, null, -1)).toBe("c");
    expect(chatStep([], null, 1)).toBeNull();
  });

  it("turns one keydown into the command the drawer runs", () => {
    expect(handleShortcut({ key: "k", ctrlKey: true }, state)).toEqual({ action: "toggle", preventDefault: false });
    expect(handleShortcut({ key: "?", shiftKey: true }, state)).toEqual({ action: "help", preventDefault: true });
    expect(handleShortcut({ key: "o", ctrlKey: true, shiftKey: true }, state)).toEqual({
      action: "new_chat",
      preventDefault: true,
    });
    expect(handleShortcut({ key: "ArrowUp", altKey: true }, { ...state, typing: true })).toEqual({
      action: "previous_chat",
      preventDefault: true,
      threadId: "a",
    });
    expect(handleShortcut({ key: "ArrowDown", altKey: true }, state)).toEqual({
      action: "next_chat",
      preventDefault: true,
      threadId: "c",
    });
    expect(handleShortcut({ key: "ArrowDown", altKey: true }, { ...state, currentId: "c" })).toBeNull();
    expect(handleShortcut({ key: "k", ctrlKey: true }, { ...state, typing: true })).toBeNull();
  });
});

function mapStore(): { store: DraftStore; map: Map<string, string> } {
  const map = new Map<string, string>();
  return {
    map,
    store: {
      getItem: (key) => map.get(key) ?? null,
      setItem: (key, value) => void map.set(key, value),
      removeItem: (key) => void map.delete(key),
    },
  };
}

describe("the draft store", () => {
  it("round-trips one chat's typed text under its own key", () => {
    const { store, map } = mapStore();
    const drafts = createDraftStore(store);
    expect(draftKey(null)).toBe("kestrel.ask.draft.new");
    expect(drafts.key("thread-1")).toBe("kestrel.ask.draft.thread-1");
    expect(drafts.read("thread-1")).toBe("");
    drafts.write("thread-1", "typed words");
    expect(drafts.read("thread-1")).toBe("typed words");
    expect(drafts.read("thread-2")).toBe("");
    expect(map.size).toBe(1);
    drafts.clear("thread-1");
    expect(drafts.read("thread-1")).toBe("");
    expect(map.size).toBe(0);
    expect(readDraft("thread-1", store)).toBe("");
  });

  it("works without storage, and when storage throws on every call", () => {
    const none = createDraftStore(null);
    expect(none.read("x")).toBe("");
    expect(() => none.write("x", "text")).not.toThrow();
    expect(() => none.clear("x")).not.toThrow();

    const throwing: DraftStore = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("denied");
      },
      removeItem: () => {
        throw new Error("denied");
      },
    };
    const drafts = createDraftStore(throwing);
    expect(drafts.read("x")).toBe("");
    expect(() => drafts.write("x", "text")).not.toThrow();
    expect(() => drafts.clear("x")).not.toThrow();
  });
});

describe("the shortcuts popover", () => {
  const close = () => undefined;

  it("is a haspopup dialog button with its expanded state, and lists four keys", () => {
    const closed = renderToStaticMarkup(<ShortcutsHelp open={false} onToggle={close} onClose={close} />);
    expect(closed).toContain('aria-haspopup="dialog"');
    expect(closed).toContain('aria-expanded="false"');
    expect(closed).toMatch(/class="ask-help-pop"[^>]*hidden/);
    expect(closed).toMatch(/class="ask-help-pop"[^>]*aria-hidden="true"/);
    expect(closed).toContain('role="dialog"');
    expect(closed.match(/<dt>/g)).toHaveLength(4);
    expect(closed.match(/<dd>/g)).toHaveLength(4);
    // The server render has no navigator, so it names the non-Mac modifier; a Mac swaps in ⌘ and ⇧.
    for (const key of ["Ctrl+K", "Ctrl+Shift+O", "Alt+↑", "Alt+↓"]) expect(closed).toContain(key);
    expect(modKey("K", false, true)).toBe("⌘K");
    expect(modKey("O", true, true)).toBe("⌘⇧O");

    const open = renderToStaticMarkup(<ShortcutsHelp open onToggle={close} onClose={close} />);
    expect(open).toContain('aria-expanded="true"');
    expect(open).not.toMatch(/class="ask-help-pop"[^>]*hidden/);
    expect(open).not.toMatch(/class="ask-help-pop"[^>]*aria-hidden/);
  });

  it("closes on Esc and gives focus back to its button", () => {
    const onClose = vi.fn();
    const focus = vi.fn();
    const control = createHelpController({ onClose, focus });
    control.open();
    expect(control.isOpen).toBe(true);
    expect(focus).toHaveBeenLastCalledWith("popover");

    control.key("Enter");
    expect(onClose).not.toHaveBeenCalled();
    control.key("Escape");
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(focus).toHaveBeenLastCalledWith("trigger");
    expect(control.isOpen).toBe(false);
  });

  it("closes on a click outside and leaves a click inside alone", () => {
    const onClose = vi.fn();
    const focus = vi.fn();
    const control = createHelpController({ onClose, focus });
    control.open();

    control.pointer(true);
    expect(onClose).not.toHaveBeenCalled();
    control.pointer(false);
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(focus).toHaveBeenLastCalledWith("trigger");
  });
});
