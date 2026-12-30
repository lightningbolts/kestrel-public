// K-798: the new answer actions, copy slots, code button, composer note, and shortcuts popover
// use the site's existing controls and type tokens. Every new control has a reserved row or an
// absolutely positioned overlay, and reduced motion turns the popover's animation off.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

function ruleIn(source: string, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?:^|\\n)\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(source)?.[1] ?? "";
}

function rule(selector: string): string {
  return ruleIn(css, selector);
}

/** The rules under the one phone breakpoint, where the header's icon buttons appear. */
function phone(): string {
  return /@media \(max-width: 767px\) \{([\s\S]*?)\n\}/.exec(css)?.[1] ?? "";
}

function reduced(): string {
  const blocks = [...css.matchAll(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/g)].map((match) => match[1] ?? "");
  return blocks.find((block) => block.includes(".ask-drawer")) ?? "";
}

describe("the reserved slots", () => {
  it("keeps one action row under every answer at the small control height", () => {
    expect(rule(".ask-turn-actions")).toMatch(/min-height:\s*var\(--control-h-sm\)/);
    expect(rule(".ask-turn-actions")).toMatch(/display:\s*flex/);
  });

  it("keeps one note line above the composer, empty or not", () => {
    expect(rule(".ask-composer-note")).toMatch(/min-height:\s*calc\(var\(--text-small\) \* 1\.4\)/);
    expect(rule(".ask-composer-note")).toMatch(/font-size:\s*var\(--text-small\)/);
  });

  it("reserves the copy label's width so Copy, Copied, and Copy failed swap in place", () => {
    expect(rule(".ask-copy-label")).toMatch(/min-width:\s*11ch/);
    expect(rule(".ask-code-copy-label")).toMatch(/min-width:\s*11ch/);
  });

  it("keeps the header's help and Close in one non-growing row", () => {
    expect(rule(".ask-drawer-actions")).toMatch(/display:\s*flex/);
    expect(rule(".ask-drawer-actions")).toMatch(/flex:\s*none/);
  });

  it("keeps the full title on one line at 320 and 375 px", () => {
    const title = rule(".ask-drawer-head h2");
    expect(title).toMatch(/white-space:\s*nowrap/);
    expect(title).toMatch(/flex:\s*none/);
    expect(title).not.toContain("ellipsis");
    expect(ruleIn(phone(), ".ask-drawer-head h2")).toContain("var(--text-lede)");
    expect(ruleIn(phone(), ".ask-drawer-actions")).toContain("gap: 0");
  });

  it("sizes the download like other items in the title menu", () => {
    const item = rule('.ask-chat-menu [role^="menuitem"]');
    expect(item).toContain("width: 100%");
    expect(item).toContain("height: 36px");
    expect(item).toContain("padding: 0 10px");
    expect(item).toContain("white-space: nowrap");
    expect(rule(".ask-title-menu .ask-chat-menu")).toContain("width: min(248px, 100vw - 16px)");
    expect(rule(".ask-export-icon")).toMatch(/display:\s*block/);
  });
});

describe("the code block's copy control", () => {
  it("is absolutely placed in the wrapper's top-right corner, not the scrolled pre", () => {
    const wrap = rule(".ask-answer-md .ask-code-wrap");
    expect(wrap).toMatch(/position:\s*relative/);
    expect(wrap).toMatch(/display:\s*block/);
    expect(rule(".ask-answer-md .ask-code-wrap .ask-code")).toMatch(
      /padding-right:\s*calc\(var\(--control-h-sm\) \+ 84px\)/,
    );
    expect(rule(".ask-answer-md .ask-code-wrap .ask-code")).toMatch(/overflow-x:\s*auto/);
    expect(rule(".ask-code-copy")).toMatch(/position:\s*absolute/);
    expect(rule(".ask-code-copy")).toMatch(/top:\s*6px/);
    expect(rule(".ask-code-copy")).toMatch(/right:\s*6px/);
    expect(rule(".ask-code-copy")).toMatch(/height:\s*var\(--control-h-sm\)/);
  });

  it("moves the block's margin to the wrapper so its height does not change", () => {
    expect(rule(".ask-answer-md .ask-code-wrap")).toMatch(/margin:\s*0 0 8px/);
    expect(rule(".ask-answer-md .ask-code-wrap .ask-code")).toMatch(/margin:\s*0/);
  });
});

describe("the shortcuts popover", () => {
  it("is absolute, two columns, and fits a 320 px phone", () => {
    expect(rule(".ask-help-pop")).toMatch(/position:\s*absolute/);
    expect(rule(".ask-help-pop")).toMatch(/width:\s*min\(280px, calc\(100vw - 32px\)\)/);
    expect(rule(".ask-help-list")).toMatch(/grid-template-columns:\s*auto minmax\(0, 1fr\)/);
  });

  it("uses the small icon-button token beside Close", () => {
    expect(rule(".ask-help-button")).toMatch(/width:\s*var\(--control-h-sm\)/);
    expect(rule(".ask-help-button")).toMatch(/height:\s*var\(--control-h-sm\)/);
  });
});

describe("tokens and motion", () => {
  it("uses a type token for every new text rule", () => {
    for (const selector of [".ask-composer-note", ".ask-help-pop", ".ask-help-list dt", ".ask-code-copy-label"]) {
      expect(rule(selector), selector).not.toMatch(/font-size:\s*[\d.]+px/);
    }
  });

  it("stops the popover's rise and the copy button's transition under reduced motion", () => {
    expect(reduced()).toContain(".ask-help-pop");
    expect(reduced()).toContain(".ask-code-copy");
    expect(reduced()).toContain("animation: none");
    expect(reduced()).toContain("transition: none");
  });

  it("uses the compact icon buttons for the new actions", () => {
    const view = readFileSync(join(WEB, "components/assistant/DrawerView.tsx"), "utf8");
    for (const word of ["Regenerate", "Edit"]) {
      expect(view).toContain(`title={DIALOG_COPY.${word.toLowerCase()}}`);
      expect(view).toContain(`{DIALOG_COPY.${word.toLowerCase()}}`);
    }
    expect(view).toContain('role="menuitem" className="ask-chat-menu-item ask-export"');
    expect(readFileSync(join(WEB, "components/assistant/CopyButton.tsx"), "utf8")).toContain(
      'className="btn link small ask-copy ask-icon-button"',
    );
  });
});
