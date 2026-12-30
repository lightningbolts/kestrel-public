// K-34 keyboard shortcuts (design spec section 10): the key handler ignores typing, follows the
// G sequences, and moves through rows.
import { describe, expect, it } from "vitest";
import { SHORTCUTS, interpretKey, isTypingTarget, nextRow, workspaceBase, type KeyInput } from "@/lib/keys";

type FakeTarget = { tagName: string; isContentEditable?: boolean; type?: string; getAttribute?: (n: string) => string | null };

function el(tagName: string, extra: Partial<FakeTarget> = {}): FakeTarget {
  return { tagName, isContentEditable: false, getAttribute: () => null, ...extra };
}

function key(k: string, extra: Partial<KeyInput> = {}): KeyInput {
  return { key: k, metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, target: el("BODY"), ...extra };
}

describe("isTypingTarget", () => {
  it("counts text fields, text areas, selects, and editable regions", () => {
    expect(isTypingTarget(el("INPUT", { type: "text" }))).toBe(true);
    expect(isTypingTarget(el("INPUT", { type: "search" }))).toBe(true);
    expect(isTypingTarget(el("TEXTAREA"))).toBe(true);
    expect(isTypingTarget(el("SELECT"))).toBe(true);
    expect(isTypingTarget(el("DIV", { isContentEditable: true }))).toBe(true);
    expect(isTypingTarget(el("DIV", { getAttribute: (n) => (n === "role" ? "textbox" : null) }))).toBe(true);
  });

  it("does not count buttons, links, checkboxes, or the page", () => {
    expect(isTypingTarget(el("BUTTON"))).toBe(false);
    expect(isTypingTarget(el("A"))).toBe(false);
    expect(isTypingTarget(el("INPUT", { type: "checkbox" }))).toBe(false);
    expect(isTypingTarget(el("BODY"))).toBe(false);
    expect(isTypingTarget(null)).toBe(false);
  });
});

describe("interpretKey", () => {
  const ctx = { pathname: "/bills" };

  it("opens search on / and on Cmd-K or Ctrl-K", () => {
    expect(interpretKey(key("/"), null, ctx).action).toEqual({ type: "search" });
    expect(interpretKey(key("k", { metaKey: true }), null, ctx).action).toEqual({ type: "search" });
    expect(interpretKey(key("K", { ctrlKey: true }), null, ctx).action).toEqual({ type: "search" });
  });

  it("ignores every shortcut while typing in an input", () => {
    const target = el("INPUT", { type: "text" });
    for (const k of ["/", "j", "k", "g", "?", "w", "Enter"]) {
      expect(interpretKey(key(k, { target }), null, ctx).action, k).toBeNull();
    }
    // A pending G does not carry into a field either.
    expect(interpretKey(key("w", { target }), "g", ctx)).toEqual({ action: null, pending: null });
    expect(interpretKey(key("j", { target: el("TEXTAREA") }), null, ctx).action).toBeNull();
    expect(interpretKey(key("/", { target: el("DIV", { isContentEditable: true }) }), null, ctx).action).toBeNull();
  });

  it("still opens search with Cmd-K from inside a field", () => {
    expect(interpretKey(key("k", { metaKey: true, target: el("INPUT", { type: "text" }) }), null, ctx).action).toEqual({
      type: "search",
    });
  });

  it("leaves other modified keys to the browser", () => {
    expect(interpretKey(key("j", { metaKey: true }), null, ctx).action).toBeNull();
    expect(interpretKey(key("g", { ctrlKey: true }), null, ctx).action).toBeNull();
    expect(interpretKey(key("k", { altKey: true }), null, ctx).action).toBeNull();
  });

  it("moves through rows with J and K", () => {
    expect(interpretKey(key("j"), null, ctx).action).toEqual({ type: "row", delta: 1 });
    expect(interpretKey(key("k"), null, ctx).action).toEqual({ type: "row", delta: -1 });
  });

  it("shows the help with ?", () => {
    expect(interpretKey(key("?", { shiftKey: true }), null, ctx).action).toEqual({ type: "help" });
    expect(interpretKey(key("/", { shiftKey: true }), null, ctx).action).toEqual({ type: "help" });
  });

  it("follows G then a letter", () => {
    const first = interpretKey(key("g"), null, ctx);
    expect(first).toEqual({ action: null, pending: "g" });
    expect(interpretKey(key("h"), "g", ctx).action).toEqual({ type: "go", href: "/" });
    expect(interpretKey(key("w"), "g", ctx).action).toEqual({ type: "go", href: "/w" });
    expect(interpretKey(key("t"), "g", ctx).action).toEqual({ type: "go", href: "/w" });
    expect(interpretKey(key("v"), "g", ctx).action).toEqual({ type: "go", href: "/votes" });
    // Any other key ends the sequence without acting, and is not read as its own shortcut.
    expect(interpretKey(key("j"), "g", ctx)).toEqual({ action: null, pending: null });
  });

  it("goes to the current workspace from inside one", () => {
    const ws = { pathname: "/w/acme-firm/lists/123" };
    expect(interpretKey(key("w"), "g", ws).action).toEqual({ type: "go", href: "/w/acme-firm" });
    expect(interpretKey(key("t"), "g", ws).action).toEqual({ type: "go", href: "/w/acme-firm" });
    expect(interpretKey(key("h"), "g", ws).action).toEqual({ type: "go", href: "/" });
  });

  it("lists every shortcut it handles in the help", () => {
    const keys = SHORTCUTS.flatMap((s) => s.keys.join(" "));
    for (const k of ["/", "Cmd K", "J", "K", "Enter", "G W", "G T", "G V", "G H", "?", "Esc"]) {
      expect(keys.join("|"), k).toContain(k);
    }
  });
});

describe("workspaceBase", () => {
  it("reads the workspace from the path", () => {
    expect(workspaceBase("/w/acme")).toBe("/w/acme");
    expect(workspaceBase("/w/acme/bills/1")).toBe("/w/acme");
    expect(workspaceBase("/w")).toBeNull();
    expect(workspaceBase("/bills")).toBeNull();
  });
});

describe("nextRow", () => {
  it("starts at the first row for J and the last for K", () => {
    expect(nextRow(5, -1, 1)).toBe(0);
    expect(nextRow(5, -1, -1)).toBe(4);
  });

  it("moves one row and stops at the ends", () => {
    expect(nextRow(5, 2, 1)).toBe(3);
    expect(nextRow(5, 4, 1)).toBe(4);
    expect(nextRow(5, 0, -1)).toBe(0);
  });

  it("has nowhere to go with no rows", () => {
    expect(nextRow(0, -1, 1)).toBeNull();
  });
});
