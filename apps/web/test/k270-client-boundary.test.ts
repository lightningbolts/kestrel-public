// K-270: a server module must never import a plain value (a constant or a helper function) from a
// "use client" module. React Server Components hand the server a client reference in its place, so
// `DISTRICT_MAP_MODES.map(...)` threw "map is not a function" and the workspace Dashboard failed for
// every user (2026-11-29). Components (PascalCase names) and types cross the boundary as intended;
// anything else belongs in a plain module under lib/ that both sides import.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SKIP = new Set(["node_modules", ".next", ".open-next"]);

function walk(dir: string, out: string[]): void {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (SKIP.has(e.name)) continue;
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, out);
    else if (/\.(tsx?|jsx?)$/.test(e.name) && !/\.test\./.test(e.name)) out.push(p);
  }
}

/** "use client" as the module's first statement, after any comments. */
function isClientModule(src: string): boolean {
  return /^\s*(?:\/\/[^\n]*\n\s*|\/\*[\s\S]*?\*\/\s*)*["']use client["']/.test(src);
}

/** The value names a module imports or re-exports by name from `spec`, types left out. */
function valueImports(src: string): { spec: string; names: string[] }[] {
  const out: { spec: string; names: string[] }[] = [];
  const re = /(?:import|export)\s+(type\s+)?\{([^}]*)\}\s+from\s+["']([^"']+)["']/g;
  for (const m of src.matchAll(re)) {
    if (m[1] || m[2] === undefined || m[3] === undefined) continue;
    const names = m[2]
      .split(",")
      .map((x) => x.trim())
      .filter((x) => x && !x.startsWith("type "))
      .map((x) => (x.split(/\s+as\s+/)[0] ?? x).trim());
    out.push({ spec: m[3], names });
  }
  return out;
}

/** A component (PascalCase, not ALL_CAPS) crosses the boundary as a client reference by design. */
function isComponentName(name: string): boolean {
  return /^[A-Z]/.test(name) && !/^[A-Z0-9_]+$/.test(name);
}

function violations(): string[] {
  const files: string[] = [];
  for (const d of ["app", "components", "lib"]) walk(path.join(ROOT, d), files);
  const src = new Map(files.map((f) => [f, fs.readFileSync(f, "utf8")]));
  const resolve = (from: string, spec: string): string | null => {
    const base = spec.startsWith("@/")
      ? path.join(ROOT, spec.slice(2))
      : spec.startsWith(".")
        ? path.resolve(path.dirname(from), spec)
        : null;
    if (!base) return null;
    for (const c of [base, `${base}.ts`, `${base}.tsx`, `${base}/index.ts`, `${base}/index.tsx`]) {
      if (src.has(c)) return c;
    }
    return null;
  };
  const out: string[] = [];
  for (const [file, text] of src) {
    if (isClientModule(text)) continue;
    for (const { spec, names } of valueImports(text)) {
      const target = resolve(file, spec);
      if (!target || !isClientModule(src.get(target) ?? "")) continue;
      const bad = names.filter((n) => !isComponentName(n));
      if (bad.length) out.push(`${path.relative(ROOT, file)} imports ${bad.join(", ")} from ${path.relative(ROOT, target)}`);
    }
  }
  return out.sort();
}

describe("K-270 client boundary", () => {
  it("no server module imports a non-component value from a use client module", () => {
    expect(violations()).toEqual([]);
  });

  it("recognizes the directive after a header comment", () => {
    expect(isClientModule('// header\n// more\n"use client";\nexport const A = 1;')).toBe(true);
    expect(isClientModule('/* a */\n"use client";')).toBe(true);
    expect(isClientModule('import x from "y";\n"use client";')).toBe(false);
  });

  it("flags constants and helpers but not components or types", () => {
    const imp = valueImports(
      'import { DISTRICT_MAP_MODES, WorkspaceDistrictMap, positionLabel, type DistrictMapDistrict } from "@/components/map/WorkspaceDistrictMap";',
    )[0];
    expect(imp?.names.filter((n) => !isComponentName(n))).toEqual(["DISTRICT_MAP_MODES", "positionLabel"]);
    expect(valueImports('import type { A } from "./a";')).toEqual([]);
  });
});
