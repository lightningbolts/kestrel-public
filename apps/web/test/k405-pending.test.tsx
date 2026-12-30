// K-405 (decision 0463): while a filter change loads, the old list stays on screen, marked pending
// and dimmed, on the public bill list, the people directory, and a workspace folder.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

// Every transition is still running: the next page has not arrived.
vi.mock("react", async (importOriginal) => {
  const react = await importOriginal<typeof import("react")>();
  return { ...react, useTransition: () => [true, (fn: () => void) => fn()] as const };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }), useSearchParams: () => null }));

import { BillFilterPanel, type BillFilterMenus } from "@/components/BillFilters";
import { FolderToolbar } from "@/components/FolderToolbar";
import { getFormHref } from "@/components/NavArea";
import { PeopleFilterPanel } from "@/components/PeopleFilters";
import { parseBillFilters } from "@/lib/bill-filters";
import { folderQuery } from "@/lib/folderView";
import { siteCss } from "./k377-css";

const css = siteCss();

describe("the old list stays, marked pending", () => {
  it("on the bill list", () => {
    const menus: BillFilterMenus = {
      legislatures: [{ value: "wa", label: "Washington" }],
      chambers: [
        { kind: "lower", name: "House" },
        { kind: "upper", name: "Senate" },
      ],
      sessions: [],
      billTypes: [],
      subjects: [],
      sponsors: [],
    };
    const parsed = parseBillFilters({ state: "wa", chamber: "upper" });
    const html = renderToStaticMarkup(
      <BillFilterPanel filters={parsed.filters} typed={parsed.typed} errors={[]} menus={menus} sentence="Senate bills." clearHref="/bills?state=wa">
        <table className="t">
          <tbody>
            <tr>
              <td>SB 5001</td>
            </tr>
          </tbody>
        </table>
      </BillFilterPanel>,
    );
    expect(html).toMatch(/<section class="list-panel"[^>]*aria-busy="true"[^>]*>[\s\S]*SB 5001/);
    expect(html).toContain('<nav class="seg" aria-label="Chamber"><span class="seg-thumb" aria-hidden="true"></span>');
    expect(css).toContain('.list-panel[aria-busy="true"] { opacity: 0.55; }');
  });

  it("in the people directory", () => {
    const html = renderToStaticMarkup(
      <PeopleFilterPanel
        className="box filters"
        current={{ party: "rep" }}
        legislatures={[{ value: "wa", label: "Washington" }]}
        showChamber
        committees={[]}
        sorts={[{ value: "name", label: "Name" }]}
        sentence="3 sitting Republicans"
        clearHref="/people"
      >
        <p>Pat Doe</p>
      </PeopleFilterPanel>,
    );
    expect(html).toMatch(/<section id="directory" class="list-panel"[^>]*aria-busy="true"[^>]*>[\s\S]*Pat Doe/);
  });

  it("on a workspace folder: the toolbar marks itself pending, and its stylesheet dims the folder after it", () => {
    const html = renderToStaticMarkup(
      <FolderToolbar
        base="/w/acme/lists/x"
        query={folderQuery({}, "table")}
        defaultView="table"
        chambers={[
          { value: "", label: "All chambers" },
          { value: "upper", label: "Senate" },
        ]}
      />,
    );
    expect(html).toMatch(/^<div class="folder-tools" data-pending="">/);
    // The view switch carries the thumb too.
    expect(html).toContain('<nav class="seg" aria-label="View"><span class="seg-thumb" aria-hidden="true"></span>');
    expect(css).toContain(".folder-tools[data-pending] ~ :not(.toast) { opacity: 0.55; }");
    expect(css).toContain(".folder-tools ~ :not(.toast) { transition: opacity 120ms; }");
  });

  it("the toolbar's menus submit through the area, once, in a transition", () => {
    const src = readFileSync(join(__dirname, "..", "components/NavArea.tsx"), "utf8");
    expect(src).toMatch(/onSubmitCapture[\s\S]*e\.preventDefault\(\);\s*e\.stopPropagation\(\);\s*go\(getFormHref\(form, window\.location\.href\)\)/);
    expect(src).toContain("start(() => router.push(href, { scroll }))");
  });

  it("builds the address a GET form would load", () => {
    // A stand-in form: FormData reads the entries, the action names the path.
    const entries: [string, string][] = [
      ["view", "board"],
      ["chamber", "upper"],
      ["sort", "stage"],
    ];
    const g = globalThis as { FormData?: unknown };
    const real = g.FormData;
    g.FormData = class {
      constructor() {
        return entries[Symbol.iterator]() as unknown as object;
      }
    };
    try {
      const form = { getAttribute: (n: string) => (n === "action" ? "/w/acme/lists/x" : null) } as unknown as HTMLFormElement;
      expect(getFormHref(form, "https://kestrel.test/w/acme/lists/x?view=table")).toBe("/w/acme/lists/x?view=board&chamber=upper&sort=stage");
    } finally {
      g.FormData = real;
    }
  });
});
