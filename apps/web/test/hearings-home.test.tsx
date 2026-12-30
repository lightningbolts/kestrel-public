// K-87 hearings and home pass (UI test 2026-11-25: F-16, F-17, N-04, N-10, N-11, N-17; decision
// 0125). The home page's other legislatures come from the /dashboards read, leave out the home
// state, call Congress "Congress", and cite a source; its short lists say what they leave out;
// /hearings names its legislature and switches with a themed select that works without scripts.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }), usePathname: () => "/hearings" }));

import { HearingsMore, VotesMore } from "@/components/HomeMore";
import { LegislatureSwitch } from "@/components/LegislatureSwitch";
import { OtherLegislatures, otherLegislatures } from "@/components/OtherLegislatures";
import type { Legislature } from "@/lib/data/dashboards";

function leg(abbr: string, name: string, loaded: boolean, asOf: string | null = null, kind = "state"): Legislature {
  return {
    abbr,
    name,
    title: `${name} Legislature`,
    kind,
    sessionName: null,
    computedAt: null,
    sources: asOf ? [{ adapter: "openstates", asOf }] : [],
    notCurrent: [],
    figures: loaded ? { introduced: { value: 10, bills: 10 } } : {},
    chambers: [],
    makeup: null,
    representation: {},
    senators: [],
  } as unknown as Legislature;
}

const states = [
  leg("ga", "Georgia", true, "2026-11-24T12:00:00Z"),
  leg("ms", "Mississippi", true, "2026-11-25T17:57:00Z"),
  leg("ok", "Oklahoma", true),
  leg("tx", "Texas", false),
  leg("wa", "Washington", true, "2026-11-25T20:00:00Z"),
];
const congress = leg("us", "United States", true, null, "federal");

describe("home other legislatures", () => {
  it("lists the loaded legislatures the dashboards table lists, without the home state", () => {
    const shown = otherLegislatures(states, congress, "wa");
    expect(shown.congress?.abbr).toBe("us");
    expect(shown.states.map((l) => l.abbr)).toEqual(["ga", "ms", "ok"]);
  });

  it("draws the tile map with Congress named Congress and a source line", () => {
    const html = renderToStaticMarkup(<OtherLegislatures states={states} congress={congress} home="wa" />);
    expect(html).toContain('<a href="/bills?state=us">Congress</a>');
    expect(html).not.toContain("United States");
    for (const [abbr, name] of [["ga", "Georgia"], ["ms", "Mississippi"], ["ok", "Oklahoma"]] as const) {
      // Each tile is named by its state and its figure (K-404, decision 0462).
      const label = `${name}: 10 bills introduced this session`;
      expect(html).toMatch(new RegExp(`<a class="tile-s\\d" aria-label="${label}" title="${label}" href="/bills\\?state=${abbr}">${abbr.toUpperCase()}</a>`));
    }
    // The home state and a state with nothing loaded keep an empty, unlinked square.
    expect(html).not.toContain("state=wa");
    expect(html).not.toContain("state=tx");
    expect(html.match(/<li[^>]*class="tile-off"[^>]*aria-hidden="true"/g)?.length).toBe(52 - 3);
    expect(html).toContain('aria-label="Other states with bills loaded"');
    // The newest read among the legislatures shown, not the home state's.
    expect(html).toContain('<p class="source">');
    expect(html).toContain("Nov 25, 2026, 9:57 AM PST");
  });

  it("says when no other legislature is loaded, still with a source line", () => {
    const html = renderToStaticMarkup(<OtherLegislatures states={[states[4]!, states[3]!]} congress={null} home="wa" />);
    expect(html).toContain("No other legislature has bills loaded yet.");
    expect(html).toContain('<p class="source">No source is recorded yet.</p>');
    expect(html).not.toContain("tilegrid");
  });
});

describe("home short lists", () => {
  it("say how many they leave out and link to the full hearings list", () => {
    expect(renderToStaticMarkup(<HearingsMore shown={8} total={8} />)).toBe("");
    const html = renderToStaticMarkup(<HearingsMore shown={8} total={23} />);
    expect(html).toContain("Showing 8 of 23 open to testimony.");
    expect(html).toContain('<a href="/hearings">See all hearings</a>');
    expect(renderToStaticMarkup(<VotesMore shown={6} total={6} abbr="wa" />)).toBe("");
    const votes = renderToStaticMarkup(<VotesMore shown={6} total={1234} abbr="wa" />);
    expect(votes).toContain("Showing the 6 most recent of 1,234 recorded floor votes.");
    // N-10 (decision 0131): the home list links to every floor roll call of its legislature.
    expect(votes).toContain('<a href="/votes?state=wa">See all floor votes</a>');
  });
});

describe("hearings legislature switch", () => {
  it("is a themed select in a GET form, with a native select and a button for readers without scripts", () => {
    const html = renderToStaticMarkup(
      <LegislatureSwitch
        action="/hearings"
        current="wa"
        legislatures={[
          { abbr: "us", label: "Congress" },
          { abbr: "wa", label: "Washington" },
        ]}
      />,
    );
    expect(html).toContain('<select name="state" aria-label="Legislature"');
    expect(html).toContain('<option value="us">Congress</option>');
    expect(html).toContain('<option value="wa" selected="">Washington</option>');
    expect(html).toContain("<noscript>");
    expect(html).not.toContain("United States");
  });
});

describe("the hearings page", () => {
  const page = async (query: Record<string, string>) => {
    const { default: HearingsPage } = await import("@/app/(public)/hearings/page");
    return renderToStaticMarkup(await HearingsPage({ searchParams: Promise.resolve(query) }));
  };

  it("names the legislature in its title and heading, once, with linked breadcrumbs", async () => {
    const { generateMetadata } = await import("@/app/(public)/hearings/page");
    expect((await generateMetadata({ searchParams: Promise.resolve({ state: "wa" }) })).title).toBe("Hearings in Washington");
    // An unknown legislature is dropped and the page shows all legislatures.
    expect((await generateMetadata({ searchParams: Promise.resolve({ state: "zz" }) })).title).toBe("Hearings");
    const html = await page({ state: "wa" });
    expect(html).toContain("<h1>Hearings in Washington</h1>");
    expect(html).not.toContain('<p class="meta">Washington State Legislature</p>');
    expect(html).toMatch(/<p class="crumbs"><a href="\/">Kestrel<\/a> \/ Hearings<\/p>/);
    expect(html).not.toContain("View next week");
    expect(html).not.toContain("Legislature: ");
  });
});
