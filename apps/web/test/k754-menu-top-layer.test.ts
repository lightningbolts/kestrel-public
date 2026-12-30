// K-754: a menu floated out of a scrolling sidebar goes into the top layer, so the main column
// can't paint over it. Before this, the floated menu was fixed with z-index 45, which still lost
// to the main column, because the workspace sidebar starts its own stacking context.
import { afterEach, describe, expect, it, vi } from "vitest";
import { placeMenu } from "@/lib/menuPlacement";
import { siteCss } from "./k377-css";

type Rect = { top: number; bottom: number; left: number; right: number };
type Fake = { rect: Rect; style: Record<string, string>; parent: Fake | null; tag?: string };

function el(f: Fake): HTMLElement {
  return {
    tagName: f.tag ?? "DIV",
    style: {} as Record<string, string>,
    dataset: {} as Record<string, string>,
    scrollHeight: 200,
    offsetWidth: 240,
    getBoundingClientRect: () => f.rect,
    get parentElement() {
      return f.parent ? el(f.parent) : null;
    },
    __computed: f.style,
  } as unknown as HTMLElement;
}

/** A menu with the Popover API, recording what it was asked to do. */
function popMenu(parent: Fake) {
  const attrs = new Map<string, string>();
  const calls: string[] = [];
  let open = false;
  const menu = Object.assign(el({ rect: { top: 148, bottom: 348, left: 16, right: 256 }, style: { position: "absolute" }, parent }), {
    setAttribute: (k: string, v: string) => void attrs.set(k, v),
    removeAttribute: (k: string) => void attrs.delete(k),
    hasAttribute: (k: string) => attrs.has(k),
    matches: (q: string) => q === ":popover-open" && open,
    showPopover: () => {
      calls.push("show");
      open = true;
    },
    hidePopover: () => {
      calls.push("hide");
      open = false;
    },
  });
  return { menu, attrs, calls, isOpen: () => open };
}

function stub() {
  vi.stubGlobal("window", { innerHeight: 900 });
  vi.stubGlobal("document", { documentElement: { clientWidth: 1440 } });
  vi.stubGlobal("getComputedStyle", (n: { __computed: Record<string, string> }) => n.__computed);
}
afterEach(() => vi.unstubAllGlobals());

const body: Fake = { rect: { top: 0, bottom: 2000, left: 0, right: 1440 }, style: {}, parent: null, tag: "BODY" };
const sidebar: Fake = { rect: { top: 0, bottom: 900, left: 0, right: 300 }, style: { overflowX: "hidden", overflowY: "auto" }, parent: body };
const button = el({ rect: { top: 100, bottom: 140, left: 16, right: 280 }, style: {}, parent: sidebar });

describe("a floated menu goes into the top layer (K-754)", () => {
  it("shows a menu floated out of a scrolling sidebar as a manual popover", () => {
    stub();
    const m = popMenu(sidebar);
    placeMenu(button, m.menu, 320, { float: true });
    expect(m.menu.style.position).toBe("fixed");
    expect(m.attrs.get("popover")).toBe("manual");
    expect(m.isOpen()).toBe(true);
  });

  it("takes the menu out of the top layer before measuring it again, then lifts it back", () => {
    stub();
    const m = popMenu(sidebar);
    placeMenu(button, m.menu, 320, { float: true });
    placeMenu(button, m.menu, 320, { float: true });
    expect(m.calls).toEqual(["show", "hide", "show"]);
    expect(m.isOpen()).toBe(true);
  });

  it("leaves a menu that needs no floating in the page", () => {
    stub();
    const m = popMenu(body);
    placeMenu(button, m.menu, 320, { float: true });
    expect(m.attrs.has("popover")).toBe(false);
    expect(m.calls).toEqual([]);
  });

  it("keeps the old fixed menu where the Popover API is missing", () => {
    stub();
    const menu = el({ rect: { top: 148, bottom: 348, left: 16, right: 256 }, style: { position: "absolute" }, parent: sidebar });
    expect(() => placeMenu(button, menu, 320, { float: true })).not.toThrow();
    expect(menu.style.position).toBe("fixed");
    expect(menu.style.zIndex).toBe("45");
  });

  it("gives a top-layer menu the page's text color, not the popover default", () => {
    const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
    expect(css).toMatch(/\[role="listbox"\]\[popover\]:not\(#_\)\s*\{\s*color: var\(--ink\);/);
  });
});
