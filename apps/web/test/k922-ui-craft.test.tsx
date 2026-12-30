// K-922 (decision 0823): the workspace bill table's stage pips stay inside their column and its title
// keeps a readable width, the account bar never squeezes the workspace's name, and Follow, whose
// menu is a <div>, never sits in a <p>, which broke hydration for signed-in readers.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { stagesFor } from "@/lib/stages";
import { declsFor } from "./k434-css";

const WEB = join(__dirname, "..");
const px = (v: string | undefined) => Number(/^(\d+)px$/.exec(v ?? "")?.[1] ?? Number.NaN);
const TABLE = ".ws-area .t.bill-table";
const at = (selector: string, prop: string, width = 1280) => declsFor(selector, { width }).get(prop);

describe("the workspace bill table", () => {
  it("fits every pip inside the Stage column, clear of the sponsor", () => {
    const n = stagesFor(null, false).length;
    const pips = n * px(at(`${TABLE} .pip`, "width")) + (n - 1) * px(at(`${TABLE} .pips`, "gap"));
    // Each cell keeps 14 px on its right.
    expect(pips).toBeLessThanOrEqual(px(at(`${TABLE} .col-stage`, "width")) - 14);
  });

  it("grows its least width by each optional column, so the title never pays for them", () => {
    const min = at(TABLE, "min-width") ?? "";
    const base = Number(/calc\((\d+)px/.exec(min)?.[1]);
    const fixed = ["bill", "stage", "action", "position"].reduce((sum, c) => sum + px(at(`${TABLE} .col-${c}`, "width")), 0);
    expect(base - fixed).toBeGreaterThanOrEqual(130);
    for (const width of [1280, 800]) {
      for (const c of ["pick", "owner", "client", "remove"]) {
        expect(min).toContain(`var(--w-${c}, 0px)`);
        expect(at(`${TABLE}:has(.col-${c})`, `--w-${c}`, width), `${c} at ${width}`).toBe(at(`${TABLE} .col-${c}`, "width", width));
      }
    }
  });
});

describe("the account bar", () => {
  it("shows the workspace's name at 96 px or more, or not at all", () => {
    for (const width of [1280, 1000, 901]) expect(px(at(".ws-bar-crumb", "min-width", width)), String(width)).toBe(96);
    for (const width of [900, 700]) expect(at(".ws-bar-crumb", "display", width), String(width)).toBe("none");
  });

  it("drops the links before they run under Search", () => {
    expect(at(".ws-bar > .ws-bar-links", "display", 801)).not.toBe("none");
    expect(at(".ws-bar > .ws-bar-links", "display", 800)).toBe("none");
    expect(at(".ws-bar > .ws-bar-brand", "margin-right", 800)).toBe("auto");
  });
});

function sources(dir: string): string[] {
  return readdirSync(join(WEB, dir)).flatMap((f) => {
    const p = join(dir, f);
    return statSync(join(WEB, p)).isDirectory() ? sources(p) : p.endsWith(".tsx") ? [p] : [];
  });
}

it("never puts a Track or Follow button inside a paragraph", () => {
  for (const file of [...sources("app"), ...sources("components")]) {
    for (const [p] of readFileSync(join(WEB, file), "utf8").matchAll(/<p[\s>][\s\S]*?<\/p>/g)) {
      expect(/<(?:Follow|Track|Pick)Button\b/.test(p), file).toBe(false);
    }
  }
});
