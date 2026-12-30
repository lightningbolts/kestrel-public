// K-766: the on-device loop stays behind `await import()` in the drawer. No first-load or drawer
// component may reach `lib/assistant/onDevice/` through a static import; an `import type` is only a
// type and is ignored. The module-load counter itself is in k766-drawer.test.tsx.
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

/** Static value imports and re-exports; `import type` and `export type` carry no runtime import. */
function staticTargets(file: string): string[] {
  const source = readFileSync(file, "utf8");
  const pattern = /(?:^|\n)\s*(?:import|export)\s+(?!type\b)(?:[^"'();]*?\s+from\s+)?["']([^"']+)["']/g;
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

const components = ["Drawer", "DrawerView", "HeaderCapsule", "AskButton", "DrawerShell"].map((name) =>
  join(WEB, `components/assistant/${name}.tsx`),
);
const onDevice = join(WEB, "lib/assistant/onDevice");
const runner = join(WEB, "lib/assistant/client/run.ts");

describe("the on-device loop is a lazy import", () => {
  it("is not reachable from the drawer, its view, or the first-load pieces", () => {
    const files = [...reachable(components)];
    expect(files.map((file) => relative(WEB, file)).filter((file) => file.startsWith("lib/assistant/onDevice/"))).toEqual(
      [],
    );
    expect(files.some((file) => file.startsWith(onDevice))).toBe(false);
  });

  it("is loaded by the drawer with await import(), never a static import", () => {
    const source = readFileSync(runner, "utf8");
    expect(source).toContain('await import("@/lib/assistant/onDevice")');
    expect(source).not.toMatch(/^\s*import\s+(?!type\b).*from\s+["']@\/lib\/assistant\/onDevice["']/m);
    expect(source).not.toMatch(/\bexport\s+(?!type\b).*from\s+["']@\/lib\/assistant\/onDevice["']/m);
  });

  it("keeps the small outcome helper free of a runtime loop import", () => {
    const helper = readFileSync(join(WEB, "lib/assistant/client/onDeviceView.ts"), "utf8");
    expect(helper).toMatch(/import type \{[^}]*\} from "@\/lib\/assistant\/onDevice";/);
    expect(helper).not.toMatch(/^\s*import\s+(?!type\b).*from\s+["']@\/lib\/assistant\/onDevice["']/m);
  });
});
