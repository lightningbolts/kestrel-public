// K-737 motion: the drawer and sheet reuse --ease and move only transform/opacity, closing stays
// mounted until `animationend` (with the 400 ms fallback), reduced motion stops every new animation,
// the first-open shell covers the lazy chunk, and a streaming answer follows the reader only while
// they are at the bottom.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DrawerShell } from "@/components/assistant/DrawerShell";
import { ASK_COPY } from "@/lib/assistant/client/copy";
import { atBottom } from "@/lib/assistant/client/scroll";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

function keyframes(name: string): string {
  return new RegExp(`@keyframes\\s+${name}\\s*\\{([\\s\\S]*?)\\n\\}`).exec(css)?.[1] ?? "";
}

describe("the site's own motion", () => {
  it("uses --ease for the drawer, sheet, scrim, step, and answer", () => {
    for (const needle of [
      "animation: ask-drawer-in 260ms var(--ease)",
      "animation: ask-drawer-out 260ms var(--ease) forwards",
      "animation: ask-scrim-in 260ms var(--ease)",
      "animation: ask-scrim-out 260ms var(--ease) forwards",
      "animation: ask-rise 160ms var(--ease)",
      "transition: transform 220ms var(--ease)",
    ]) {
      expect(css).toContain(needle);
    }
    expect(css).toContain("animation-name: ask-sheet-in");
    expect(css).toContain("animation-name: ask-sheet-out");
  });

  it("moves only transform and opacity in every new keyframe", () => {
    for (const name of ["ask-drawer-in", "ask-drawer-out", "ask-sheet-in", "ask-sheet-out", "ask-scrim-in", "ask-scrim-out", "ask-rise"]) {
      const body = keyframes(name);
      expect(body, name).not.toBe("");
      const properties = [...body.matchAll(/([a-z-]+)\s*:/g)].map((match) => match[1]);
      expect(properties.length, name).toBeGreaterThan(0);
      for (const property of properties) expect(["transform", "opacity"], `${name}: ${property}`).toContain(property);
    }
  });

  it("never animates width, height, top, or left", () => {
    for (const name of ["ask-drawer-in", "ask-drawer-out", "ask-sheet-in", "ask-sheet-out", "ask-scrim-in", "ask-scrim-out", "ask-rise"]) {
      expect(keyframes(name)).not.toMatch(/\b(width|height|top|left)\s*:/);
    }
  });
});

type FakeDialog = {
  open: boolean;
  hasAttribute: (name: string) => boolean;
  setAttribute: (name: string) => void;
  addEventListener: (type: string, listener: (event: { target: unknown }) => void) => void;
  removeEventListener: (type: string, listener: (event: { target: unknown }) => void) => void;
  fire: (type: string) => void;
  closing: () => boolean;
};

function fakeDialog(): FakeDialog {
  const attrs = new Set<string>();
  const listeners = new Map<string, Set<(event: { target: unknown }) => void>>();
  const dialog: FakeDialog = {
    open: true,
    hasAttribute: (name) => attrs.has(name),
    setAttribute: (name) => {
      attrs.add(name);
    },
    addEventListener: (type, listener) => {
      const set = listeners.get(type) ?? new Set();
      set.add(listener);
      listeners.set(type, set);
    },
    removeEventListener: (type, listener) => {
      listeners.get(type)?.delete(listener);
    },
    fire: (type) => {
      for (const listener of listeners.get(type) ?? []) listener({ target: dialog });
    },
    closing: () => attrs.has("data-closing"),
  };
  return dialog;
}

describe("closing waits for the animation", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("keeps the dialog mounted until animationend, then unmounts", async () => {
    const { closeDialog } = await import("@/components/useModal");
    const dialog = fakeDialog();
    const onClose = vi.fn();
    closeDialog(dialog as unknown as HTMLDialogElement, onClose);
    expect(dialog.closing()).toBe(true);
    expect(onClose).not.toHaveBeenCalled();
    dialog.fire("animationend");
    expect(onClose).toHaveBeenCalledOnce();
    expect(dialog.hasAttribute("data-closing")).toBe(true);
  });

  it("unmounts on the 400 ms fallback when no animationend arrives", async () => {
    vi.useFakeTimers();
    const { closeDialog } = await import("@/components/useModal");
    const dialog = fakeDialog();
    const onClose = vi.fn();
    closeDialog(dialog as unknown as HTMLDialogElement, onClose);
    vi.advanceTimersByTime(399);
    expect(onClose).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("keeps the drawer mounted with data-closing and returns focus after close", () => {
    const modal = read("components/useModal.ts");
    expect(modal).toContain('setAttribute("data-closing", "")');
    expect(modal).toContain('addEventListener("animationend"');
    expect(modal).toContain("EXIT_MS = 400");
    expect(read("components/assistant/Drawer.tsx")).toContain("closeDialog(dialog.current, onClose)");
    const capsule = read("components/assistant/HeaderCapsule.tsx");
    expect(capsule).toContain("ask.current?.focus({ preventScroll: true })");
    expect(capsule).toContain("requestAnimationFrame");
  });
});

describe("reduced motion", () => {
  it("stops every new animation and transition", () => {
    const blocks = [...css.matchAll(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/g)].map((match) => match[1] ?? "");
    const reduced = blocks.find((block) => block.includes(".ask-drawer")) ?? "";
    for (const selector of [
      ".ask-drawer",
      ".ask-drawer[open]",
      ".ask-drawer[data-closing]",
      ".ask-drawer[open]::backdrop",
      ".ask-drawer[data-closing]::backdrop",
      ".ask-steps li",
      ".ask-answer",
    ]) {
      expect(reduced, selector).toContain(selector);
    }
    expect(reduced).toContain("animation: none");
    expect(reduced).toContain("transition: none");
  });
});

describe("the first-open shell", () => {
  it("draws the drawer's frame, title, and skeleton lines", () => {
    const html = renderToStaticMarkup(<DrawerShell id="ask-kestrel-drawer" onClose={() => undefined} />);
    expect(html).toContain('class="ask-drawer"');
    expect(html).toContain(ASK_COPY.title);
    expect(html).toContain("ask-drawer-head");
    expect(html).toContain("sk ask-shell-line");
    expect(html).toContain('aria-busy="true"');
  });

  it("shows while the drawer chunk is pending, from the first-load file", () => {
    const capsule = read("components/assistant/HeaderCapsule.tsx");
    expect(capsule.indexOf("setLoading(true)")).toBeLessThan(capsule.indexOf('import("./Drawer")'));
    expect(capsule).toContain("open && !Drawer && loading");
    expect(capsule).toContain("<DrawerShell");
    expect(read("components/assistant/DrawerShell.tsx")).not.toContain('from "./Drawer"');
  });
});

describe("the streamed answer follows the reader only at the bottom", () => {
  it("counts the last 24 px as the bottom", () => {
    expect(atBottom(0, 1000, 600)).toBe(false);
    expect(atBottom(370, 1000, 600)).toBe(false);
    expect(atBottom(376, 1000, 600)).toBe(true);
    expect(atBottom(400, 1000, 600)).toBe(true);
  });

  it("pins the scroller to the bottom only while pinned", () => {
    const view = read("components/assistant/DrawerView.tsx");
    expect(view).toContain("atBottom(");
    expect(view).toContain("if (!el || !pinned.current) return");
    expect(view).toContain("el.scrollTop = el.scrollHeight");
  });
});

describe("first open slides once", () => {
  it("the drawer that replaces the shell skips its own entry slide", () => {
    const web = join(__dirname, "..");
    const css = readFileSync(join(web, "app/styles/controls.css"), "utf8");
    expect(css).toMatch(/\.ask-drawer\[data-settled\]\[open\]:not\(\[data-closing\]\)[^{]*\{\s*animation: none;/);
    const capsule = readFileSync(join(web, "components/assistant/HeaderCapsule.tsx"), "utf8");
    expect(capsule).toContain("settled={viaShell}");
    expect(readFileSync(join(web, "components/assistant/Drawer.tsx"), "utf8")).toContain(`data-settled={settled ? "" : undefined}`);
  });
});
