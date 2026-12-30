// Design spec section 10, "Stable layout": choosing an option never moves the rest of the page.
// The select reserves the width of its longest option, and selected items never change weight.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MenuSelect } from "@/components/MenuSelect";
import { scrollWithin } from "@/lib/scrollWithin";
import { menuAlignEnd, menuPlacement } from "@/lib/menuPlacement";
import { defaultJurisdiction } from "@/lib/data/lists";
import { readdirSync, statSync } from "node:fs";
import { siteCss } from "./k377-css";

const options = [
  { value: "", label: "All" },
  { value: "ways", label: "Appropriations and Ways and Means" },
  { value: "h", label: "Housing" },
];

describe("stable layout", () => {
  it("sizes the select to its longest options, showing only the chosen one", () => {
    const html = renderToStaticMarkup(<MenuSelect name="c" label="Committee" options={options} defaultValue="h" />);
    const sizer = html.slice(html.indexOf('class="sel-sizer"'));
    // The three longest labels size the box (K-325, decision 0398): here the placeholder and every
    // option but the shortest, "All".
    for (const l of ["Choose", "Appropriations and Ways and Means", "Housing"]) {
      expect(sizer).toContain(`<span aria-hidden="true">${l}</span>`);
    }
    expect(sizer).not.toContain('<span aria-hidden="true">All</span>');
    expect(sizer).toContain('<span class="sel-current">Housing</span>');
    // Server markup names the native select that stands in until hydration (decision 0067).
    expect(html).toContain('<select name="c" aria-label="Committee" class="sel-native" data-toggle="">');
  });

  it("renders the same sizing cells whatever is chosen", () => {
    const cells = (v: string) =>
      renderToStaticMarkup(<MenuSelect name="c" label="Committee" options={options} defaultValue={v} />).match(
        /<span aria-hidden="true">[^<]*<\/span>/g,
      );
    expect(cells("")).toEqual(cells("ways"));
  });

  it("marks selected items without changing font weight or size", () => {
    const css = siteCss();
    const selected = css
      .split("}")
      .filter((rule) => /\[aria-(current|pressed|selected)=|\.active\b/.test(rule.split("{")[0] ?? ""));
    expect(selected.length).toBeGreaterThan(0);
    // One exception (decision 0447): the header's current link is navy at weight 600, and every header
    // link carries an invisible bold copy of its label, so it is as wide as its bold self either way.
    const BOLD_HELD = '.pub-links a[aria-current="page"]';
    for (const rule of selected) {
      if ((rule.split("{")[0] ?? "").trim() === BOLD_HELD) continue;
      expect(rule).not.toMatch(/font-(weight|size)|font:/);
    }
    expect(css).toMatch(/\.pub-links a \{ display: inline-flex; flex-direction: column; \}/);
    expect(css).toMatch(/\.pub-links a::after \{ content: attr\(data-label\); height: 0; overflow: hidden; visibility: hidden; font-weight: 600;/);
    expect(readFileSync(join(__dirname, "..", "components", "NavLink.tsx"), "utf8")).toContain('data-label={typeof children === "string" ? children : undefined}');
  });

  it("gives buttons, fields, and selects one shared height", () => {
    const css = siteCss();
    expect(css).toMatch(/--control-h:\s*44px/);
    const rule = css.slice(css.indexOf(".btn, .sel > button, input:not([type])"));
    expect(rule.slice(0, rule.indexOf("}"))).toContain("height: var(--control-h)");
  });

  it("scrolls a list without scrolling the page", () => {
    const box = (top: number, bottom: number) => ({ getBoundingClientRect: () => ({ top, bottom }) });
    const list = { ...box(100, 300), scrollTop: 50 } as unknown as HTMLElement;
    scrollWithin(list, box(320, 350) as unknown as Element);
    expect(list.scrollTop).toBe(100);
    scrollWithin(list, box(80, 110) as unknown as Element);
    expect(list.scrollTop).toBe(80);
    scrollWithin(list, box(150, 200) as unknown as Element);
    expect(list.scrollTop).toBe(80);
  });

  it("reserves the scrollbar and never uses scrollIntoView in menus and dialogs", () => {
    const css = siteCss();
    expect(css).toMatch(/scrollbar-gutter:\s*stable/);
    const dir = join(__dirname, "..", "components");
    const files = readdirSync(dir).filter((f) => statSync(join(dir, f)).isFile() && /(Menu|Select|Dialog|Pick|Modal|Panel)/.test(f));
    for (const f of files) expect(readFileSync(join(dir, f), "utf8"), f).not.toContain("scrollIntoView(");
  });

  it("opens a menu on the side with room, capped to fit on screen", () => {
    // Room below: opens down, capped at the list's own limit.
    expect(menuPlacement({ top: 100, bottom: 136 }, 800, 400, 320)).toEqual({ up: false, maxHeight: 320 });
    // Near the bottom of the screen: opens up, no taller than the room above.
    expect(menuPlacement({ top: 700, bottom: 736 }, 800, 400, 320)).toEqual({ up: true, maxHeight: 320 });
    expect(menuPlacement({ top: 300, bottom: 336 }, 400, 600)).toEqual({ up: true, maxHeight: 292 });
    // A short menu that fits below stays below even near the bottom.
    expect(menuPlacement({ top: 600, bottom: 636 }, 800, 100)).toEqual({ up: false, maxHeight: 156 });
  });
});

describe("menus near the right edge (UI test 2026-11-25, F-38)", () => {
  it("lines a menu up with its button's right edge when it would run off screen", () => {
    expect(menuAlignEnd({ left: 1300, right: 1420 }, 1444, 260)).toBe(true);
    expect(menuAlignEnd({ left: 100, right: 220 }, 1444, 260)).toBe(false);
    // No room on either side: keep the left edge, and the menu's max width keeps it on screen.
    expect(menuAlignEnd({ left: 20, right: 140 }, 300, 290)).toBe(false);
  });
});

describe("add-bills legislature (UI test 2026-11-25, F-37)", () => {
  const all = [
    { id: "al", abbr: "al" },
    { id: "or", abbr: "or" },
    { id: "wa", abbr: "wa" },
  ];
  it("starts on the legislature most of the list's bills are from", () => {
    expect(defaultJurisdiction([{ jurisdictionId: "or" }, { jurisdictionId: "or" }, { jurisdictionId: "wa" }], all, "wa")).toBe("or");
  });
  it("starts an empty list on the home state, not the first in the menu", () => {
    expect(defaultJurisdiction([], all, "wa")).toBe("wa");
    expect(defaultJurisdiction([], all.slice(0, 2), "wa")).toBe("al");
  });
});
