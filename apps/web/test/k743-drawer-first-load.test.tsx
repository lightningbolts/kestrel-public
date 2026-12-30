// K-743: saved chat code stays in the lazy drawer chunk. AskButton, HeaderCapsule, and DrawerShell
// gain nothing, so no route's first load carries the history client, the list, or ChatsList.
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

/** Static imports and re-exports only; a dynamic `import()` is the lazy boundary this test allows. */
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
  join(WEB, "components/assistant/DrawerShell.tsx"),
]);

const saved = [
  join(WEB, "lib/assistant/client/history.ts"),
  join(WEB, "lib/assistant/client/chats.ts"),
  join(WEB, "components/assistant/ChatsList.tsx"),
];

describe("saved chat code stays in the lazy drawer chunk", () => {
  it("is not reachable from AskButton, HeaderCapsule, or DrawerShell", () => {
    const files = [...firstLoad].map((file) => relative(WEB, file));
    for (const file of saved) expect(files).not.toContain(relative(WEB, file));
  });

  it("is loaded by the drawer itself, inside the lazy chunk", () => {
    const drawer = readFileSync(join(WEB, "components/assistant/Drawer.tsx"), "utf8");
    expect(drawer).toContain('@/lib/assistant/client/history');
    expect(drawer).not.toContain('@/lib/assistant/history"');
  });

  it("keeps the history client free of server modules", () => {
    for (const file of saved) {
      const source = readFileSync(file, "utf8");
      expect(source).not.toMatch(/from\s+["']pg["']/);
      expect(source).not.toMatch(/from\s+["']next\/server["']/);
      expect(source).not.toMatch(/from\s+["']@\/lib\/db["']/);
    }
  });
});
