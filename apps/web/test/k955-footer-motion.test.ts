// K-955 (decision 0855): the phone footer slides, and stays a native <details>.
import { describe, expect, it, vi } from "vitest";
import { slideFooterGroup } from "@/components/FooterGroup";

function group(open: boolean, height: number) {
  const frames: { from: Keyframe; to: Keyframe }[] = [];
  const attrs = new Set<string>();
  const slide: { onfinish: (() => void) | null; cancel: () => void } = { onfinish: null, cancel: vi.fn() };
  let shown = height;
  const list = {
    getBoundingClientRect: () => ({ height: shown }),
    getAnimations: () => [{ cancel: () => { shown = 200; } }],
    animate: ([from, to]: Keyframe[]) => { frames.push({ from: from!, to: to! }); return slide; },
  };
  const el = {
    open,
    querySelector: () => list,
    hasAttribute: (name: string) => attrs.has(name),
    toggleAttribute: (name: string, on: boolean) => { if (on) attrs.add(name); else attrs.delete(name); },
    removeAttribute: (name: string) => attrs.delete(name),
  };
  vi.stubGlobal("getComputedStyle", () => ({ paddingBottom: "14px", getPropertyValue: () => "ease" }));
  return { el: el as unknown as HTMLDetailsElement, attrs, frames, slide, setShown: (h: number) => { shown = h; } };
}

describe("K-955 footer slide", () => {
  it("opens from nothing to the full height", () => {
    const g = group(false, 0);
    slideFooterGroup(g.el);
    expect(g.el.open).toBe(true);
    expect(g.frames[0]).toMatchObject({ from: { height: "0px" }, to: { height: "200px" } });
  });

  it("stays open while it closes, then closes", () => {
    const g = group(true, 200);
    slideFooterGroup(g.el);
    expect(g.el.open).toBe(true);
    expect(g.attrs.has("data-closing")).toBe(true);
    expect(g.frames[0]).toMatchObject({ from: { height: "200px" }, to: { height: "0px" } });
    g.slide.onfinish!();
    expect(g.el.open).toBe(false);
    expect(g.attrs.has("data-closing")).toBe(false);
  });

  it("turns back from its current height on a second tap", () => {
    const g = group(true, 200);
    slideFooterGroup(g.el);
    g.setShown(80);
    slideFooterGroup(g.el);
    expect(g.attrs.has("data-closing")).toBe(false);
    expect(g.frames[1]).toMatchObject({ from: { height: "80px" }, to: { height: "200px" } });
  });
});
