// K-940 item 9 (decision 0841): workspace.css and workspace-pages.css load from the workspace and
// account layouts, not the root layout, so a public page does not carry them. Nothing a public page
// uses may live only in those two files. The check walks the import graph from the root layout and
// every route group that does not load them, and fails on any class name used there that only the
// two stylesheets define. (The measured size is in docs/decisions/0841-finish-product-plan.md.)
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, normalize } from "node:path";
import { describe, expect, it } from "vitest";

const ROOT = join(__dirname, "..");
const read = (p: string) => readFileSync(join(ROOT, p), "utf8");

function classesOf(css: string): Set<string> {
  const out = new Set<string>();
  const plain = css.replace(/\/\*[\s\S]*?\*\//g, "");
  for (const m of plain.matchAll(/([^{}]+)\{/g)) {
    const sel = m[1]!.trim();
    if (sel.startsWith("@")) continue;
    for (const c of sel.matchAll(/\.([A-Za-z_][\w-]*)/g)) out.add(c[1]!);
  }
  return out;
}

const WS_FILES = ["app/styles/workspace.css", "app/styles/workspace-pages.css"];
const OTHER_FILES = [
  "app/globals.css",
  ...["people", "votes", "bills", "bill-page", "controls", "home", "dashboards", "reveal", "utilities"].map((n) => `app/styles/${n}.css`),
];
const wsOnly = (() => {
  const ws = new Set(WS_FILES.flatMap((f) => [...classesOf(read(f))]));
  const other = new Set(OTHER_FILES.flatMap((f) => [...classesOf(read(f))]));
  return [...ws].filter((c) => !other.has(c));
})();

function resolve(spec: string, from: string): string | null {
  const base = spec.startsWith("@/") ? join(ROOT, spec.slice(2)) : spec.startsWith(".") ? normalize(join(dirname(from), spec)) : null;
  if (!base) return null;
  for (const ext of ["", ".ts", ".tsx", "/index.ts", "/index.tsx"]) {
    const p = base + ext;
    if (existsSync(p) && statSync(p).isFile()) return p;
  }
  return null;
}
function reach(starts: string[]): Set<string> {
  const seen = new Set<string>();
  const stack = [...starts];
  while (stack.length) {
    const f = stack.pop()!;
    if (seen.has(f) || !/\.tsx?$/.test(f)) continue;
    seen.add(f);
    for (const m of readFileSync(f, "utf8").matchAll(/(?:from|import)\s*\(?\s*["']([^"']+)["']/g)) {
      const p = resolve(m[1]!, f);
      if (p) stack.push(p);
    }
  }
  return seen;
}
function files(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) out.push(...files(full));
    else if (/\.tsx?$/.test(name)) out.push(full);
  }
  return out;
}

/** The route groups whose pages load neither workspace stylesheet. */
const GROUPS = ["(public)", "sign-in", "sign-up", "invite", "unsubscribe", "health", "embed", "oauth", "mcp"];

/**
 * Classes the walk reaches only through a component that draws them inside the workspace frame:
 * the page skeleton's workspace shapes (drawn on /w pages, by the workspace's own PageLoading),
 * and the workspace frame itself. Each was read: none renders on a page without that frame.
 */
const WORKSPACE_ONLY_COMPONENTS: Record<string, string> = {
  "folder-tools": "components/PageSkeleton.tsx draws it for the workspace skeleton only",
  tool: "same skeleton, inside .folder-tools",
  "tree-close": "components/WorkspaceFrame.tsx, the workspace's left column",
  // Generic word: styled only as `.tree .item`, and .tree exists only in the workspace frame.
  item: "styled only under .tree (workspace frame)",
};

function usedIn(file: string, cls: string): boolean {
  const src = readFileSync(file, "utf8");
  const word = new RegExp(`(?<![\\w-])${cls.replace(/-/g, "\\-")}(?![\\w-])`);
  for (const m of src.matchAll(/class(?:Name)?\s*=\s*(?:\{?[`"']([^`"']*)[`"']|\{[^}]*\})/g)) {
    if (word.test(m[0])) return true;
  }
  return false;
}

describe("the workspace stylesheets", () => {
  it("load from the workspace, account, and assistant layouts and not the root layout", () => {
    const root = read("app/layout.tsx");
    for (const f of ["workspace.css", "workspace-pages.css"]) expect(root).not.toMatch(new RegExp(`import\\s+["'][^"']*${f}["']`));
    expect(root).toMatch(/import\s+["']\.\/styles\/bill-page\.css["']/);
    for (const layout of ["app/w/layout.tsx", "app/account/layout.tsx", "app/assistant/layout.tsx"]) {
      expect(read(layout), layout).toContain('import "@/app/styles/workspace.css"');
      expect(read(layout), layout).toContain('import "@/app/styles/workspace-pages.css"');
    }
  });

  it("loads them for /w itself, not only its /w/[ws] children, so the workspace picker keeps its bar and spacing", () => {
    // app/w/page.tsx is the workspace picker, wrapped by app/w/layout.tsx. Its account bar and
    // ws-area live only in workspace.css, so a missing import there leaves it unstyled.
    expect(existsSync(join(ROOT, "app/w/layout.tsx"))).toBe(true);
    expect(existsSync(join(ROOT, "app/w/page.tsx"))).toBe(true);
    const layout = read("app/w/layout.tsx");
    expect(layout).toContain('import "@/app/styles/workspace.css"');
    expect(layout).toContain('import "@/app/styles/workspace-pages.css"');
    const picker = reach([join(ROOT, "app/w/page.tsx")]);
    expect(picker.size).toBeGreaterThan(1);
    const css = read("app/styles/workspace.css");
    for (const cls of ["ws-area", "ws-bar-brand", "ws-bar"]) expect(css, cls).toContain(`.${cls}`);
    // The workspace children layout no longer carries its own copy of the imports (they would replay).
    expect(read("app/w/[ws]/layout.tsx")).not.toContain('import "@/app/styles/workspace.css"');
  });

  it("keep no rule a public page can reach: the bell, its dot, and the new-since bar moved to the end of bill-page.css", () => {
    const shared = read("app/styles/bill-page.css");
    for (const sel of [".bell-panel", ".bell-list a", ".bell-foot", ".dot.invite", ".seen-bar", ".new-line"]) expect(shared).toContain(sel);
    for (const f of WS_FILES) expect(read(f)).not.toMatch(/^\.(bell[\w-]*|dot|seen-bar|new-line)\b/m);
  });

  it("define no class that a page outside them uses", () => {
    expect(wsOnly.length).toBeGreaterThan(100);
    const starts = [join(ROOT, "app/layout.tsx"), ...GROUPS.flatMap((g) => (existsSync(join(ROOT, "app", g)) ? files(join(ROOT, "app", g)) : []))];
    const reached = [...reach(starts)].filter((f) => !f.startsWith(join(ROOT, "app", "w") + "/"));
    const lost: string[] = [];
    for (const cls of wsOnly) {
      if (cls in WORKSPACE_ONLY_COMPONENTS) continue;
      for (const f of reached) if (usedIn(f, cls)) lost.push(`${cls} in ${f.slice(ROOT.length + 1)}`);
    }
    expect(lost).toEqual([]);
  });

  it("explain each class that is allowed through, and the explanation still holds", () => {
    for (const cls of Object.keys(WORKSPACE_ONLY_COMPONENTS)) expect(wsOnly).toContain(cls);
    expect(read("components/WorkspaceFrame.tsx")).toContain("tree-close");
    // `.item` is styled only inside `.tree`.
    const css = WS_FILES.map(read).join("\n");
    const itemRules = [...css.matchAll(/([^{}]*\.item\b[^{}]*)\{/g)].map((m) => m[1]!.trim());
    expect(itemRules.length).toBeGreaterThan(0);
    for (const sel of itemRules) for (const part of sel.split(",")) if (/\.item\b/.test(part)) expect(part).toMatch(/\.tree\b/);
  });
});
