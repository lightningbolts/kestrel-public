// K-798: the search row, pin toggle, and Undo toast use the site's existing tokens. The search
// state row and the toast slot reserve their height, so no chat row moves when either changes,
// and reduced motion stops the same motion the rest of the drawer stops.
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

function rule(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?:^|\\n)\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? "";
}

describe("the search row", () => {
  it("takes its height from the small control token", () => {
    const input = rule(".ask-chats-search input");
    expect(input).toMatch(/height:\s*var\(--control-h-sm\)/);
    expect(input).toMatch(/border:\s*1px solid var\(--line-strong\)/);
    expect(input).toMatch(/border-radius:\s*999px/);
    expect(input).toMatch(/color:\s*var\(--ink\)/);
    expect(input).toMatch(/font:[^;]*var\(--text-small\)[^;]*var\(--sans\)/);
  });

  it("reserves one line for Searching, No chats match, and the short-query note", () => {
    expect(rule(".ask-chats-search-state")).toMatch(/min-height:\s*calc\(var\(--text-small\)\s*\*\s*1\.5\)/);
    expect(rule(".ask-chat-search-note")).toMatch(/text-overflow:\s*ellipsis/);
    expect(rule(".ask-chat-search-line")).toMatch(/display:\s*flex/);
    expect(rule(".ask-chat-snippet")).toMatch(/text-overflow:\s*ellipsis/);
    expect(rule(".ask-chat-snippet")).toMatch(/font-size:\s*var\(--text-small\)/);
  });
});

describe("the pin and the undo toast", () => {
  it("shows a filled navy pin on an existing color token", () => {
    expect(rule('.ask-chat-pin[aria-checked="true"]')).toMatch(/color:\s*var\(--navy\)/);
    expect(rule(".ask-chat-pin")).toMatch(/color:\s*var\(--muted\)/);
    // The pin is a small link button; it invents no height of its own.
    expect(rule(".ask-chat-pin")).not.toMatch(/(^|[;\s])height\s*:/);
  });

  it("reserves the toast's row at the small control height", () => {
    expect(rule(".ask-chats-toast")).toMatch(/min-height:\s*var\(--control-h-sm\)/);
    expect(rule(".ask-chat-toast-line")).toMatch(/font-size:\s*var\(--text-small\)/);
  });

  it("keeps a fixed-width pin slot at the start of every title line", () => {
    const slot = rule(".ask-chat-pin-slot");
    expect(slot).toMatch(/display:\s*inline-flex/);
    expect(slot).toMatch(/flex:\s*none/);
    expect(slot).toMatch(/width:\s*12px/);
    expect(slot).toMatch(/height:\s*12px/);
    expect(slot).toMatch(/color:\s*var\(--muted\)/);
    expect(rule(".ask-chat-title-line")).toMatch(/display:\s*flex/);
    expect(rule(".ask-chat-pin-mark")).toMatch(/display:\s*block/);
  });
});

describe("no new sizes or colors", () => {
  it("uses type tokens, not pixel font sizes, in every new rule", () => {
    for (const selector of [
      ".ask-chats-search input",
      ".ask-chat-search-note",
      ".ask-chat-snippet",
      ".ask-chat-pin",
      ".ask-chat-toast-line",
    ]) {
      expect(rule(selector), selector).not.toMatch(/font-size:\s*[\d.]+px/);
    }
  });

  it("draws new colors from site variables", () => {
    for (const selector of [
      ".ask-chats-search input",
      ".ask-chat-snippet",
      ".ask-chat-pin",
      ".ask-chat-pin-slot",
      ".ask-chat-toast-line",
    ]) {
      const body = rule(selector);
      expect(body, selector).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(/i);
    }
  });
});

describe("reduced motion", () => {
  it("stops the new search and toast transitions and the result row animation", () => {
    const reduced =
      [...css.matchAll(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/g)]
        .map((match) => match[1] ?? "")
        .find((block) => block.includes(".ask-chats-toast")) ?? "";
    for (const selector of [".ask-chats-search input", ".ask-chats-toast", ".ask-chat-toast-line", ".ask-chat-result"]) {
      expect(reduced, selector).toContain(selector);
    }
    expect(reduced).toContain("transition: none");
    expect(reduced).toContain("animation: none");
  });
});
