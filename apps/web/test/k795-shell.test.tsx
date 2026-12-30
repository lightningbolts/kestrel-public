// K-795: the first-open shell draws the dialog's new two-column frame, and the loaded dialog keeps
// its focus trap, Escape, focus return, scroll lock, closing animation, and first-open swap.
import { existsSync, readFileSync } from "node:fs";
import { dirname, extname, join, relative, resolve } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DrawerShell } from "@/components/assistant/DrawerShell";
import { ASK_HEADER_COPY } from "@/lib/assistant/header-copy";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const EXTENSIONS = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"];

function resolveImport(from: string, specifier: string): string | null {
  let base: string;
  if (specifier.startsWith(".")) base = resolve(dirname(from), specifier);
  else if (specifier.startsWith("@/")) base = join(WEB, specifier.slice(2));
  else return null;
  for (const candidate of [base, ...EXTENSIONS.map((ext) => `${base}${ext}`)]) {
    if (EXTENSIONS.includes(extname(candidate)) && existsSync(candidate)) return candidate;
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

function reachable(root: string): Set<string> {
  const seen = new Set<string>();
  const visit = (file: string) => {
    if (seen.has(file)) return;
    seen.add(file);
    for (const target of staticTargets(file)) visit(target);
  };
  visit(root);
  return seen;
}

describe("the first-open shell", () => {
  it("draws the new frame, header, sidebar, and skeletons", () => {
    const html = renderToStaticMarkup(<DrawerShell id="ask-kestrel-drawer" onClose={() => undefined} />);
    expect(html).toContain('class="ask-drawer"');
    expect(html).toContain('class="ask-dialog"');
    expect(html).toContain('class="ask-side"');
    expect(html).toContain('class="ask-main"');
    expect(html).toContain("ask-drawer-head");
    expect(html).toContain("sk ask-shell-line");
    expect(html).toContain("ask-shell-input");
    expect(html).toContain(ASK_HEADER_COPY.title);
    expect(html).toContain(`aria-label="${ASK_HEADER_COPY.close_label}"`);
    expect(html).toContain('aria-busy="true"');
  });

  it("imports nothing from the drawer chunk", () => {
    const files = [...reachable(join(WEB, "components/assistant/DrawerShell.tsx"))].map((file) => relative(WEB, file));
    expect(files).not.toContain(relative(WEB, join(WEB, "components/assistant/Drawer.tsx")));
    expect(files).not.toContain(relative(WEB, join(WEB, "lib/assistant/client/turn.ts")));
    expect(read("components/assistant/DrawerShell.tsx")).not.toContain('from "./Drawer"');
  });
});

describe("the loaded dialog", () => {
  const drawer = read("components/assistant/Drawer.tsx");

  it("keeps the native modal, focus trap, Escape, and focus return", () => {
    expect(drawer).toContain("useModal(onClose, !docked)");
    expect(drawer).toContain("trapFocus(items.length");
    expect(drawer).toContain('if (event.key !== "Tab"');
    expect(drawer).toContain("closeDialog(dialog.current, onClose)");
    expect(read("components/assistant/HeaderCapsule.tsx")).toContain("ask.current?.focus({ preventScroll: true })");
  });

  it("keeps the scroll lock and the 400 ms closing fallback", () => {
    expect(drawer).toContain('root.style.overflow = "hidden"');
    expect(drawer).toContain("window.scrollTo(left, top)");
    expect(read("components/useModal.ts")).toContain("EXIT_MS = 400");
  });

  it("takes its place after the shell without a second growth", () => {
    expect(drawer).toContain(`data-settled={settled ? "" : undefined}`);
    expect(read("components/assistant/HeaderCapsule.tsx")).toContain("settled={viaShell}");
  });
});
