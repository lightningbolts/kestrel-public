// K-463 (decision 0516): one highlight slides between the options of every dropdown and the rows of
// the workspace folder tree, the way the segmented control's thumb does (decision 0463), and a
// current row and a hovered row in the tree never touch.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { boxWithin, glideOff, glideTo } from "@/lib/glide";
import { siteCss } from "./k377-css";

const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
const blocks = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)].map((m) => ({ sel: m[1]!.trim(), body: m[2]!.trim() }));
const rule = (re: RegExp) => blocks.filter((b) => b.sel.split(",").some((s) => re.test(s.trim())));

type Rect = { left: number; top: number; width: number; height: number };
/** A stand-in element: a box, scroll offsets, data attributes and style properties. */
function fake(rect: Rect, extra: Partial<{ scrollLeft: number; scrollTop: number; clientLeft: number; clientTop: number }> = {}) {
  const props: Record<string, string> = {};
  const stillAtFlush: boolean[] = [];
  const el = {
    dataset: {} as Record<string, string>,
    style: { setProperty: (k: string, v: string) => void (props[k] = v) },
    getBoundingClientRect: () => rect,
    scrollLeft: 0,
    scrollTop: 0,
    clientLeft: 0,
    clientTop: 0,
    ...extra,
    get offsetWidth() {
      stillAtFlush.push("glideStill" in el.dataset);
      return rect.width;
    },
  };
  return { el, props, stillAtFlush };
}

describe("boxWithin", () => {
  it("measures an item from the host's padding box, counting the host's scroll", () => {
    const host = fake({ left: 100, top: 200, width: 300, height: 320 }, { scrollTop: 90, clientLeft: 1, clientTop: 1 });
    const item = fake({ left: 107, top: 241, width: 286, height: 37 });
    expect(boxWithin(host.el as unknown as HTMLElement, item.el as unknown as Element)).toEqual({ x: 6, y: 130, w: 286, h: 37 });
  });

  it("gives nothing for a hidden item", () => {
    const host = fake({ left: 0, top: 0, width: 300, height: 300 });
    const item = fake({ left: 0, top: 0, width: 0, height: 0 });
    expect(boxWithin(host.el as unknown as HTMLElement, item.el as unknown as Element)).toBeNull();
  });
});

describe("glideTo", () => {
  const host = () => fake({ left: 0, top: 0, width: 300, height: 300 });
  const at = (top: number) => fake({ left: 6, top, width: 280, height: 36 }).el as unknown as Element;

  it("places the highlight on the item at once the first time, then lets the next move slide", () => {
    const h = host();
    glideTo(h.el as unknown as HTMLElement, at(6), true);
    expect(h.el.dataset.glide).toBe("on");
    expect(h.props["--glide-y"]).toBe("6px");
    expect(h.props["--glide-x"]).toBe("6px");
    expect(h.props["--glide-w"]).toBe("280px");
    expect(h.props["--glide-h"]).toBe("36px");
    // The first place was committed with the slide off, and the slide is back on after it.
    expect(h.stillAtFlush).toEqual([true]);
    expect("glideStill" in h.el.dataset).toBe(false);

    glideTo(h.el as unknown as HTMLElement, at(42), true);
    expect(h.props["--glide-y"]).toBe("42px");
    expect(h.stillAtFlush).toEqual([true]);
  });

  it("moves at once when the change is not the reader's", () => {
    const h = host();
    glideTo(h.el as unknown as HTMLElement, at(6), true);
    glideTo(h.el as unknown as HTMLElement, at(78), false);
    expect(h.props["--glide-y"]).toBe("78px");
    expect(h.stillAtFlush).toEqual([true, true]);
  });

  it("hides, then comes back in place without sliding from the old row", () => {
    const h = host();
    glideTo(h.el as unknown as HTMLElement, at(6), true);
    glideOff(h.el as unknown as HTMLElement);
    expect(h.el.dataset.glide).toBe("off");
    glideTo(h.el as unknown as HTMLElement, at(150), true);
    expect(h.el.dataset.glide).toBe("on");
    expect(h.stillAtFlush).toEqual([true, true]);
  });

  it("hides when there is no item to sit on", () => {
    const h = host();
    glideTo(h.el as unknown as HTMLElement, at(6), true);
    glideTo(h.el as unknown as HTMLElement, null, true);
    expect(h.el.dataset.glide).toBe("off");
  });
});

describe("the glide's styles", () => {
  const hosts = [/^\.sel ul:not\(#_\)::before$/, /^\.pick-menu::before$/, /^\.tree::before$/, /^\.menu \.drop::before$/];

  it("draws one highlight from the glide's place in every menu and in the tree", () => {
    for (const re of hosts) {
      const [b] = rule(re);
      expect(b, String(re)).toBeDefined();
      expect(b!.body).toMatch(/position: absolute/);
      expect(b!.body).toMatch(/transform: translate\(var\(--glide-x[^)]*\), var\(--glide-y[^)]*\)\)/);
      expect(b!.body).toMatch(/width: var\(--glide-w/);
      expect(b!.body).toMatch(/height: var\(--glide-h/);
      expect(b!.body).toMatch(/pointer-events: none/);
      expect(b!.body).toMatch(/transition:[^;]*transform/);
    }
  });

  it("shows it only once placed, and places it without a slide when told", () => {
    for (const host of [/^\.sel ul/, /^\.pick-menu/, /^\.tree/, /^\.menu \.drop/]) {
      const on = rule(/\[data-glide="on"\](:not\(#_\))?::before$/).filter((b) => b.sel.split(",").some((s) => host.test(s.trim())));
      expect(on.some((b) => /opacity: 1/.test(b.body)), String(host)).toBe(true);
    }
    const still = rule(/\[data-glide-still\](:not\(#_\))?::before$/);
    expect(still.length).toBeGreaterThan(0);
    expect(still.every((b) => !/transform/.test(b.body.replace(/transition: opacity[^;]*/, "")))).toBe(true);
  });

  it("weights the listbox's state rules with the same guard as its base rule, so they win", () => {
    const states = blocks
      .flatMap((b) => b.sel.split(",").map((s) => s.trim()))
      .filter((s) => /^\.sel ul\[data-glide[^\]]*\].*::before$/.test(s));
    expect(states.length).toBe(2);
    for (const s of states) expect(s).toContain(":not(#_)");
  });

  it("drops all motion under prefers-reduced-motion", () => {
    const reduced = [...siteCss().matchAll(/@media \(prefers-reduced-motion: reduce\) \{([^@]*?\})\s*\}/g)].map((m) => m[1]!).join("\n");
    for (const name of [".sel ul", ".pick-menu", ".tree", ".menu .drop"]) {
      expect(reduced, name).toContain(name);
    }
    expect(reduced).toMatch(/::before[^{]*\{[^}]*transition: none/);
  });

  it("takes the row's own hover shade away once the glide draws it", () => {
    expect(rule(/^\.sel ul\[data-glide\] li\.active$/).some((b) => /background: (transparent|none)/.test(b.body))).toBe(true);
    expect(rule(/^\.pick-menu\[data-glide\] button:hover$/).some((b) => /background: (transparent|none)/.test(b.body))).toBe(true);
    expect(rule(/^\.tree\[data-glide\] \.item:not\(\[aria-current="page"\]\):hover$/).some((b) => /background: (transparent|none)/.test(b.body))).toBe(true);
  });

  it("keeps the current folder's own shade", () => {
    expect(rule(/^\.tree \.item\[aria-current="page"\]$/).some((b) => /background: var\(--track\)/.test(b.body))).toBe(true);
  });
});

describe("the folder tree's rows", () => {
  it("leave a gap between two rows, so a current row and a hovered row never touch", () => {
    const [b] = rule(/^\.tree \.item \+ \.item$/);
    expect(b).toBeDefined();
    const gap = Number(/margin-top: (\d+)px/.exec(b!.body)?.[1]);
    expect(gap).toBeGreaterThanOrEqual(4);
  });

  it("is the glide's positioned box at every width", () => {
    expect(rule(/^\.tree$/).some((b) => /position: relative/.test(b.body))).toBe(true);
  });
});

describe("the menus use the glide", () => {
  const src = (p: string) => readFileSync(p, "utf8");
  it.each(["components/MenuSelect.tsx", "components/MultiMenuSelect.tsx", "components/PositionSelect.tsx"])(
    "%s slides the highlight to the active option",
    (p) => {
      expect(src(p)).toMatch(/useListGlide\(list, open, active\)/);
    },
  );
  it("the Track and Follow menus and the folder tree follow the pointer and the keyboard", () => {
    expect(src("components/PickButton.tsx")).toMatch(/useHoverGlide\(/);
    expect(src("components/WorkspaceFrame.tsx")).toMatch(/useHoverGlide\(nav, "\.item"/);
    expect(src("components/WorkspaceFrame.tsx")).toMatch(/useHoverGlide\(nav, "a", "\.menu \.drop"/);
  });
});
