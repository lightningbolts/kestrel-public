// K-377 (decision 0447): the redesign's color tokens, read out of app/globals.css. Every text color in use
// keeps 4.5 to 1 on every surface it can sit on, every mark that carries meaning keeps 3 to 1 on --surface,
// the two dark blocks agree, and the new-activity mark is the only yellow, in light, dark by the device
// setting, and dark by the switch.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { siteCss, stylesheetFiles } from "./k377-css";

const APP = join(__dirname, "..", "app");
const GLOBALS = readFileSync(join(APP, "globals.css"), "utf8");

/** The declarations inside the first block that opens right after `head`. */
function block(css: string, head: string): Record<string, string> {
  const at = css.indexOf(head);
  if (at < 0) throw new Error(`no block ${head}`);
  const open = css.indexOf("{", at + head.length - 1);
  const close = css.indexOf("}", open);
  const out: Record<string, string> = {};
  const body = css.slice(open + 1, close).replace(/\/\*[\s\S]*?\*\//g, "");
  for (const d of body.split(";")) {
    const i = d.indexOf(":");
    if (i > 0) out[d.slice(0, i).trim()] = d.slice(i + 1).trim();
  }
  return out;
}

const LIGHT = block(GLOBALS, ":root {");
const DARK_MEDIA = block(GLOBALS, ':root:not([data-theme="light"]) {');
const DARK_ATTR = block(GLOBALS, ':root[data-theme="dark"] {');
const THEMES: [string, Record<string, string>][] = [
  ["light", LIGHT],
  ["dark by media", { ...LIGHT, ...DARK_MEDIA }],
  ["dark by attribute", { ...LIGHT, ...DARK_ATTR }],
];

/** A token's color as #rrggbb, following var() references. */
function hex(tokens: Record<string, string>, name: string, depth = 0): string {
  const v = tokens[name];
  if (!v) throw new Error(`no token ${name}`);
  const ref = v.match(/^var\((--[\w-]+)\)$/);
  if (ref && depth < 5) return hex(tokens, ref[1] as string, depth + 1);
  const m = v.match(/^#([0-9a-f]{6})$/i);
  if (!m) throw new Error(`${name} is not a plain color: ${v}`);
  return (m[1] as string).toLowerCase();
}

function rgb(h: string): [number, number, number] {
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255) as [number, number, number];
}
function luminance(h: string): number {
  const [r, g, b] = rgb(h).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function ratio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

/** OKLCH chroma and hue of a color, for the yellow check. */
function oklch(h: string): { c: number; hue: number } {
  const [r, g, b] = rgb(h).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)) as [number, number, number];
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  const A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
  const B = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
  const hue = (Math.atan2(B, A) * 180) / Math.PI;
  return { c: Math.hypot(A, B), hue: hue < 0 ? hue + 360 : hue };
}

// Text colors: every token the stylesheets set as `color:`, plus the second ink the redesign adds.
const TEXT_IN_USE = [...new Set([...siteCss().matchAll(/(?:^|[\s;{])color:\s*var\((--[\w-]+)\)/g)].map((m) => m[1] as string))];
const PAGE_TEXT = TEXT_IN_USE.filter((t) => !["--bg", "--surface", "--raised"].includes(t));
// The surfaces text sits on: the page, panels, the white band, sunk rows, the segmented track, and a new mark.
const SURFACES = ["--bg", "--surface", "--raised", "--sunk", "--track", "--hl"];
// Text set in a page color on a filled control: the primary button (and its hover) and the toast.
const INVERSE: [string, string][] = [
  ["--bg", "--navy"],
  ["--bg", "--navy-hover"],
  ["--surface", "--navy"],
  ["--raised", "--navy"],
  ["--raised", "--navy-hover"],
  ["--surface", "--ink"],
  ["--bg", "--ink"],
];
// Marks that carry meaning on their own (party, position, the ordered scale's strong steps, a Yea seat).
// The pale steps (--s1 and --s2 in light, --pos-o1, --pos-n, --nv, --nay, the pale party fills) always
// sit next to a word, a legend, or an outline, as they did before K-377; the dark scale is held to 3 to
// 1 at every step by decision 0394 (test/k321-layout-fixes).
const MARKS = ["--navy", "--yea", "--dem", "--rep", "--ind", "--amber", "--s3", "--s4", "--pos-s3", "--pos-s2", "--pos-o2", "--pos-o3"];
const DARK_MARKS = [...MARKS, "--s1", "--s2", "--pos-s1", "--pos-o1"];

describe("K-377 tokens", () => {
  it("finds the text colors in use", () => {
    expect(PAGE_TEXT).toEqual(expect.arrayContaining(["--ink", "--muted", "--navy", "--dem-ink", "--rep-ink", "--ind-ink", "--amber-ink"]));
    expect(stylesheetFiles()[0]).toBe("globals.css");
  });

  for (const [theme, t] of THEMES) {
    it(`keeps every text color at 4.5 to 1 on every surface (${theme})`, () => {
      const fails: string[] = [];
      for (const fg of [...PAGE_TEXT, "--ink-2"])
        for (const bg of SURFACES) {
          const r = ratio(hex(t, fg), hex(t, bg));
          if (r < 4.5) fails.push(`${fg} on ${bg}: ${r.toFixed(2)}`);
        }
      for (const [fg, bg] of INVERSE) {
        const r = ratio(hex(t, fg), hex(t, bg));
        if (r < 4.5) fails.push(`${fg} on ${bg}: ${r.toFixed(2)}`);
      }
      expect(fails).toEqual([]);
    });

    it(`keeps every meaning mark at 3 to 1 on --surface (${theme})`, () => {
      const fails: string[] = [];
      for (const mark of theme === "light" ? MARKS : DARK_MARKS) {
        const r = ratio(hex(t, mark), hex(t, "--surface"));
        if (r < 3) fails.push(`${mark}: ${r.toFixed(2)}`);
      }
      expect(fails).toEqual([]);
    });

    it(`makes the new mark the only yellow (${theme})`, () => {
      const yellow = Object.keys(t).filter((name) => {
        if (!/^#[0-9a-f]{6}$/i.test(t[name] as string)) return false;
        const { c, hue } = oklch(hex(t, name));
        return c >= 0.04 && hue >= 75 && hue <= 115;
      });
      expect(yellow.sort()).toEqual(["--hl", "--hl-edge"]);
    });
  }

  it("holds the same values in both dark blocks", () => {
    expect(DARK_ATTR).toEqual(DARK_MEDIA);
  });

  it("uses the mockup's new mark, second ink, hover navy and track", () => {
    expect(hex(LIGHT, "--hl")).toBe("fff0a8");
    expect(hex(LIGHT, "--ink-2")).toBe("3a4556");
    expect(hex(LIGHT, "--navy-hover")).toBe("12263f");
    expect(hex(LIGHT, "--track")).toBe("e9e6e0");
    expect(hex(DARK_MEDIA, "--bg")).toBe("14181e");
    expect(hex(DARK_MEDIA, "--hl")).toBe("433710");
  });

  it("sets the browser bar to the page color in each theme", () => {
    const layout = readFileSync(join(APP, "layout.tsx"), "utf8");
    expect(layout).toContain(`color: "#${hex(LIGHT, "--bg")}"`);
    expect(layout).toContain(`color: "#${hex(DARK_MEDIA, "--bg")}"`);
  });
});
