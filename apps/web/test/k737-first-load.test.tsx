// K-737: the header's first-load pieces (AskButton and HeaderCapsule) never import the drawer or the
// sandbox statically. The drawer is an `import()` on the first click, and the sandbox an `import()`
// from the drawer, so no route's first load carries either.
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

/** Static imports and re-exports only; a dynamic `import()` is the lazy boundary these tests allow. */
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

const firstLoad = reachable([
  join(WEB, "components/assistant/AskButton.tsx"),
  join(WEB, "components/assistant/HeaderCapsule.tsx"),
]);
const drawer = join(WEB, "components/assistant/Drawer.tsx");
const sandbox = join(WEB, "lib/assistant/sandbox");
const turnClient = join(WEB, "lib/assistant/client/turn.ts");

describe("the drawer stays a lazy chunk", () => {
  it("is not reachable from AskButton or HeaderCapsule through static imports", () => {
    expect([...firstLoad].map((file) => relative(WEB, file))).not.toContain(relative(WEB, drawer));
    expect([...firstLoad].some((file) => file.startsWith(sandbox))).toBe(false);
    expect([...firstLoad].map((file) => relative(WEB, file))).not.toContain(relative(WEB, turnClient));
  });

  it("is loaded by HeaderCapsule with import(), never a static import", () => {
    const source = readFileSync(join(WEB, "components/assistant/HeaderCapsule.tsx"), "utf8");
    expect(source).toContain('import("./Drawer")');
    expect(source).not.toMatch(/\bfrom\s+["']\.\/Drawer["']/);
    expect(readFileSync(join(WEB, "components/assistant/AskButton.tsx"), "utf8")).not.toContain("Drawer");
  });

  it("loads the sandbox from the drawer with import(), never a static import", () => {
    const source = readFileSync(join(WEB, "lib/assistant/client/run.ts"), "utf8");
    expect(source).toContain('import("@/lib/assistant/sandbox/client")');
    expect(source).not.toMatch(/\bfrom\s+["']@\/lib\/assistant\/sandbox/);
    const turn = readFileSync(turnClient, "utf8");
    expect(turn).toContain('import("@/lib/assistant/sandbox/client")');
    expect(turn).not.toMatch(/\bfrom\s+["']@\/lib\/assistant\/sandbox/);
  });

  it("keeps QuickJS out of every route's first-load chunks when a build exists", () => {
    const manifestPath = join(WEB, ".next", "app-build-manifest.json");
    if (!existsSync(manifestPath)) return;
    const manifest = JSON.parse(readFileSync(manifestPath, "utf8")) as { pages?: Record<string, string[]> };
    const offenders: string[] = [];
    for (const [route, chunks] of Object.entries(manifest.pages ?? {})) {
      for (const chunk of chunks) {
        const path = join(WEB, ".next", chunk);
        if (existsSync(path) && /quickjs/i.test(readFileSync(path, "utf8"))) offenders.push(route);
      }
    }
    expect(offenders).toEqual([]);
  });
});
