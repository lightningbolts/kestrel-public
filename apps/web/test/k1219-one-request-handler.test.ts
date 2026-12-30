// K-1219 (decision 0987): Next's templates put a copy of the whole request handler in every page and
// route. The patch keeps one copy. It must stay word for word Next's own, so this compares it with the
// template the package still ships for CommonJS, which the patch leaves alone.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { describe, expect, it } from "vitest";

const dist = join(dirname(createRequire(import.meta.url).resolve("next/package.json")), "dist");
const read = (file: string) => readFileSync(join(dist, file), "utf8");
const lines = (text: string) => text.replace(/\n*\/\/# sourceMappingURL=.*\s*$/, "").trimEnd().split("\n");

const KINDS = [
  { template: "app-page", shared: "handleAppPage", values: ["routeModule", "entryBase", "tree", "pages", "GlobalError", "__next_app__", "handler"] },
  { template: "app-route", shared: "handleAppRoute", values: ["routeModule"] },
];

describe.each(KINDS)("the $template handler", ({ template, shared, values }) => {
  const own = read(`build/templates/${template}.js`);
  const kept = read(`server/route-modules/${template}-handler.js`);
  const used = read(`esm/build/templates/${template}.js`);

  it("is Next's own code, but for the values a page passes in", () => {
    const start = "async function handler(req, res, ctx) {\n";
    const next = own
      .slice(own.indexOf(start) + start.length)
      .replace("let srcPage = 'VAR_DEFINITION_PAGE';", "let { srcPage } = page;")
      .replace("..._entrybase,", "...entryBase,")
      .replace("_VAR_MODULE_GLOBAL_ERROR.default", "GlobalError");
    const ours = `async function ${shared}(req, res, ctx, page) {\n    const { ${values.join(", ")} } = page;\n`;
    expect(own.split(start)).toHaveLength(2);
    expect(kept.split(ours)).toHaveLength(2);
    expect(lines(kept.slice(kept.indexOf(ours) + ours.length))).toEqual(lines(next));
  });

  it("loads every module it uses from the place Next loads it", () => {
    const body = kept.slice(kept.indexOf(`async function ${shared}`));
    const loads = (text: string) =>
      new Map([...text.matchAll(/^const (_\w+) = (.*require\("[^"]+"\).*);$/gm)].map((m) => [m[1]!, m[2]!]));
    const [theirs, mine] = [loads(own), loads(kept)];
    for (const name of new Set(body.match(/(?<![\w.])_[a-z]+\d?(?=\.)/g))) {
      if (theirs.has(name)) expect(mine.get(name), name).toBe(theirs.get(name));
    }
    for (const [name, load] of mine) expect(theirs.get(name), name).toBe(load);
  });

  it("is called by the template, which holds no copy", () => {
    expect(used).toContain(`return ${shared}(req, res, ctx, {`);
    expect(used).toContain("srcPage: 'VAR_DEFINITION_PAGE',");
    for (const value of values) expect(used).toMatch(new RegExp(`^ {8}${value},?$`, "m"));
    expect(used).not.toContain("routeModule.prepare(");
  });
});
