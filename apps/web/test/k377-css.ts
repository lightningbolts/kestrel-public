// The site's whole stylesheet as the browser gets it (K-377, decision 0447): app/globals.css, then
// each area file under app/styles, in the order app/layout.tsx imports them. Tests that look for a
// rule read this, so a rule moving between the files never breaks them.
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

const APP = join(__dirname, "..", "app");

/** The stylesheet paths, relative to app/, in layout.tsx's import order. */
export function stylesheetFiles(): string[] {
  const layout = readFileSync(join(APP, "layout.tsx"), "utf8");
  return [...layout.matchAll(/^import "\.\/((?:styles\/)?[\w-]+\.css)";$/gm)].map((m) => m[1] as string);
}

/**
 * The stylesheets the workspace and account layouts import on top of the root layout's (K-940,
 * decision 0841): workspace.css and workspace-pages.css no longer load on public pages.
 */
export function workspaceStylesheetFiles(): string[] {
  const out: string[] = [];
  for (const layout of ["w/[ws]/layout.tsx", "account/layout.tsx", "assistant/layout.tsx"]) {
    const file = join(APP, layout);
    if (!existsSync(file)) continue;
    for (const m of readFileSync(file, "utf8").matchAll(/^import "@\/app\/((?:styles\/)?[\w-]+\.css)";$/gm)) {
      if (!out.includes(m[1] as string)) out.push(m[1] as string);
    }
  }
  if (out.length === 0) {
    for (const f of ["styles/workspace.css", "styles/workspace-pages.css"]) {
      if (existsSync(join(APP, f))) out.push(f);
    }
  }
  return out;
}

/**
 * Every stylesheet a workspace page gets: the root layout's in import order, then the workspace
 * layout's. Tests that look for a rule read this, so a rule moving between files never breaks them.
 */
export function siteCss(): string {
  return [...stylesheetFiles(), ...workspaceStylesheetFiles()]
    .map((f) => readFileSync(join(APP, f), "utf8"))
    .join("\n");
}
