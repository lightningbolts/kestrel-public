// K-598 (audit 2026-12-06): the public home hero, the finder's one-line privacy note, the merged
// /find redirect, the people chart's place, the civic defaults and deadline session, the compare
// search, the plan buttons, the Law hub's sentence-case sections, the Law menu item, the
// dashboards table's five columns, and the search dialog's empty groups. Most checks read the
// rendered markup or the page source; the database-backed pieces are in k598-featured-vote and
// k598-search.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { VotesMore } from "@/components/HomeMore";
import { OtherLegislatures } from "@/components/OtherLegislatures";
import { visibleGroups } from "@/components/SearchDialog";
import { FINDER_COPY } from "@/lib/finder-copy";
import type { Legislature } from "@/lib/data/dashboards";
import type { SearchGroup } from "@/lib/search";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/&quot;/g, '"');
const homeCss = read("app/styles/home.css");

function legislature(abbr: string, name: string, acted: number): Legislature {
  return {
    abbr,
    name,
    title: `${name} Legislature`,
    kind: "state",
    sessionName: null,
    computedAt: null,
    sources: [],
    notCurrent: [],
    timeZone: "America/New_York",
    figures: { introduced: { id: `${abbr}-intro`, value: 0, bills: 0 }, acted_7d: { id: `${abbr}-acted`, value: acted, bills: acted } },
    chambers: [],
    makeup: null,
    representation: {},
    senators: [],
  } as unknown as Legislature;
}

describe("the home hero and tile map", () => {
  it("drops the national 'Showing 6 of 335,974' line", () => {
    expect(renderToStaticMarkup(<VotesMore shown={6} total={335974} />)).toBe("");
  });

  it("says 1 bill, not 1 bills, on a tile", () => {
    const html = renderToStaticMarkup(<OtherLegislatures states={[legislature("me", "Maine", 1)]} congress={null} />);
    expect(html).toContain('aria-label="Maine: 1 bill with an action in the last seven days"');
    expect(html).not.toContain("1 bills");
  });

  it("keeps the twelve-column geographic grid at phone width", () => {
    expect(homeCss).toMatch(/@media \(max-width: 640px\) \{\s*\.tilegrid \{ gap: 3px; \}/);
    expect(homeCss).not.toContain("repeat(auto-fill, minmax(44px, 1fr))");
    expect(homeCss).not.toContain("grid-column: auto !important");
  });
});

describe("the address finder", () => {
  it("uses the one verbatim privacy sentence and its link", () => {
    expect(FINDER_COPY.privacyNote).toBe(
      "We never store or log your address; we only save your district numbers in a cookie.",
    );
    expect(FINDER_COPY.privacyLink).toBe("How address lookup works");
    const form = read("components/AddressForm.tsx");
    expect(form).toContain('href="/reps#how-it-works"');
    expect(form).toContain("Use my location");
  });

  it("redirects /find to /reps with a 308 and keeps the query", () => {
    const page = read("app/(public)/find/route.ts");
    expect(page).toContain("permanentRedirect");
    expect(page).toContain("`/reps${new URL(request.url).search}`");
    expect(read("app/(public)/reps/(index)/page.tsx")).toContain('id="how-it-works"');
  });

  it("puts the makeup chart, in the reader's state, above the people directory (owner, K-614)", () => {
    const people = read("app/(public)/people/(index)/page.tsx");
    expect(people.indexOf("<Makeup")).toBeGreaterThan(0);
    expect(people.indexOf("<Makeup")).toBeLessThan(people.indexOf("<PeopleFilterPanel"));
    expect(people).toContain("readDistrictCookie");
    expect(people).toContain('choice.stateAbbr : "us"');
  });
});

describe("civic tools", () => {
  const civic = read("app/(public)/civic/page.tsx");

  it("asks for a legislature instead of opening on Washington", () => {
    expect(civic).toContain("if (!wanted)");
    expect(civic).toContain("Choose a legislature");
    expect(civic).not.toContain("HOME_STATE");
  });

  it("names the dashboard's current session in the deadlines heading", () => {
    expect(civic).toContain("dashboard(client, state.abbr)");
    expect(civic).toContain("summary?.sessionName");
    expect(civic).toContain("Deadlines${sessionName");
  });

  it("shows the checked date once under the voting links", () => {
    expect(civic.match(/Link checked/g)).toHaveLength(1);
  });
});

describe("the compare search", () => {
  const compare = read("app/(public)/compare/page.tsx");

  it("renders a GET form with the verbatim label and empty state", () => {
    expect(compare).toContain("Search for 2 to 6 bills to compare side by side.");
    expect(compare).toContain('action="/compare" method="get"');
    expect(compare).toContain("Add bill to compare");
    expect(compare).toContain('name="bills"');
    expect(compare).toContain("Add {r.number ?? r.title}");
  });
});

describe("the plan buttons", () => {
  it("gives each plan a primary button with the right href and comparable prices", async () => {
    const { default: ForOrganizationsPage } = await import("@/app/(public)/for-organizations/page");
    const html = renderToStaticMarkup(ForOrganizationsPage());
    for (const [plan, name] of [
      ["advocate", "Advocate"],
      ["team", "Team"],
      ["firm", "Firm"],
    ] as const) {
      expect(html).toContain(`href="/sign-up?redirect_url=/w?plan=${plan}"`);
      expect(text(html)).toContain(`Start with ${name}`);
    }
    for (const price of ["$25 a month", "$250 a year", "$100 a month", "$1,000 a year", "$300 a month", "$3,000 a year"]) {
      expect(text(html)).toContain(price);
    }
  });
});

describe("the Law hub", () => {
  const law = read("app/(public)/law/page.tsx");

  it("uses sentence-case sections and no bordered cards or uppercase labels", () => {
    expect(law).toContain("law-kinds");
    expect(law).not.toContain("law-hub-card");
    expect(law).not.toContain("law-hub-kicker");
    for (const title of ["Bills", "Executive orders", "Hearings", "Statutes"]) {
      expect(law).toContain(`<Link href="${title === "Bills" ? "/bills" : title === "Executive orders" ? "/executive-orders" : title === "Hearings" ? "/hearings" : "/statutes"}">${title}</Link>`);
    }
  });

  it("puts Law in the Menu and uses one name in the footer and breadcrumb", () => {
    // K-888 moved the nav definition into components/PublicNav.ts; Law stays the group with /law.
    const nav = read("components/PublicNav.ts");
    expect(nav).toContain('label: "Law"');
    expect(nav).toContain('href: "/law"');
    expect(read("components/SiteFooter.tsx")).toContain('["/law", "Law"]');
    expect(read("app/(public)/law/[state]/page.tsx")).toContain('<Link href="/statutes">Statutes</Link>');
  });

  it("hides a treemap label narrower than the label and titles an all-caps heading", () => {
    const views = read("components/LawViews.tsx");
    expect(views).toContain("labelMin");
    expect(views).toContain("rect.width >= labelMin");
    expect(read("app/(public)/law/[state]/page.tsx")).toContain("displayHeading(child.heading)");
  });
});

describe("the dashboards", () => {
  it("shows five key columns by default and offers More columns", () => {
    const page = read("app/(public)/dashboards/(index)/page.tsx");
    expect(page).toContain("dash-table-five");
    expect(page).toContain("More columns");
    expect(read("app/styles/dashboards.css")).toContain(
      ".dash-table-five [data-legislatures] :is(th, td):nth-child(n + 4):not(:nth-child(5))",
    );
  });

  it("leaves out the trifecta line", () => {
    expect(read("components/DashboardPanels.tsx")).not.toContain("Trifecta status is not shown");
    expect(read("components/DashboardPanels.tsx")).not.toContain("Unified control is not shown");
  });
});

describe("the search dialog", () => {
  it("draws no heading for a group with no results", () => {
    const item = { kind: "bills" as const, id: "x", href: "/x", title: "x", context: "" };
    const groups: SearchGroup[] = [
      { kind: "bills", label: "Bills", items: [item] },
      { kind: "votes", label: "Votes", items: [] },
    ];
    expect(visibleGroups(groups).map((g) => g.label)).toEqual(["Bills"]);
  });
});
