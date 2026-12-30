// K-916 (plan T3, T4, T11; decision 0817): the folder's filter row, the table's owner column and
// row checkboxes, the bulk bar as a reader without scripts gets it, and the empty filter result.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }) }));
import type { Workspace } from "@/lib/db";
import type { BillRow } from "@/lib/data/bills";
import { BillTable } from "@/components/BillTable";
import { BulkBar, BulkRemoveConfirm, billCount, tickRange } from "@/components/BulkBar";
import { FolderBody } from "@/components/FolderBody";
import { FolderToolbar } from "@/components/FolderToolbar";
import { folderQuery, ownerOptions } from "@/lib/folderView";

const USER = "0190a4b2-0000-7000-8000-000000000001";
const editor = { slug: "acme", canEdit: true, role: "editor", userId: USER } as Workspace;
const row = (n: number, extra: Partial<BillRow> = {}): BillRow => ({
  itemId: `0190a4b2-0000-7000-8000-00000000010${n}`,
  watchlistId: "l1",
  billId: `b${n}`,
  identifier: `HB ${n}`,
  title: "Concerning ferries",
  jurisdictionId: "wa",
  abbr: "wa",
  chamberKind: "lower",
  chamberName: "House",
  timeZone: "America/Los_Angeles",
  stage: "in_committee",
  lastLive: null,
  lastActionOn: "2027-02-20",
  lastAction: "Third reading, passed.",
  sponsor: null,
  sponsorParty: null,
  sponsorDistrict: null,
  position: "monitor",
  reviewDue: false,
  positionSetAt: null,
  removalPositions: 0,
  priority: 2,
  clientName: null,
  assigneeName: null,
  addedAt: new Date("2027-01-12T12:00:00Z"),
  ...extra,
});
const noop = async () => ({ ok: true, message: "" });
const chambers = [
  { value: "", label: "All chambers" },
  { value: "lower", label: "House" },
  { value: "upper", label: "Senate" },
];

describe("the filter row", () => {
  const q = folderQuery({ view: "board", chamber: "upper", sort: "stage", q: "ferry", pos: "oppose", assignee: "me" }, "table");
  const html = renderToStaticMarkup(
    <FolderToolbar
      base="/w/acme/lists/x"
      query={q}
      defaultView="table"
      chambers={chambers}
      filters={{ owners: ownerOptions([{ userId: USER, name: "Pat Lee", email: "pat@example.test" }]), clients: [{ value: USER, label: "Acme Health" }] }}
    />,
  );

  it("is a GET form with a search, the four menus, and a Find button, so it works without scripts", () => {
    expect(html).toContain('role="search"');
    expect(html).toContain('aria-label="Filter bills"');
    expect(html).toMatch(/<input[^>]*name="q"[^>]*value="ferry"/);
    for (const name of ["pos", "assignee", "review", "client"]) expect(html).toContain(`name="${name}"`);
    expect(html).toContain(">Find</button>");
    for (const label of ["My bills", "Unassigned", "Pat Lee", "Review due", "Every client", "No position set"]) {
      expect(html).toContain(label);
    }
  });

  it("carries the view and menus through the filter form, and the filters through the menus and view links", () => {
    for (const [k, v] of [["view", "board"], ["chamber", "upper"], ["sort", "stage"], ["q", "ferry"], ["pos", "oppose"], ["assignee", "me"]]) {
      expect(html).toContain(`type="hidden" name="${k}" value="${v}"`);
    }
    expect(html).toContain('href="/w/acme/lists/x?view=timeline&amp;chamber=upper&amp;sort=stage&amp;q=ferry&amp;pos=oppose&amp;assignee=me"');
    // Clear filters keeps the view and menus.
    expect(html).toContain('href="/w/acme/lists/x?view=board&amp;chamber=upper&amp;sort=stage"');
    expect(html).toContain("Clear filters");
  });

  it("is left out where the page gives no filters, and hides Owner for a guest", () => {
    expect(renderToStaticMarkup(<FolderToolbar base="/w/acme" query={folderQuery({}, "activity")} defaultView="activity" chambers={chambers} />)).not.toContain('name="q"');
    const guest = renderToStaticMarkup(
      <FolderToolbar base="/w/acme" query={folderQuery({}, "table")} defaultView="table" chambers={chambers} filters={{ owners: null, clients: [] }} />,
    );
    expect(guest).toContain('name="q"');
    expect(guest).not.toContain('name="assignee"');
    expect(guest).not.toContain('name="client"');
  });

  it("keeps the search field and Find together, and adds no note in Activity, which applies them (K-927)", () => {
    const activity = renderToStaticMarkup(
      <FolderToolbar base="/w/acme" query={folderQuery({ pos: "support" }, "activity")} defaultView="activity" chambers={chambers} filters={{ owners: [], clients: [] }} />,
    );
    expect(activity).toMatch(/<div class="find-field"><input[^>]*name="q"[^>]*\/><button class="btn" type="submit">Find<\/button><\/div>/);
    expect(activity).not.toContain("apply to the Table");
    expect(activity).not.toContain('class="note"');
  });

  it("says so, with the way out, when a filter keeps no activity (K-927)", () => {
    const props = {
      ws: editor,
      query: folderQuery({ pos: "support" }, "activity"),
      rows: [],
      news: new Map(),
      activity: { events: [], paged: false, firstHref: null, nextHref: null },
      timeline: null,
      table: { page: 1, pageHref: () => "" },
    };
    const html = renderToStaticMarkup(<FolderBody {...props} clearFiltersHref="/w/acme" />);
    expect(html).toContain("No activity on bills that match these filters.");
    expect(html).toContain('href="/w/acme">Clear filters</a>');
    expect(renderToStaticMarkup(<FolderBody {...props} query={folderQuery({}, "activity")} />)).not.toContain("match these filters");
  });
});

describe("the table's owner column and checkboxes", () => {
  it("shows the owner when any row on the page has one", () => {
    const html = renderToStaticMarkup(<BillTable ws={editor} rows={[row(1, { assigneeId: USER, assigneeName: "Pat Lee" }), row(2)]} />);
    expect(html).toContain(">Owner</th>");
    expect(html).toContain('<td class="col-owner"><span class="owner-name" title="Pat Lee">Pat Lee</span></td>');
    expect(renderToStaticMarkup(<BillTable ws={editor} rows={[row(1)]} />)).not.toContain(">Owner</th>");
  });

  it("gives an editor's list a checkbox per row for the bulk form, and no head checkbox before scripts run", () => {
    const html = renderToStaticMarkup(<BillTable ws={editor} rows={[row(1), row(2)]} select="bulk-l1" />);
    expect(html).toContain('data-bulk-table="bulk-l1"');
    // Ticking the whole page needs a script, so the server never draws a box that does nothing.
    expect(html).not.toContain("data-bulk-all");
    expect(html).toContain('<th class="col-pick" aria-label="Select"></th>');
    const boxes = html.match(/<input[^>]*name="itemId"[^>]*>/g) ?? [];
    expect(boxes).toHaveLength(2);
    expect(boxes[0]).toContain('type="checkbox"');
    expect(boxes[0]).toContain(`value="${row(1).itemId}"`);
    expect(boxes[0]).toContain('form="bulk-l1"');
    expect(html).toContain('aria-label="Select HB 1"');
    // A viewer gets none.
    const viewer = renderToStaticMarkup(<BillTable ws={{ ...editor, canEdit: false }} rows={[row(1)]} select="bulk-l1" />);
    expect(viewer).not.toContain("checkbox");
  });

  it("gives each checkbox a 44 px target at 900 px and below, and on any touch screen", () => {
    const css = readFileSync(join(__dirname, "..", "app/globals.css"), "utf8");
    expect(css).toMatch(
      /@media \(max-width: 900px\), \(pointer: coarse\) \{[^@]*\.bulk-pick \{ min-width: 44px; min-height: 44px; \}/,
    );
  });

  it("pages rows already read in SQL by the numbers it is given", () => {
    const html = renderToStaticMarkup(
      <BillTable ws={editor} rows={[row(1)]} page={2} pageHref={(n) => `/p${n}`} paged={{ page: 2, pages: 3, first: 101, last: 101, total: 201 }} />,
    );
    expect(html).toContain("Bills 101 to 101 of 201.");
  });
});

describe("the bulk bar without scripts", () => {
  const html = renderToStaticMarkup(
    <BulkBar
      form="bulk-l1"
      action={noop}
      ask={async () => ({})}
      owners={[{ value: "me", label: "Assign to me" }, { value: "none", label: "Unassign" }]}
      grades={[{ value: "support", label: "Support" }]}
      holders={[{ value: "workspace", label: "Acme (the workspace)" }, { value: USER, label: "Beta Water" }]}
      lists={[{ value: USER, label: "Other list" }]}
    />,
  );

  it("is a form of the table's id with a submit button per action, and says what to do", () => {
    expect(html).toContain('id="bulk-l1"');
    expect(html).toContain("Tick bills in the table, then choose what to do with them.");
    for (const [op, label] of [
      ["assign", "Assign owner"],
      ["position", "Set position"],
      ["copy", "Add to list"],
      ["seen", "Mark selected as seen"],
      ["remove", "Remove from list"],
    ]) {
      expect(html).toMatch(new RegExp(`<button type="submit"[^>]* value="${op}" name="op">${label}</button>`));
    }
    for (const name of ["assignee", "grade", "holder", "toList"]) expect(html).toContain(`name="${name}"`);
    expect(html).not.toContain("data-empty");
  });

  it("asks for the holder only when the workspace has clients", () => {
    const plain = renderToStaticMarkup(
      <BulkBar form="f" action={noop} ask={async () => ({})} owners={[]} grades={[]} holders={null} lists={[]} />,
    );
    expect(plain).not.toContain('name="holder"');
    expect(plain).not.toContain('value="copy"');
  });

  it("confirms a removal on its own step with the bills, the count, and a required box", () => {
    const step = renderToStaticMarkup(
      <BulkRemoveConfirm
        action={noop}
        items={[{ itemId: row(1).itemId, identifier: "HB 1" }, { itemId: row(2).itemId, identifier: "HB 2" }]}
        line="1 selected bill is on its last list, so removing it deletes 2 positions."
        positions={2}
        cancelHref="/w/acme/lists/l1?q=HB"
      />,
    );
    expect(step).toContain("Remove 2 bills from this list?");
    expect(step).toContain("HB 1, HB 2");
    expect(step).toContain("deletes 2 positions");
    expect(step).toContain('name="dropPositions" value="2"');
    expect(step).toMatch(/<input type="checkbox" required="" name="_confirmed" value="1"\/>/);
    expect(step).toMatch(/<button value="remove-confirmed" type="submit"[^>]* name="op">Remove<\/button>/);
    expect(step).toContain('href="/w/acme/lists/l1?q=HB"');
  });

  it("ticks a Shift-click range in either direction", () => {
    const boxes = Array.from({ length: 6 }, () => ({ checked: false }));
    tickRange(boxes, 4, 1, true);
    expect(boxes.map((b) => b.checked)).toEqual([false, true, true, true, true, false]);
    tickRange(boxes, 2, 3, false);
    expect(boxes.map((b) => b.checked)).toEqual([false, true, false, false, true, false]);
    expect([billCount(1), billCount(1200)]).toEqual(["1 bill", "1,200 bills"]);
  });
});

describe("a filter that matches nothing", () => {
  it("says so and offers Clear filters, not the chamber message", () => {
    const html = renderToStaticMarkup(
      <FolderBody
        ws={editor}
        query={folderQuery({ view: "table", q: "nothing" }, "table")}
        rows={[]}
        news={new Map()}
        activity={{ events: [], paged: false, firstHref: null, nextHref: null }}
        timeline={null}
        table={{ page: 1, pageHref: () => "" }}
        clearFiltersHref="/w/acme"
      />,
    );
    expect(html).toContain("No bills match these filters.");
    expect(html).toContain('href="/w/acme"');
    expect(html).not.toContain("No bills in this chamber");
  });
});

describe("the pages read bounded data (plan T11)", () => {
  const src = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");
  for (const page of ["app/w/[ws]/(home)/page.tsx", "app/w/[ws]/lists/[id]/page.tsx", "app/w/[ws]/clients/[id]/page.tsx"]) {
    it(`${page} pages the table in SQL and reads no full member list`, () => {
      const text = src(page);
      expect(text).toContain("billPage(tx,");
      expect(text).toContain("folderFacets(tx,");
      expect(text).not.toContain("members(tx)");
      // Only the home page sends reads together, and only on a pipelined connection (decision 0824).
      if (page.includes("(home)")) {
        expect(text).toMatch(/loadWorkspace\([\s\S]*?,\s*\{ pipeline: true \},?\s*\)/);
      } else {
        expect(text).not.toContain("Promise.all");
      }
      // The source line names only the bills on screen.
      expect(text).toContain("sourcesFor(tx, [...new Set(shown)])");
    });
  }
});
