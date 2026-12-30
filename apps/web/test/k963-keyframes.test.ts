// K-963: the public nav menus lost their motion when `drop` and `drop-out` moved to a stylesheet
// that only the workspace loads. A missing keyframe also leaves lib/menuExit.ts's fading copy at
// full opacity over the next menu. An animation used by a stylesheet every page loads must be
// defined in one that every page loads.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

const app = join(__dirname, "../app");
const strip = (css: string) => css.replace(/\/\*[\s\S]*?\*\//g, "");
const sheets = (layout: string) =>
  [...readFileSync(join(app, layout), "utf8").matchAll(/import\s+"([^"]+\.css)"/g)].map((m) =>
    strip(readFileSync(join(app, layout, "..", m[1]!), "utf8")),
  );
const defined = (css: string) => new Set([...css.matchAll(/@keyframes\s+([\w-]+)/g)].map((m) => m[1]!));

it("defines every shared animation in a stylesheet that every page loads", () => {
  const css = sheets("layout.tsx").join("\n");
  const names = defined(css);
  const used = [...css.matchAll(/animation(?:-name)?:\s*([^;}]+)/g)].flatMap((m) =>
    m[1]!.split(/,(?![^(]*\))/).map((part) => part.trim().split(/\s+/)[0]!),
  );
  const missing = [...new Set(used)].filter((n) => /^[a-z][\w-]*$/.test(n) && n !== "none" && n !== "inherit" && !names.has(n));
  expect(used).toContain("drop");
  expect(missing).toEqual([]);
});
