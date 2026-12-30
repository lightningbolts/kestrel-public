// K-414: menus stay on screen and Nay seats stay readable in dark mode (Neon review, 2026-12-03).
// docs/decisions/0472-menus-left-bands-unclipped-pale-tokens.md
import { afterEach, describe, expect, it, vi } from "vitest";
import { clipBand, menuAlignEnd, menuShift, placeMenu } from "@/lib/menuPlacement";
import type { VoteMapSeat } from "@/lib/data/voteMap";
import { shadeUnits } from "@/lib/map/voteShading";
import { groupOf, type Seat } from "@/lib/seats";
import { siteCss } from "./k377-css";

const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

/** Every declaration block whose selector list matches `sel`, joined. */
function rules(sel: RegExp): string[] {
  return [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)].filter((m) => sel.test(m[1]!.trim())).map((m) => `${m[1]!.trim()} { ${m[2]!.trim()} }`);
}

type Rect = { top: number; bottom: number; left: number; right: number };
type Fake = { rect: Rect; style: Record<string, string>; parent: Fake | null; tag?: string; width?: number };

function el(f: Fake): HTMLElement {
  const node = {
    tagName: f.tag ?? "DIV",
    style: {} as Record<string, string>,
    dataset: {} as Record<string, string>,
    scrollHeight: 200,
    offsetWidth: f.width ?? 240,
    getBoundingClientRect: () => f.rect,
    get parentElement() {
      return f.parent ? el(f.parent) : null;
    },
    __computed: f.style,
  };
  return node as unknown as HTMLElement;
}

function stub(width: number) {
  vi.stubGlobal("window", { innerHeight: 900 });
  vi.stubGlobal("document", { documentElement: { clientWidth: width } });
  vi.stubGlobal("getComputedStyle", (n: { __computed: Record<string, string> }) => n.__computed);
}

afterEach(() => vi.unstubAllGlobals());

describe("pick menus open from the left and flip with data-end", () => {
  it("sets left: 0 on .pick-menu by default and right: 0 only under [data-end]", () => {
    const base = rules(/^\.pick-menu$/);
    expect(base.join(" ")).toMatch(/\bleft: 0;/);
    expect(base.join(" ")).not.toMatch(/\bright: 0;/);
    expect(rules(/(^|,\s*)\.pick-menu\[data-end\]/).join(" ")).toMatch(/left: auto; right: 0;/);
    expect(rules(/(^|,\s*)\.sel ul\[data-end\]/).join(" ")).toMatch(/left: auto; right: 0;/);
  });

  it("drops the row-leader override that never matched Follow or Track", () => {
    expect(css).not.toContain(".pick:first-child .pick-menu");
  });

  it("flips a menu whose button sits near the right edge", () => {
    const body: Fake = { rect: { top: 0, bottom: 2000, left: 0, right: 1440 }, style: {}, parent: null, tag: "BODY" };
    const wrap: Fake = { rect: { top: 100, bottom: 140, left: 1300, right: 1420 }, style: { overflowX: "visible", overflowY: "visible" }, parent: body };
    const trigger = el({ rect: { top: 100, bottom: 140, left: 1300, right: 1420 }, style: {}, parent: wrap });
    const menu = el({ rect: { top: 148, bottom: 348, left: 1300, right: 1540 }, style: { position: "absolute" }, parent: wrap });
    stub(1440);
    placeMenu(trigger, menu);
    expect(menu.dataset.end).toBe("");
    expect(menu.style.translate).toBe("");
  });

  it("leaves a menu whose button sits near the left edge opening rightward (Follow at 375 px)", () => {
    const body: Fake = { rect: { top: 0, bottom: 2000, left: 0, right: 375 }, style: {}, parent: null, tag: "BODY" };
    const trigger = el({ rect: { top: 100, bottom: 140, left: 16, right: 120 }, style: {}, parent: body });
    const menu = el({ rect: { top: 148, bottom: 348, left: 16, right: 256 }, style: { position: "absolute" }, parent: body });
    stub(375);
    placeMenu(trigger, menu);
    expect(menu.dataset.end).toBeUndefined();
    expect(menu.style.translate).toBe("");
  });

  it("slides a menu that fits on neither side of a narrow mid-row button back on screen", () => {
    // 375 px window, a 100 px button at 140-240, a 300 px menu: left-open ends at 440, end-open starts at -60.
    expect(menuAlignEnd({ left: 140, right: 240 }, 375, 300)).toBe(false);
    expect(menuShift({ left: 140, right: 240 }, 375, 300, false)).toBe(-73);
    expect(menuShift({ left: 16, right: 120 }, 375, 240, false)).toBe(0);
    expect(menuShift({ left: 1300, right: 1420 }, 1440, 240, true)).toBe(0);
  });
});

describe("bands never clip an open menu", () => {
  const bands = /^(\.pp-band|\.bands > :nth-child\(even\)|\.dash-bands > section:nth-of-type\(even\))$/;

  it("draws each full-width band sideways only, with no clip path", () => {
    const found = rules(bands);
    expect(found.length).toBe(3);
    for (const r of found) {
      expect(r).not.toMatch(/clip-path/);
      expect(r).not.toMatch(/box-shadow: 0 0 0 100vmax/);
      expect(r).toContain("border-image: linear-gradient(var(--raised) 0 0) fill 0 / 0 / 0 100vmax;");
    }
  });

  it("treats an ancestor's clip path as a boundary in clipBand()", () => {
    const body: Fake = { rect: { top: 0, bottom: 2000, left: 0, right: 1200 }, style: {}, parent: null, tag: "BODY" };
    const band: Fake = {
      rect: { top: 300, bottom: 600, left: 0, right: 1200 },
      style: { overflowX: "visible", overflowY: "visible", clipPath: "inset(0px -100vmax)" },
      parent: body,
    };
    stub(1200);
    const plain: Fake = { rect: { top: 0, bottom: 900, left: 0, right: 1200 }, style: { overflowX: "visible", overflowY: "visible", clipPath: "none" }, parent: body };
    expect(clipBand(el({ rect: band.rect, style: {}, parent: band }))).toEqual({ top: 300, bottom: 600 });
    expect(clipBand(el({ rect: plain.rect, style: {}, parent: plain }))).toBeNull();
  });
});

describe("Nay seats use the calibrated pale party tokens", () => {
  const seat = (party: string, position: string): Seat =>
    ({
      key: "k",
      personId: null,
      name: "A. Moreno",
      title: "Rep.",
      party,
      district: "1",
      position,
      brokeWithParty: false,
      committeeKind: null,
      tenureYears: null,
      termYears: null,
      unity: null,
    }) as unknown as Seat;

  it.each([
    ["Democratic", "dem"],
    ["Republican", "rep"],
    ["Independent", "ind"],
  ])("a %s Nay is var(--%s-pale)", (party, k) => {
    expect(groupOf(seat(party, "nay"), "party_vote").fill).toBe(`var(--${k}-pale)`);
    expect(groupOf(seat(party, "paired_nay"), "party_vote").fill).toBe(`var(--${k}-pale)`);
    expect(groupOf(seat(party, "aye"), "party_vote").fill).toBe(`var(--${k})`);
  });

  it("carries the token to the district map's shading", () => {
    const s: VoteMapSeat = { personId: null, name: "B. Lee", title: "Rep.", party: "Republican", position: "nay", district: "3", unit: "d3", unitName: "District 3" };
    expect(shadeUnits([s], "party_vote")[0]!.fills).toEqual(["var(--rep-pale)"]);
  });

  it("defines each pale token in light and both dark blocks", () => {
    const raw = siteCss();
    for (const k of ["dem", "rep", "ind"]) expect(raw.match(new RegExp(`--${k}-pale: #`, "g"))?.length).toBe(3);
  });
});
