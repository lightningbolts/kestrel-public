// K-198: friction found in a walk through the site. Every typed field shares one look, a pager
// inside a section keeps the reader's place, the makeup chart picks its own legislature, and the
// workspace picker's form shows the web address a name makes. Pure renders, no database.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

// Each link writes its scroll choice into the markup, so a test can read it.
vi.mock("next/link", () => ({
  default: ({ href, scroll, children, ...rest }: { href: string; scroll?: boolean; children: ReactNode }) => (
    <a href={href} data-scroll={scroll === false ? "false" : "true"} {...rest}>
      {children}
    </a>
  ),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }), useSearchParams: () => null }));
vi.mock("@/lib/actions/workspace", () => ({ createWorkspaceAction: async () => ({}) }));

import { chartCommittee, chartLegislature } from "@/lib/data/directory";
import { SLUG, slugFromName } from "@/lib/data/newWorkspace";
import { CommitteeSelect } from "@/components/CommitteeSelect";
import { Pager } from "@/components/Pager";
import { PeopleFilterPanel } from "@/components/PeopleFilters";
import { VoteGridTable } from "@/components/VoteGridTable";
import { CreateWorkspaceForm } from "@/app/w/CreateWorkspaceForm";
import { FolderBody } from "@/components/FolderBody";
import { folderReturn } from "@/lib/paging";
import { skeletonFor } from "@/lib/page-loading";
import type { Workspace } from "@/lib/db";
import type { VoteGrid } from "@/lib/data/people";
import { siteCss } from "./k377-css";

// Comments out, so a comment above a rule is not read as part of its selector.
const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

/** The declarations of the first rule whose selector list contains every one of `selectors`. */
function ruleWith(...selectors: string[]): string {
  for (const m of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const list = m[1]!.split(",").map((s) => s.trim());
    if (selectors.every((s) => list.includes(s))) return m[2]!;
  }
  return "";
}

describe("every typed field shares one look", () => {
  const typed = ["search", "url", "tel", "number", "date"].map((t) => `input[type="${t}"]`);

  it("gives search, web address, phone, number, and date fields the text field's border and type", () => {
    const rule = ruleWith('input[type="text"]', ...typed, "textarea", "select");
    expect(rule).toMatch(/border: 1px solid var\(--line-strong\)/);
    expect(rule).toMatch(/font: 15px var\(--sans\)/);
  });

  it("gives them the shared control height, so a row of controls lines up", () => {
    expect(ruleWith(".btn", 'input[type="text"]', ...typed)).toMatch(/height: var\(--control-h\)/);
  });
});

describe("the account bar", () => {
  it("centers its items, and Sign out takes the links' type, so it sits on their line", () => {
    expect(ruleWith(".ws-bar")).toMatch(/align-items: center/);
    expect(ruleWith(".ws-bar .btn.link")).toMatch(/font: inherit/);
  });
});

describe("a pager inside a section keeps the reader's place", () => {
  const grid: VoteGrid = {
    votes: [
      {
        voteId: "v1",
        votedOn: "2026-03-01",
        motion: "Final passage",
        billIdentifier: "HB 1000",
        billPath: "/bills/wa/2025-2026/hb-1000",
        chamberId: "c1",
        chamberName: "House",
      },
    ],
    casts: new Map(),
    total: 60,
    skipped: 25,
    older: "v1",
    sources: [],
  };

  it("pages the Your legislators roll calls without scrolling to the top", () => {
    const html = renderToStaticMarkup(
      <VoteGridTable members={[]} grid={grid} olderHref="/reps?older=v1" newestHref="/reps" />,
    );
    const pager = html.slice(html.indexOf('class="pager"'));
    expect(pager).toMatch(/<a href="\/reps\?older=v1" data-scroll="false"[^>]*>Show older roll calls/);
    expect(pager).toMatch(/<a href="\/reps" data-scroll="false"[^>]*>Newest roll calls/);
  });

  it("keeps the place from the empty page's way back too", () => {
    const html = renderToStaticMarkup(
      <VoteGridTable members={[]} grid={{ ...grid, votes: [] }} newestHref="/reps" />,
    );
    expect(html).toContain('<a href="/reps" data-scroll="false" data-keep-scroll="">Back to the newest roll calls</a>');
  });

  // K-474 (decision 0526): no pager link scrolls any more; the pager holds its place instead.
  it("keeps a page's main list pager in place, and marks each link for its pending spinner", () => {
    const html = renderToStaticMarkup(<Pager summary="Bills 1 to 50 of 90." nextHref="/bills?page=2" />);
    expect(html).toContain('data-scroll="false"');
    expect(html).toContain('<span class="link-pending" aria-hidden="true"></span>');
  });
});

describe("the makeup chart picks its own legislature", () => {
  it("reads the chart's legislature from `chart`, and nothing else", () => {
    expect(chartLegislature({ chart: "CA" })).toBe("ca");
    expect(chartLegislature({ chart: ["or", "wa"] })).toBe("or");
    expect(chartLegislature({})).toBeNull();
    expect(chartLegislature({ chart: "cal" })).toBeNull();
    expect(chartLegislature({ chart: "x'" })).toBeNull();
  });

  it("keeps the chart's pick on a search sent with scripts off, and drops it when the legislature changed", () => {
    // The list's form sends `was`, the Legislature filter it opened with, and the menu's value.
    expect(chartLegislature({ chart: "or", was: "wa", leg: "wa", q: "smith" })).toBe("or");
    expect(chartLegislature({ chart: "or", was: "wa,id", leg: ["wa", "id"] })).toBe("or");
    expect(chartLegislature({ chart: "or", was: "", q: "smith" })).toBe("or");
    expect(chartLegislature({ chart: "or", was: "wa", leg: "mt" })).toBeNull();
    expect(chartLegislature({ chart: "or", was: "", leg: "mt" })).toBeNull();
  });

  it("reads the chart's own highlight from `hl`, and sends it under that key", () => {
    const id = "0b6f8f3e-6d2a-4c1e-9a77-2f8a1d4c5e60";
    expect(chartCommittee({ hl: id.toUpperCase() })).toBe(id);
    expect(chartCommittee({ hl: "not-a-committee" })).toBeNull();
    const html = renderToStaticMarkup(<CommitteeSelect name="hl" picked={null} committees={[{ id, name: "Housing" }]} />);
    expect(html).toContain('name="hl"');
    expect(renderToStaticMarkup(<CommitteeSelect picked={null} committees={[]} />)).toContain('name="committee"');
  });

  it("drops the chart's own pick when the list's Legislature filter changes, and keeps it for every other filter", () => {
    const html = renderToStaticMarkup(
      <PeopleFilterPanel
        className="box filters"
        current={{ leg: "wa", chart: "or", party: "rep" }}
        legislatures={[
          { value: "wa", label: "Washington" },
          { value: "or", label: "Oregon" },
        ]}
        showChamber
        committees={[{ value: "c1", label: "Housing" }]}
        sorts={[{ value: "name", label: "Name" }]}
        sentence="Sitting Republicans"
        clearHref={null}
      >
        <p>rows</p>
      </PeopleFilterPanel>,
    );
    const forms = [...html.matchAll(/<form\b[\s\S]*?<\/form>/g)].map((m) => m[0]);
    const hidden = (form: string) => [...form.matchAll(/<input type="hidden" name="([^"]+)"/g)].map((m) => m[1]).sort();
    // The search form keeps the chart's pick and says which legislature filter it opened with.
    expect(hidden(forms[0]!)).toEqual(["chart", "party", "was"]);
    expect(forms[0]).toContain('<input type="hidden" name="was" value="wa"/>');
    expect(hidden(forms[1]!)).toContain("chart");
    expect(hidden(forms[2]!)).toContain("chart");
    // The party segments keep the chart's pick.
    expect(html).toContain('href="/people?leg=wa&amp;chart=or&amp;party=dem"');
  });

  it("names the seat chart's controls in plain words", () => {
    const keys = readFileSync(join(__dirname, "..", "components", "SeatKeys.tsx"), "utf8");
    expect(keys).toContain("Hover over a seat to see who holds it; click to open their page.");
    expect(keys).not.toContain("Arrow keys\n        move between seats.");
  });
});

describe("the workspace picker's form", () => {
  it("shows /w/ as part of the web address field, with a line that says what it takes", () => {
    const html = renderToStaticMarkup(<CreateWorkspaceForm />);
    expect(html).toMatch(/<div class="input-group"><span class="input-prefix" aria-hidden="true">\/w\/<\/span><input id="ws-slug"/);
    expect(html).toContain('aria-describedby="ws-slug-help"');
    expect(html).toContain("Letters, numbers, and dashes.");
  });

  it("offers only an address the server takes, however long the name", () => {
    const made = slugFromName("Citizens for Affordable Housing and Transportation Coalition");
    expect(made.length).toBeLessThanOrEqual(48);
    expect(made).toMatch(SLUG);
    expect(made.endsWith("-")).toBe(false);
    expect(slugFromName("Alice & Co.")).toBe("alice-co");
  });
});

const src = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");

describe("the workspace keeps the reader's view and offers the next step", () => {
  it("returns a folder form to the same chamber, order, density, and zoom, and drops anything else", () => {
    expect(
      folderReturn("acme", "/w/acme/lists/abc-1", { view: "timeline", chamber: "upper", sort: "stage", density: "compact", zoom: "4", page: "2" }, { done: "Bill removed from the list" }),
    ).toBe("/w/acme/lists/abc-1?view=timeline&page=2&chamber=upper&sort=stage&density=compact&zoom=4&done=Bill+removed+from+the+list");
    expect(folderReturn("acme", "/w/acme", { chamber: "Upper!", sort: "evil", zoom: "8" }, {})).toBe("/w/acme");
  });

  it("removes a bill from a list through that redirect, with the list's view", () => {
    // K-324: the note is { done } or, for a refusal, { error }, which stays until the next submit.
    // K-929: the list's checked filters come back too, and the note's words go without its Undo token.
    const action = /export async function removeItemAction[\s\S]*?\n}\n/.exec(src("lib/actions/workspace.ts"))![0];
    expect(action).toContain('const words: Record<string, string> = "error" in note ? { error: note.error } : { done: note.done };');
    expect(action).toContain("redirect(folderReturn(slug, `/w/${slug}/lists/${listId}`, view, { ...filterParams(parseFilters(view)), ...words }));");
    expect(src("app/w/[ws]/lists/[id]/page.tsx")).toContain("removeItemAction.bind(null, ws.slug, list.id, {\n                  ...kept,");
  });

  it("gives an empty chamber a way back to every chamber, in place", () => {
    const html = renderToStaticMarkup(
      <FolderBody
        ws={{ slug: "acme" } as Workspace}
        query={{ view: "table", chamber: "upper", sort: "latest" }}
        rows={[]}
        news={new Map()}
        activity={{ events: [], paged: false, firstHref: null, nextHref: null }}
        timeline={null}
        table={{ page: 1, pageHref: () => "" }}
        allChambersHref="/w/acme/lists/abc-1"
      />,
    );
    expect(html).toContain('<a href="/w/acme/lists/abc-1" data-scroll="false" data-keep-scroll="">Show all chambers</a>');
  });

  it("names the folder's sort menu on screen", () => {
    expect(src("components/FolderToolbar.tsx")).toContain('<span className="label-inline">Sort by</span>');
  });

  it("puts a Track button on the workspace bill page, for this workspace's lists", () => {
    const page = src("app/w/[ws]/bills/[id]/page.tsx");
    // The page's one load picks the lists (K-945), for this workspace only, and the button gets them.
    const load = src("app/w/[ws]/bills/[id]/load.ts");
    expect(load).toContain("const trackHere = targetsForBill(raw, id).filter((w) => w.slug === ws.slug);");
    expect(page).toMatch(/<TrackButton billId=\{id\}[^>]* workspaces=\{trackHere\}/);
  });

  it("points an empty workspace at the bill list and the New list field", () => {
    const home = src("app/w/[ws]/(home)/page.tsx");
    expect(home).toContain('Find a bill on the <Link href="/bills">bill list</Link> and choose Track');
    expect(home).toContain('<a href="#new-list">create a list</a>');
  });

  it("keeps the roll call's filter, search, color, and committee across its two forms", () => {
    // K-324: the workspace page renders the public page's sections, whose forms carry every other
    // setting through KeepInputs (components/VoteDetail.tsx).
    // K-326: both pages draw them through VoteViews, which passes the address's settings as `query`.
    const vote = src("app/w/[ws]/votes/[id]/page.tsx");
    expect(vote).toMatch(/<VoteViews[\s\S]*?base=\{base\}/);
    const views = src("components/VoteViews.tsx");
    expect(views).toMatch(/<EverySeat[\s\S]*?state=\{query\}/);
    expect(views).toMatch(/<FullRollCall[\s\S]*?state=\{query\}/);
    const detail = src("components/VoteDetail.tsx");
    // The committee form keeps the search and filter; the search form keeps the committee and color.
    expect(detail).toContain('<KeepInputs state={{ ...state, view, color: mode }} own={["committee"]} />');
    expect(detail).toContain('<KeepInputs state={{ ...state, view, filter }} own={["q"]} />');
  });

  it("opens a followed legislator's vote inside the workspace", () => {
    expect(src("app/w/[ws]/people/page.tsx")).toContain("href={`/w/${slug}/votes/${i.voteId}`}");
  });

  it("says since when on Recently viewed, and puts the team note where it cannot move the list", () => {
    const history = src("app/w/[ws]/history/page.tsx");
    expect(history).toContain('changed: "Changed since your last view"');
    expect(history).not.toContain('<p className="note">\n          Owners, admins, and editors see this view.');
  });

  it("loads a client with the list's skeleton, since a client is a folder", () => {
    expect(skeletonFor("/w/acme/clients/9")).toMatchObject({ shape: skeletonFor("/w/acme/lists/9")?.shape });
  });
});
