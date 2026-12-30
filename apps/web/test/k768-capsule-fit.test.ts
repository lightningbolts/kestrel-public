// K-768: the header capsule (alert bell + Ask Kestrel) matches the Search pill beside it, its shades
// sit inside its border, and every header holds one row on a phone (owner, 2026-12-11).
import { describe, expect, it } from "vitest";
import { declsFor, tokenAt } from "./k434-css";

const WIDTHS = [320, 375, 768, 1440];
const px = (v: string | undefined) => Number.parseFloat(v ?? "NaN");

describe("the capsule is exactly as tall as the Search pill", () => {
  for (const width of WIDTHS) {
    it(`${width} px: the same height token, border width and side padding`, () => {
      const capsule = declsFor(".ask-capsule", { width });
      const token = tokenAt("--control-h-sm", { width });
      // Each Search pill is --control-h-sm tall, or the 44 px that token is at phone width.
      for (const search of [".pub-nav .search-btn", ".ws-bar .search-btn"]) {
        const h = declsFor(search, { width }).get("height");
        expect(h === "var(--control-h-sm)" ? token : h, search).toBe(token);
      }
      expect(capsule.get("height")).toBe("var(--control-h-sm)");
      expect(capsule.get("box-sizing")).toBe("border-box");
      expect(capsule.get("border")).toMatch(/^1px solid /);
      expect(declsFor(".pub-nav .search-btn", { width: 1440 }).get("border")).toMatch(/^1px solid /);
      if (width > 640) expect(declsFor(".ask-button", { width }).get("padding")).toBe(declsFor(".pub-nav .search-btn", { width }).get("padding"));
    });
  }

  it("is 36 px on a desktop and 44 px at 900 px and below, like Search", () => {
    expect(tokenAt("--control-h-sm", { width: 1440 })).toBe("36px");
    expect(tokenAt("--control-h-sm", { width: 768 })).toBe("44px");
    expect(tokenAt("--control-h-sm", { width: 375 })).toBe("44px");
  });
});

describe("hover, press and focus sit inside the border", () => {
  const shade = ".ask-button::before";
  const bellShade = ".ask-capsule .bell-button::before";

  it("draws each shade as a pill inset 2 px in its cell, never on the button itself", () => {
    for (const sel of [shade, bellShade]) {
      const d = declsFor(sel, { width: 1440 });
      expect(d.get("position"), sel).toBe("absolute");
      expect(d.get("inset"), sel).toBe("2px");
      expect(d.get("border-radius"), sel).toBe("999px");
      expect(d.get("transition"), sel).toMatch(/background-color 120ms var\(--ease\)/);
    }
    expect(declsFor(".ask-capsule-cell", { width: 1440 }).get("position")).toBe("relative");
    expect(declsFor(".ask-capsule .bell-button", { width: 1440 }).get("position")).toBe("static");
    expect(declsFor(".ask-button:hover", { width: 1440 }).has("background")).toBe(false);
    expect(declsFor(".ask-capsule .bell-button:hover", { width: 1440 }).get("background")).toBe("transparent");
  });

  it("uses the site's hover and press tokens and rings focus on the shade's edge", () => {
    expect(declsFor(".ask-button:hover::before", { width: 1440 }).get("background")).toBe("var(--sunk)");
    expect(declsFor(".ask-button:active::before", { width: 1440 }).get("background")).toBe("var(--track)");
    // The focus ring is each button's own 2 px navy outline, 4 px in, on the shade's edge: above
    // 900 px a button is its cell's height (decision 0447), and below it keeps its 44 px target.
    for (const sel of [".ask-button:focus-visible", ".ask-capsule .bell-button:focus-visible"]) {
      expect(declsFor(sel, { width: 1440 }).get("outline"), sel).toBe("2px solid var(--navy)");
      expect(declsFor(sel, { width: 1440 }).get("outline-offset"), sel).toBe("-4px");
    }
    expect(declsFor(".ask-button", { width: 1440 }).get("min-height")).toBe("0");
    expect(declsFor(".ask-button", { width: 768 }).get("min-height")).toBe("44px");
    expect(declsFor(".ask-capsule .bell-button", { width: 375 }).get("min-height")).toBe("44px");
  });

  it("keeps the badge's room: the bell's width is fixed at every width", () => {
    for (const width of WIDTHS) {
      const bell = declsFor(".ask-capsule .bell-button", { width });
      expect(bell.get("width"), String(width)).toBe(bell.get("min-width"));
      expect(px(bell.get("width")), String(width)).toBeGreaterThanOrEqual(40);
    }
  });
});

describe("one header row on a phone", () => {
  it("folds the workspace bar's second row away and fixes its height to one row", () => {
    for (const width of [320, 375]) {
      expect(declsFor(".ws-bar::after", { width }).get("display"), String(width)).toBe("none");
      expect(declsFor(".ws-bar > .ws-bar-links", { width }).get("display"), String(width)).toBe("none");
      expect(tokenAt("--ws-bar-h", { width }), String(width)).toBe("61px");
    }
    expect(declsFor(".ws-bar > .tree-open", { width: 375 }).get("width")).toBe("44px");
  });

  it("never lets a header control shrink under its neighbour", () => {
    expect(declsFor(".pub-nav nav > :is(.search-btn, .pub-menu, .ask-capsule, .avatar-menu, .btn.link)", { width: 375 }).get("flex")).toBe("none");
    expect(declsFor(".ws-bar > :is(.tree-open, .search-btn, .ask-capsule, .avatar-menu)", { width: 375 }).get("flex")).toBe("none");
  });

  it("fits a 320 px phone: 40 px controls and gaps of 4 to 6 px", () => {
    const at = (sel: string) => declsFor(sel, { width: 320 });
    // 4 px at 340 px and below, as the workspace bar has had since K-1046, so the two match (K-1083).
    expect(at(".pub-nav nav").get("gap")).toBe("4px");
    expect(declsFor(".pub-nav nav", { width: 360 }).get("gap")).toBe("6px");
    expect(at(".pub-menu-btn").get("width")).toBe("40px");
    expect(at(".ask-button").get("width")).toBe("40px");
    expect(at(".ask-capsule .bell-button").get("width")).toBe("40px");
  });
});
