// A loading.tsx boundary lets Next.js flush headers before the page finishes, so a page under it that
// later calls notFound() answers HTTP 200, not 404 (decision 0034). Skeletons go only on routes
// whose whole subtree never calls notFound() or redirect().
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { describe, expect, it } from "vitest";

const APP = join(__dirname, "..", "app");

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

const files = walk(APP);
const boundaries = files.filter((f) => /[/\\]loading\.tsx$/.test(f));

describe("loading boundaries", () => {
  // K-909: even a parent boundary can replace a tall page during a view switch.
  // Only these subtrees have no switches, in their own files or in the components they import
  // from @/components (one level deep).
  it("keeps workspace view switches outside streamed skeletons", () => {
    const workspace = join(APP, "w");
    const allowed = ["drafts/(index)", "reports/(index)", "settings"].map((dir) =>
      join(workspace, "[ws]", dir, "loading.tsx"),
    );
    const unexpected = boundaries.filter((f) => f.startsWith(workspace + sep) && !allowed.includes(f));
    expect(unexpected.map((f) => relative(APP, f))).toEqual([]);

    // Catch switches added to a previously safe subtree. The settings role menu
    // submits a write, so submitOnChange alone does not identify a view switch.
    const switchMarker =
      /data-keep-scroll|data-hold-nav|scroll=\{false\}|scroll:\s*false|<nav\b[^>]*className="(?:[^"]*\s)?(?:seg|pager)(?:\s[^"]*)?"|<(Pager|PagerLink|Segmented|FolderToolbar|FolderBody|BillFilters|BillTypeSwitch)\b/;
    const COMPONENTS = join(APP, "..", "components");
    // The file itself and the @/components files it imports.
    const withImports = (f: string): string[] => {
      const out = [f];
      for (const m of readFileSync(f, "utf8").matchAll(/from\s+["']@\/components\/([^"']+)["']/g)) {
        if (!m[1]) continue;
        const base = join(COMPONENTS, m[1]);
        for (const c of [`${base}.tsx`, join(base, "index.tsx")]) {
          if (files.includes(c) || (() => { try { return statSync(c).isFile(); } catch { return false; } })()) out.push(c);
        }
      }
      return out;
    };
    for (const boundary of allowed.filter((f) => boundaries.includes(f))) {
      const dir = join(boundary, "..") + sep;
      const scanned = [...new Set(files.filter((f) => f.startsWith(dir) && f.endsWith(".tsx")).flatMap(withImports))];
      const switches = scanned.filter((f) => switchMarker.test(readFileSync(f, "utf8")));
      expect(switches.map((f) => relative(join(APP, ".."), f))).toEqual([]);
    }
  });

  it("exist", () => {
    expect(boundaries.length).toBeGreaterThan(0);
  });

  it.each(boundaries.map((f) => relative(APP, f)))("%s covers no page that can 404 or redirect", (rel) => {
    const dir = join(APP, rel, "..");
    const late = files
      .filter((f) => f.startsWith(dir) && /[/\\](page|layout)\.tsx$/.test(f))
      .filter((f) => /\b(notFound|redirect|permanentRedirect)\s*\(/.test(readFileSync(f, "utf8")))
      .map((f) => relative(APP, f));
    expect(late).toEqual([]);
  });
});
