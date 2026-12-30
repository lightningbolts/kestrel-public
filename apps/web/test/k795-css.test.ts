// K-795: the Ask Kestrel dialog grows from the Ask button's corner. The desktop dialog is fixed
// under the button, scaled and faded in and out, and the phone keeps its full-height sheet. Only
// transform and opacity animate; reduced motion stops every new animation and transition.
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const APP = join(WEB, "app");
const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

function rule(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?:^|\\n)\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? "";
}

function keyframes(name: string): string {
  return new RegExp(`@keyframes\\s+${name}\\s*\\{([\\s\\S]*?)\\n\\}`).exec(css)?.[1] ?? "";
}

function phoneBlock(): string {
  return /@media \(max-width: 767px\) \{([\s\S]*?)\n\}/.exec(css)?.[1] ?? "";
}

describe("the desktop dialog", () => {
  it("is fixed under the Ask button, sized from the anchor properties", () => {
    const drawer = rule(".ask-drawer");
    expect(drawer).toMatch(/position:\s*fixed/);
    expect(drawer).toMatch(/top:\s*min\(var\(--ask-anchor-top/);
    expect(drawer).toMatch(/right:\s*min\(var\(--ask-anchor-right/);
    expect(drawer).toMatch(/width:\s*min\(960px/);
    expect(drawer).toMatch(/height:\s*min\(720px/);
    expect(drawer).toMatch(/border:\s*1px solid var\(--line\)/);
    expect(drawer).toMatch(/border-radius:\s*14px/);
    expect(drawer).toMatch(/box-shadow:\s*var\(--shadow-dialog\)/);
    expect(drawer).toMatch(/transform-origin:\s*top right/);
  });

  it("grows from the button's corner and shrinks back into it", () => {
    expect(keyframes("ask-drawer-in")).toMatch(/opacity:\s*0/);
    expect(keyframes("ask-drawer-in")).toMatch(/transform:\s*scale\(0\.92\)/);
    expect(keyframes("ask-drawer-out")).toMatch(/opacity:\s*0/);
    expect(keyframes("ask-drawer-out")).toMatch(/transform:\s*scale\(0\.92\)/);
    expect(css).toContain("animation: ask-drawer-in 260ms var(--ease)");
    expect(css).toContain("animation: ask-drawer-out 260ms var(--ease) forwards");
  });

  it("keeps a lighter scrim on the existing token", () => {
    expect(rule(".ask-drawer::backdrop")).toMatch(/background:\s*var\(--scrim\)/);
  });
});

describe("the phone sheet", () => {
  it("stays a full-height sheet at 767 px and below", () => {
    const phone = phoneBlock();
    expect(phone).toMatch(/\.ask-drawer\s*\{[^}]*inset:\s*0;/);
    expect(phone).toMatch(/\.ask-drawer\s*\{[^}]*height:\s*100dvh;/);
    expect(phone).toMatch(/\.ask-drawer\s*\{[^}]*max-height:\s*100dvh;/);
    expect(phone).toContain("animation-name: ask-sheet-in");
    expect(phone).toContain("animation-name: ask-sheet-out");
  });

  it("lays the sidebar over the conversation", () => {
    const phone = phoneBlock();
    expect(phone).toContain(".ask-side-scrim");
    expect(phone).toMatch(/\.ask-side\s*\{[^}]*position:\s*absolute/);
    expect(phone).toMatch(/\.ask-dialog\[data-side="open"\] \.ask-side/);
  });
});

describe("the two-column frame", () => {
  it("uses a fixed 260 px sidebar and switches the column only when closed", () => {
    expect(rule(".ask-dialog")).toMatch(/grid-template-columns:\s*260px minmax\(0, 1fr\)/);
    expect(rule('.ask-dialog[data-side="closed"]')).toMatch(/grid-template-columns:\s*0 minmax\(0, 1fr\)/);
    expect(rule(".ask-side")).toMatch(/border-right:\s*1px solid var\(--line\)/);
  });

  it("animates only transform and opacity of the sidebar", () => {
    for (const name of ["ask-side-in", "ask-side-out"]) {
      const body = keyframes(name);
      expect(body, name).not.toBe("");
      for (const property of [...body.matchAll(/([a-z-]+)\s*:/g)].map((match) => match[1])) {
        expect(["transform", "opacity"], `${name}: ${property}`).toContain(property);
      }
    }
  });
});

describe("no old extents animate", () => {
  it("moves only transform and opacity in every ask keyframe", () => {
    for (const name of ["ask-drawer-in", "ask-drawer-out", "ask-sheet-in", "ask-sheet-out", "ask-scrim-in", "ask-scrim-out", "ask-rise", "ask-side-in", "ask-side-out", "ask-spin", "ask-swap-in"]) {
      const body = keyframes(name);
      if (!body) continue;
      expect(body, name).not.toMatch(/\b(width|height|top|left|right|bottom)\s*:/);
    }
  });
});

describe("the growing composer", () => {
  it("takes the input, picker, suggestion, and button from --control-h", () => {
    expect(rule(".ask-composer textarea")).toMatch(/min-height:\s*var\(--control-h\)/);
    expect(rule(".ask-model-select")).toMatch(/height:\s*var\(--ask-ctl, var\(--control-h\)\)/);
    expect(rule(".ask-suggestion")).toMatch(/height:\s*var\(--control-h\)/);
    // Send takes the base .btn height (--control-h); k452 forbids a one-off button height.
    expect(rule(".ask-composer .btn")).not.toMatch(/(^|[;\s])height\s*:/);
  });

  it("never lets the input fall under 60 percent of the row", () => {
    expect(rule(".ask-composer textarea")).toMatch(/min-width:\s*60%/);
  });

  it("reserves one line for the answer and the status slot", () => {
    expect(rule(".ask-answer")).toMatch(/min-height:/);
    expect(rule(".ask-status")).toMatch(/min-height:/);
    expect(rule(".ask-status > *")).toMatch(/transition:\s*opacity 160ms var\(--ease\)/);
  });
});

describe("the site-wide checks", () => {
  // The one file added since: themed.css, which the owner asked for by name (K-964, decision 0863).
  it("keeps every new file out of app/styles", () => {
    const files = readdirSync(join(APP, "styles")).filter((file) => file.endsWith(".css")).sort();
    expect(files).toEqual(
      ["people", "votes", "bills", "bill-page", "workspace", "workspace-pages", "controls", "home", "dashboards", "reveal", "themed", "utilities"]
        .map((area) => `${area}.css`)
        .sort(),
    );
  });

  it("uses a type token for every new font size", () => {
    for (const selector of [".ask-worked", ".ask-status", ".ask-side", ".ask-composer textarea", ".ask-model-select"]) {
      expect(rule(selector), selector).not.toMatch(/font-size:\s*[\d.]+px/);
    }
  });

  it("puts the sidebar and dialog hover shades on a shade with --ease", () => {
    expect(css).toMatch(/\.ask-side-toggle:hover,\s*\n\.ask-close:hover \{\s*background: var\(--sunk\);/);
    expect(rule('.ask-chat-open[aria-current="true"]')).toMatch(/background:\s*var\(--track\)/);
    expect(css).toMatch(/\.btn[^{]*\{[^}]*transition:[^;]*var\(--ease\)/);
  });
});

describe("reduced motion", () => {
  it("stops the drawer, sidebar, cross-fade, spinner, and answer", () => {
    const blocks = [...css.matchAll(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/g)].map((match) => match[1] ?? "");
    const reduced = blocks.find((block) => block.includes(".ask-drawer")) ?? "";
    for (const selector of [".ask-drawer", ".ask-side", ".ask-status > *", ".ask-spinner", ".ask-answer"]) {
      expect(reduced, selector).toContain(selector);
    }
    expect(reduced).toContain("animation: none");
    expect(reduced).toContain("transition: none");
  });
});

describe("the stylesheet source", () => {
  it("keeps the dialog's rules in controls.css", () => {
    const controls = readFileSync(join(APP, "styles/controls.css"), "utf8");
    expect(controls).toContain(".ask-drawer {");
    expect(controls).toContain("@keyframes ask-side-in");
  });
});

describe("the dialog fits the viewport (K-795 review)", () => {
  it("sizes its width from the anchored right edge so it never runs past the left edge", () => {
    expect(rule(".ask-drawer")).toMatch(/right:\s*min\(var\(--ask-anchor-right, 16px\), calc\(100vw - min\(960px, 94vw\) - 16px\)\)/);
  });

  it("gives the model picker its own row on a phone", () => {
    const phone = /@media \(max-width: 767px\) \{([\s\S]*?)\n\}/.exec(css)?.[1] ?? "";
    expect(phone).toMatch(/\.ask-composer\s*\{[^}]*flex-wrap:\s*wrap/);
    expect(phone).toMatch(/\.ask-model\s*\{[^}]*flex:\s*1 0 100%/);
  });
});

describe("the sidebar's compact chat rows (K-795 review)", () => {
  it("shows Rename and Delete only on hover or focus, and always on touch screens", () => {
    expect(rule(".ask-side .ask-chat-row-actions")).toMatch(/opacity:\s*0/);
    expect(css).toMatch(/\.ask-side \.ask-chat-row:focus-within \.ask-chat-row-actions\s*\{[^}]*opacity:\s*1/);
    expect(css).toMatch(/@media \(hover: none\)\s*\{\s*\.ask-side \.ask-chat-row-actions\s*\{\s*opacity:\s*1;/);
  });
});

describe("the sidebar keeps New chat on top without a sticky block (k408)", () => {
  it("scrolls only the chat list", () => {
    expect(rule(".ask-side .ask-chats-actions")).not.toMatch(/position:\s*sticky/);
    expect(rule(".ask-side .ask-chats-list")).toMatch(/overflow-y:\s*auto/);
    expect(rule(".ask-side .ask-chats-list")).toMatch(/align-content:\s*start/);
  });
});
