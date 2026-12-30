// K-198: friction on the public pages. The address form brings the reader back to the section they
// used, legislature pickers are one menu, the compare menus load in place, the bill filters name
// every control, the search dialog links to the full bill list, and terms are spelled out. Pure
// renders and source reads, no database.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

// next/form writes its scroll choice into the markup, so a test can read it.
vi.mock("next/form", () => ({
  default: ({ action, scroll, children, ...rest }: { action: string; scroll?: boolean; children: ReactNode }) => (
    <form action={action} data-next-form="" data-scroll={scroll === false ? "false" : "true"} {...rest}>
      {children}
    </form>
  ),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {}, refresh: () => {} }), useSearchParams: () => null }));

import { BillFilterPanel, type BillFilterMenus } from "@/components/BillFilters";
import { BillText } from "@/components/BillText";
import { PeopleFilterPanel } from "@/components/PeopleFilters";
import { VersionDiff } from "@/components/VersionDiff";
import { SeeAll } from "@/components/SearchDialog";
import { AssistantsTable } from "@/app/account/AssistantsTable";
import { OrderFilterPanel } from "@/components/OrderFilters";
import { parseBillFilters } from "@/lib/bill-filters";
import { fiscalEmpty } from "@/lib/data/fiscalNotes";
import type { Version } from "@/lib/data/versions";
import { BELL_COPY } from "@/lib/inboxKinds";

const root = join(__dirname, "..");
const source = (path: string) => readFileSync(join(root, path), "utf8");

const v = (id: string, label: string): Version => ({
  id,
  label,
  note: null,
  versionDate: null,
  url: `https://example.test/${id}.pdf`,
  pageCount: null,
  hasText: true,
  fromScan: false,
});

describe("the address form on a bill page", () => {
  const page = source("app/(public)/bills/[state]/[session]/[id]/page.tsx");
  const finder = source("lib/actions/finder.ts");
  const back = new RegExp(finder.match(/redirect\(\/(.+)\/\.test\(back\)/)![1]!);

  it("sends the reader back to How your legislators voted, not the top of the page", () => {
    expect(page).toContain('<section className="section" id="my-votes">');
    expect(page).toContain("<AddressForm back={`${here}#my-votes`}");
  });

  it("accepts one section anchor on a same-site bill or civic path and nothing else", () => {
    expect(back.test("/bills/wa/2025-2026/hb-1000#my-votes")).toBe(true);
    expect(back.test("/bills/wa/2025-2026/hb-1000")).toBe(true);
    expect(back.test("/civic")).toBe(true);
    expect(back.test("/bills/wa#My-Votes")).toBe(false);
    expect(back.test("/bills/wa#a#b")).toBe(false);
    expect(back.test("//evil.test/bills")).toBe(false);
    expect(back.test("https://evil.test/bills")).toBe(false);
    expect(back.test("/bills/x?y=1#my-votes")).toBe(false);
    expect(back.test("/reps#my-votes")).toBe(false);
  });
});

describe("legislature pickers", () => {
  it("puts one Legislature menu in the floor votes filters, not a paragraph of links", () => {
    const votes = source("app/(public)/votes/page.tsx");
    expect(votes).not.toContain("Legislature:{\" \"}");
    // Since K-858 (decision 0766) the legislature, like the chamber, is a filter in the left
    // column, as on Bills and Hearings; the panel holds the list, so the old rows stay in place
    // while the next list loads.
    expect(votes).toContain("<FloorVoteFilterPanel");
    const panel = source("components/FloorVoteFilters.tsx");
    expect(panel).toMatch(/<div className="field" data-legislature-switch="">\s*<span className="label">Legislature<\/span>\s*<MenuSelect/);
    expect(panel).toMatch(/<Segmented label="Chamber"/);
  });

  it("offers a Legislature menu on civic tools and on each dashboard", () => {
    expect(source("app/(public)/civic/page.tsx")).toMatch(/<LegislatureSwitch\s+action="\/civic"/);
    const dash = source("app/(public)/dashboards/[scope]/page.tsx");
    expect(dash).toContain("<LegislatureSwitch action={`/dashboards/${scope}`}");
    // The menu submits ?state=, and the page sends the reader to that legislature's own address.
    expect(dash).toContain("redirect(`/dashboards/${picked}`)");
  });
});

describe("the compare menus", () => {
  const three = [v("a", "Original"), v("b", "Substitute"), v("d", "Second")];

  it("load the From and To pair in place on the What changed panel, keeping the version shown", () => {
    // K-207: a choice in either menu compares at once through CompareForm, which replaces the
    // address without #diff (no jump, no history entry); without scripts the form is a GET to
    // #diff whose Compare button sits in <noscript>.
    const html = renderToStaticMarkup(
      <VersionDiff href="/t" versions={three} pair={[three[0]!, three[2]!]} diff={null} summaries={[]} queued={false} ask stored={[]} keep={{ version: "Second" }} />,
    );
    const form = html.match(/<form[^>]*>/)![0];
    expect(form).toContain('action="/t#diff"');
    expect(form).toContain('method="get"');
    expect(html).toContain('<input type="hidden" name="version" value="Second"/>');
    expect(html).toMatch(/<noscript>.*Compare.*<\/noscript>/s);
  });

  it("open the comparison below the text with the page's router, still jumping to it", () => {
    const html = renderToStaticMarkup(<BillText versions={three} version={three[1]!} text={null} compareHref="/bills/x/text" />);
    const form = html.match(/<form[^>]*>/)![0];
    expect(form).toContain('data-next-form=""');
    expect(form).toContain('action="/bills/x/text#diff"');
    expect(html).toContain('name="to" value="b"');
  });
});

describe("the bill filters", () => {
  const menus: BillFilterMenus = {
    legislatures: [{ value: "wa", label: "Washington" }],
    chambers: [],
    sessions: [],
    billTypes: [],
    subjects: [],
    sponsors: [{ value: "p1", label: "Pat Doe" }],
  };
  const parsed = parseBillFilters({ state: "wa" });
  const html = renderToStaticMarkup(
    <BillFilterPanel filters={parsed.filters} typed={parsed.typed} errors={[]} menus={menus} sentence="Bills." clearHref={null}>
      <p>list</p>
    </BillFilterPanel>,
  );

  // Design spec section 3 themes native date fields through color-scheme; decision 0624 replaces 0044's typed text.
  it("gives both Last action dates a date field, the second one labelled for screen readers", () => {
    expect(html).toMatch(/<input[^>]*id="from"[^>]*type="date"/);
    expect(html).toMatch(/<input[^>]*id="to"[^>]*type="date"/);
    expect(html).toContain('<label for="to" class="sr-only">Last action to</label>');
  });

  it("names the sponsor role choice on screen, since it shows before a sponsor is picked", () => {
    expect(html).toContain('<span class="label-inline">Sponsor role</span><nav class="seg" aria-label="Sponsor role">');
  });

  it("labels the sort menu Sort by, as the people and order lists do", () => {
    expect(html).toMatch(/<div class="menu-form"><span class="label-inline">Sort by<\/span>/);
  });
});

describe("the search dialog", () => {
  it("links to every matching bill on the bill list when bills are among the results", () => {
    // K-1026 (decision 0897) moved the see-all links into one row; the link is checked as rendered.
    const item = { kind: "bills" as const, id: "1", href: "/", title: "x", context: "" };
    const withBills = renderToStaticMarkup(<SeeAll state={{ q: "ann lee" }} groups={[{ kind: "bills", label: "Bills", items: [item] }]} onClose={() => undefined} />);
    expect(withBills).toContain('<a href="/bills?q=ann%20lee">See all bill results</a>');
    expect(renderToStaticMarkup(<SeeAll state={{ q: "ann lee" }} groups={[]} onClose={() => undefined} />)).not.toContain("/bills?q=");
    // The bill list reads the same q.
    expect(source("lib/bill-filters.ts")).toContain("q: (one(sp.q)");
  });
});

describe("plain words", () => {
  it("spells out OFM where a reader first meets it", () => {
    const full = "Washington's Office of Financial Management (OFM) has not published a fiscal note for this bill.";
    // K-319: both pages take the line from fiscalEmpty, which spells it out once OFM is read.
    expect(fiscalEmpty("wa", "Washington", { asOf: "2026-11-30T12:00:00Z" })).toBe(full);
    expect(source("app/(public)/bills/[state]/[session]/[id]/page.tsx")).toContain("fiscalEmpty(bill.abbr, bill.jurisdictionName, fiscal.read)");
    expect(source("app/(public)/bills/[state]/[session]/[id]/text/page.tsx")).toContain("fiscalEmpty(bill.abbr, bill.jurisdictionName, fiscal.read)");
  });

  it("links a committee with no hearings to its legislature's hearings, and crumbs to their lists", () => {
    const committee = source("app/(public)/committees/[id]/page.tsx");
    expect(committee).toContain("None in the next 14 days.");
    expect(committee).toContain("href={`/hearings?state=${c.abbr}`}");
    // The crumb names the place through the place-name helper (decision 0407).
    expect(committee).toContain("<Link href={`/bills?state=${c.abbr}`}>{placeLabel({ abbr: c.abbr, name: c.jurisdictionName })}</Link>");
    expect(source("app/(public)/votes/[id]/page.tsx")).toContain("<Link href={`/votes?state=${vote.abbr}`}>Votes</Link>");
  });

  it("names the home page's hearings link for what it opens", () => {
    const home = source("app/(public)/(home)/page.tsx");
    expect(home).not.toContain("All hearings in the next 7 days");
    expect(home).toContain("All hearings by legislature");
  });

  it("tells a reader with no assistant how to connect one", () => {
    // Since K-436 the steps sit above the table in AssistantSetup (decision 0494), so the empty
    // state is one sentence and the page renders the steps with the address.
    const html = renderToStaticMarkup(<AssistantsTable assistants={[]} revoke={async () => {}} />);
    expect(html).toContain("No AI assistants are connected yet.");
    expect(source("app/account/page.tsx")).toContain("<AssistantSetup address={`${origin}/mcp`} />");
  });

  it("offers Try again when alerts fail to load", () => {
    expect(BELL_COPY.retry).toBe("Try again");
    expect(source("components/AlertBell.tsx")).toMatch(/onClick=\{onRetry\}>\s*\{BELL_COPY\.retry\}/);
  });
});

describe("people filters keep their lines", () => {
  const render = (props: { showChamber: boolean; committees: { value: string; label: string }[]; leg?: string }) =>
    renderToStaticMarkup(
      <PeopleFilterPanel
        className="box filters"
        current={props.leg ? { leg: props.leg } : {}}
        legislatures={[{ value: "ne", label: "Nebraska" }]}
        showChamber={props.showChamber}
        committees={props.committees}
        sorts={[{ value: "name", label: "Name" }]}
        sentence="Sitting members"
        clearHref={null}
      >
        <p>rows</p>
      </PeopleFilterPanel>,
    );

  it("says One chamber instead of dropping the Chamber line", () => {
    const html = render({ showChamber: false, committees: [{ value: "c1", label: "Housing" }], leg: "ne" });
    expect(html).toContain('<span class="label-inline lead">Chamber</span><span class="note">One chamber</span>');
  });

  it("asks for a legislature instead of dropping the Committee line", () => {
    const html = render({ showChamber: true, committees: [] });
    expect(html).toContain('<span class="label-inline lead">Committee</span><span class="note">Pick a legislature to filter by committee</span>');
  });
});

// Decision 0624: every date filter is a native date field (it replaces the typed text of 0044).
describe("dates are native date fields", () => {
  it("gives the executive order dates date fields, filled from the address", () => {
    const html = renderToStaticMarkup(
      <OrderFilterPanel
        current={{ from: "2025-01-15" }}
        typed={{ from: "2025-01-15", to: "" }}
        places={[]}
        statuses={[]}
        sorts={[{ value: "newest", label: "Newest first" }]}
        sentence="Orders."
        clearHref={null}
        errors={[]}
      >
        <p>list</p>
      </OrderFilterPanel>,
    );
    expect(html).toMatch(/<input[^>]*id="eo-from"[^>]*type="date"[^>]*value="2025-01-15"/);
    expect(html).toMatch(/<input[^>]*id="eo-to"[^>]*type="date"/);
  });

  it("uses a native date field in each of the five list filters", () => {
    const found: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(join(root, dir))) {
        const rel = `${dir}/${name}`;
        if (statSync(join(root, rel)).isDirectory()) walk(rel);
        else if (/\.tsx$/.test(name) && !/\.test\.tsx$/.test(name) && source(rel).includes('type="date"')) found.push(rel);
      }
    };
    walk("app");
    walk("components");
    expect(found.sort()).toEqual([
      "components/BillFilters.tsx",
      // The floor vote list's dates (K-858).
      "components/FloorVoteFilters.tsx",
      "components/HearingFilters.tsx",
      "components/OrderFilters.tsx",
      // The rule filings' dates (K-941).
      "components/rules/RulesFilters.tsx",
    ]);
  });
});
