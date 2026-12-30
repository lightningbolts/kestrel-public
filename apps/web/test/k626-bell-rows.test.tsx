// K-626 (decision 0650): the alert bell's rows stay inside the panel, and an alert newer than the
// last open carries the site's small yellow dot, never a filled yellow card. On 2026-12-07 the owner
// saw rows cut off at the panel's right edge, and the list scrolled sideways into empty yellow blocks.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { BellBody } from "@/components/AlertBell";
import type { InboxEntry } from "@/lib/inboxCache";

const css = (f: string) => readFileSync(join(__dirname, "..", "app", f), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const all = () => ["globals.css", "styles/controls.css", "styles/workspace.css", "styles/workspace-pages.css"].map(css).join("\n");

function entry(at: string): InboxEntry {
  return {
    items: [
      {
        id: "1",
        slug: "acme",
        workspace: "Acme",
        billId: "b1",
        identifier: "S 5075",
        title: "Human trafficking and child abuse-amend statutes and concerning a much longer title than fits",
        text: "Introduced",
        on: "2026-12-07",
        at,
        read: false,
      },
    ],
    unread: 1,
    at: Date.now(),
  };
}

const body = (lastOpen: number, at = "2026-12-07T12:00:00Z") =>
  renderToStaticMarkup(
    <BellBody entry={entry(at)} failed={false} lastOpen={lastOpen} onRetry={() => undefined} onFollow={() => undefined} />,
  );

describe("the bell's rows fit the panel (K-626)", () => {
  it("the list's one column may shrink below its longest line", () => {
    expect(all()).toMatch(/\.bell-list \{[^}]*grid-template-columns:\s*minmax\(0, 1fr\)/);
    expect(all()).toMatch(/\.bell-list li \{[^}]*min-width:\s*0/);
  });

  it("the panel's list never scrolls sideways", () => {
    expect(all()).toMatch(/\.bell-scroll \{[^}]*overflow-x:\s*hidden/);
  });

  it("no rule fills a bell row with the highlight yellow", () => {
    for (const m of all().matchAll(/([^{}]*\.bell-list[^{}]*)\{([^{}]*)\}/g)) {
      expect(m[2], m[1]).not.toMatch(/var\(--hl\)/);
    }
  });
});

describe("the new mark is a dot (K-626)", () => {
  it("an alert newer than the last open gets the yellow dot and a spoken 'New'", () => {
    const html = body(Date.parse("2026-12-06T00:00:00Z"));
    expect(html).toContain('class="dot"');
    expect(html).toContain("New. ");
  });

  it("an alert older than the last open gets none", () => {
    expect(body(Date.parse("2026-12-08T00:00:00Z"))).not.toContain('class="dot"');
  });

  it("a first open, with no earlier open to compare, marks nothing", () => {
    expect(body(0)).not.toContain('class="dot"');
  });
});
