// K-377 (decision 0447): the stylesheet is globals.css (tokens and base rules) and one file per area, imported
// by the root layout right after globals.css in the old file's order, with the utilities last so they still
// win. The move itself was checked statement by statement when it was made (the K-377 pull request quotes
// the script's output); this keeps the structure it set up.
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { stylesheetFiles, workspaceStylesheetFiles } from "./k377-css";

const APP = join(__dirname, "..", "app");
// reveal.css (K-476) holds only the skeleton cross-fade; it sits before the utilities, which stay last.
// bill-page.css (K-597) holds the bill and vote page parts, right after the bill lists;
// workspace-pages.css (K-600) holds the workspace's dashboard, clients, and settings pages.
// K-940 (decision 0841): workspace.css and workspace-pages.css load from the workspace and account
// layouts, so a public page does not carry them. The alert bell and the new-since bar, which a public
// page can reach, moved to the end of bill-page.css, which loads where workspace.css used to.
// themed.css (K-964, decision 0863) holds the site's own native controls, tooltip and field errors,
// after the area files and before the utilities, which stay last.
const ROOT_AREAS = ["people", "votes", "bills", "bill-page", "controls", "home", "dashboards", "reveal", "themed", "utilities"];
const WORKSPACE_AREAS = ["workspace", "workspace-pages"];
const AREAS = ROOT_AREAS;

describe("K-377 stylesheet split", () => {
  it("imports globals.css, then each area file, utilities last", () => {
    expect(stylesheetFiles()).toEqual(["globals.css", ...AREAS.map((a) => `styles/${a}.css`)]);
    expect(workspaceStylesheetFiles()).toEqual(WORKSPACE_AREAS.map((a) => `styles/${a}.css`));
    const layout = readFileSync(join(APP, "layout.tsx"), "utf8");
    const imports = [...layout.matchAll(/^import .*$/gm)].map((m) => m[0]);
    const first = imports.findIndex((l) => l.includes(".css"));
    expect(imports.slice(first, first + 1 + AREAS.length).every((l) => l.endsWith('.css";'))).toBe(true);
  });

  it("imports every file in app/styles", () => {
    const files = readdirSync(join(APP, "styles")).filter((f) => f.endsWith(".css")).sort();
    expect(files).toEqual([...AREAS, ...WORKSPACE_AREAS].map((a) => `${a}.css`).sort());
  });

  it("defines the color and type tokens only in globals.css", () => {
    for (const a of [...AREAS, ...WORKSPACE_AREAS]) {
      const css = readFileSync(join(APP, "styles", `${a}.css`), "utf8");
      expect(css, a).not.toMatch(/^\s*--(bg|surface|raised|sunk|ink|muted|navy|hl|dem|rep|ind|amber|text-[\w-]+):/m);
    }
  });
});
