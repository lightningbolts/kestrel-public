// K-765: the two new tiny modules may sit in a first load, but the drawer, its view, the turn
// client, the sandbox, and the saved-chat code may not. This walks the static imports of the search
// dialog, the header capsule, and the bills page, as k737-first-load walks the capsule.
import { existsSync, readFileSync } from "node:fs";
import { dirname, extname, join, relative, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const WEB = join(__dirname, "..");
const EXTENSIONS = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"];

function resolveImport(from: string, specifier: string): string | null {
  let base: string;
  if (specifier.startsWith(".")) base = resolve(dirname(from), specifier);
  else if (specifier.startsWith("@/")) base = join(WEB, specifier.slice(2));
  else return null;
  for (const candidate of [base, ...EXTENSIONS.map((ext) => `${base}${ext}`)]) {
    if (EXTENSIONS.includes(extname(candidate)) && existsSync(candidate)) return candidate;
  }
  for (const ext of EXTENSIONS) {
    const index = join(base, `index${ext}`);
    if (existsSync(index)) return index;
  }
  return null;
}

function staticTargets(file: string): string[] {
  const source = readFileSync(file, "utf8");
  const pattern = /(?:^|\n)\s*(?:import|export)\s+(?:type\s+)?(?:[^"'();]*?\s+from\s+)?["']([^"']+)["']/g;
  const out: string[] = [];
  for (const match of source.matchAll(pattern)) {
    const target = match[1] ? resolveImport(file, match[1]) : null;
    if (target) out.push(target);
  }
  return out;
}

function reachable(roots: string[]): Set<string> {
  const seen = new Set<string>();
  const visit = (file: string) => {
    if (seen.has(file)) return;
    seen.add(file);
    for (const target of staticTargets(file)) visit(target);
  };
  for (const root of roots) visit(root);
  return seen;
}

const roots = [
  join(WEB, "components/assistant/HeaderCapsule.tsx"),
  join(WEB, "components/SearchDialog.tsx"),
  join(WEB, "app/(public)/bills/(index)/page.tsx"),
];
const firstLoad = [...reachable(roots)].map((file) => relative(WEB, file));
const lazy = [
  "components/assistant/Drawer.tsx",
  "components/assistant/DrawerView.tsx",
  "lib/assistant/client/turn.ts",
  "lib/assistant/client/conversation.ts",
];

describe("Ask from search adds no drawer to the first load", () => {
  it("does not reach the drawer, its view, the turn client, or the sandbox", () => {
    for (const file of lazy) expect(firstLoad).not.toContain(file);
    expect(firstLoad.some((file) => file.startsWith("lib/assistant/sandbox"))).toBe(false);
    expect(firstLoad.some((file) => file.includes("history"))).toBe(false);
  });

  it("keeps the tiny modules tiny: open.ts and header-copy.ts import nothing, askable.ts only the bill parser", () => {
    const nothing = /(?:^|\n)\s*(?:import|export)\s+(?:type\s+)?(?:[^"'();]*?\s+from\s+)?["']/;
    for (const file of ["lib/assistant/open.ts", "lib/assistant/header-copy.ts"]) {
      expect(readFileSync(join(WEB, file), "utf8")).not.toMatch(nothing);
    }
    const askable = readFileSync(join(WEB, "lib/assistant/askable.ts"), "utf8");
    const specifiers = [...askable.matchAll(/from\s+["']([^"']+)["']/g)].map((m) => m[1]);
    expect(specifiers).toEqual(["@/lib/search"]);
  });
});
