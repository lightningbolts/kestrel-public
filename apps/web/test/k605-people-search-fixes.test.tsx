// K-605 (audit 2026-12-06, findings F2, F7, F8, F15, F16, F17, F18, F19, F20, F29, F32, F40,
// F41): the people, search, sign-up, compare, hearings, footer, and invitation fixes.
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  permanentRedirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/people",
  useSearchParams: () => new URLSearchParams(),
}));

const page = vi.hoisted(() => ({
  person: null as unknown,
  userId: null as string | null,
}));

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => page.userId, signedInDestination: async () => null }));
vi.mock("@/lib/data/pageLoads", async (orig) => ({
  ...(await orig<object>()),
  BILLS_PER_PAGE: 25,
  loadPerson: async () => page.person,
  loadPersonSurvivor: async () => null,
}));
vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async () => emptyRecord(),
}));

function emptyRecord() {
  return {
    sessions: [],
    session: null,
    stats: { total: 0, voted: 0, aye: 0, nay: 0, missed: 0, broke: 0 },
    counts: { all: 0, voted: 0, aye: 0, nay: 0, nv: 0, broke: 0 },
    rows: [],
    more: false,
    older: null,
    sources: [],
  };
}

import PersonPage from "@/app/(public)/people/[id]/page";
import SignUpPage from "@/app/sign-up/page";
import { SiteFooter } from "@/components/SiteFooter";
import { SiteMenu } from "@/components/SiteMenu";
import { HearingFilterPanel } from "@/components/HearingFilters";
import { TextFallback, TEXT_FALLBACK_COPY } from "@/components/Compare";
import { VoteGridTable } from "@/components/VoteGridTable";
import { districtDisplayName, districtsHeading } from "@/lib/chambers";
import { NO_HEARING_FILTERS } from "@/lib/hearing-filters";
import { orderExactBills, unstemmedWords } from "@/lib/data/search";
import { prefixTsQuery } from "@/lib/search";
import { sourceName } from "@/lib/sources";
import type { CompareBill } from "@/lib/data/compare";
import type { Member, VoteGrid } from "@/lib/data/people";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

function member(over: Partial<Member> = {}): Member {
  return {
    personId: "01a22611-4446-7000-8000-000000000001",
    name: "John C. Miller (Deceased)",
    party: "Democratic",
    chamberId: "test-lower",
    chamberName: "House",
    jurisdictionId: "test",
    memberTitle: "Representative",
    kind: "lower",
    district: null,
    seatLabel: null,
    title: null,
    imageUrl: null,
    contact: {},
    links: [],
    since: "2010-01-01",
    adapter: "openstates-people-retired",
    asOf: null,
    timeZone: "America/Los_Angeles",
    ...over,
  };
}

function formerPerson() {
  return {
    m: {
      ...member(),
      current: false,
      upcoming: false,
      startDate: "2010-01-01",
      endDate: "2017-12-31",
    },
    committees: [],
    bills: [],
    moreBills: false,
    billTotal: 0,
    scores: null,
    billSources: [],
    committeeSources: [],
    lastRead: null,
    sponsorsMissing: false,
  };
}

function compareBill(id: string, identifier: string): CompareBill {
  return {
    id,
    identifier,
    title: `A bill called ${identifier}`,
    abbr: "wa",
    jurisdictionId: "wa",
    jurisdictionName: "Washington",
    sessionName: "2025-2026",
    timeZone: "America/Los_Angeles",
    stage: "introduced",
    introducedOn: null,
    lastActionOn: null,
    lastAction: null,
    href: `/bills/wa/2025-2026/${identifier.toLowerCase().replace(" ", "-")}`,
    adapter: "wa-wslws",
    asOf: null,
    sponsors: [],
    plain: null,
    detail: null,
  };
}

describe("former members (F15, F17, F42)", () => {
  it("prints no empty district clause, no (Deceased) in the heading, and no Follow", async () => {
    page.person = formerPerson();
    page.userId = null;
    const html = renderToStaticMarkup(
      (await PersonPage({
        params: Promise.resolve({ id: "01a22611-4446-7000-8000-000000000001" }),
        searchParams: Promise.resolve({}),
      })) as React.ReactElement,
    );
    expect(html).not.toContain("Democratic, .");
    expect(html).toContain("<h1>John C. Miller</h1>");
    expect(html).not.toContain("<h1>John C. Miller (Deceased)</h1>");
    expect(html).toContain("(Deceased)");
    expect(html).not.toContain(">Follow</button>");
    expect(html).not.toContain('class="empty box">No bills with this member');
  });
});

describe("district names (F18)", () => {
  it("reads a stored district name, not its code", () => {
    expect(districtDisplayName("New Hampshire State House District Merrimack 18", "618")).toBe("Merrimack 18");
    expect(districtDisplayName("Washington State House District 34", "34")).toBe("34");
    expect(
      districtsHeading(
        { districts: [{ kind: "upper", code: "15" }, { kind: "lower", code: "618" }] },
        "New Hampshire",
        { upper: "Senate", lower: "House" },
        { "lower:618": "New Hampshire State House District Merrimack 18" },
      ),
    ).toBe("New Hampshire Senate District 15, House District Merrimack 18");
  });
});

describe("vote rows (F19)", () => {
  it("builds a plain label from the stored motion kind, result, and counts", () => {
    const grid: VoteGrid = {
      votes: [
        {
          voteId: "01a00000-0000-7000-8000-000000000001",
          votedOn: "2026-08-19",
          motion: "Veto Sustained 08/19/2026: RC 84-216 Lacking Necessary Two-Thirds Vote HJ 16 P. 62",
          motionKind: "override",
          result: "fail",
          aye: 84,
          nay: 216,
          billIdentifier: "SB 661",
          billPath: "/bills/wa/2025-2026/sb-661",
          chamberId: "test-lower",
          chamberName: "House",
        },
      ],
      casts: new Map(),
      total: 1,
      skipped: 0,
      older: null,
      sources: [],
    };
    const html = renderToStaticMarkup(<VoteGridTable members={[member()]} grid={grid} />);
    expect(html).toContain("Veto override on SB 661, Failed, 84 to 216");
    expect(html).not.toContain("Veto Sustained 08/19/2026");
  });

  it("keeps the stored motion when a vote names no bill", async () => {
    const { gridVoteLabel } = await import("@/components/VoteGridTable");
    expect(
      gridVoteLabel({
        voteId: "v",
        votedOn: "2026-08-19",
        motion: "RC 0Y-24N, Veto Sustained",
        motionKind: "override",
        result: "fail",
        aye: 0,
        nay: 24,
        billIdentifier: null,
        billPath: null,
        chamberId: "c",
        chamberName: "House",
      }),
    ).toBe("RC 0Y-24N, Veto Sustained");
  });
});

describe("source names (F16)", () => {
  /** Every adapter id the ingest code names, plus the ids its retired and hearing runs add. */
  function ingestAdapters(): string[] {
    const root = join(WEB, "..", "..", "services", "ingest", "src");
    const out = new Set<string>(["openstates-people-retired"]);
    const walk = (dir: string) => {
      for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const path = join(dir, entry.name);
        if (entry.isDirectory()) walk(path);
        else if (entry.name.endsWith(".py")) {
          const text = readFileSync(path, "utf8");
          for (const m of text.matchAll(/FastAdapter\(\s*"([a-z0-9][a-z0-9-]+)"/g)) out.add(m[1]!);
          for (const m of text.matchAll(/^(?:SOURCE|ADAPTER|HEARINGS_SOURCE|RELINK_ADAPTER)\s*=\s*"([a-z0-9_-]+)"/gm)) {
            const id = m[1]!;
            out.add(id);
            if (!id.endsWith("-hearings")) {
              out.add(`${id}-hearings`);
              out.add(`${id}-hearings-backfill`);
            }
          }
        }
      }
    };
    walk(root);
    return [...out];
  }

  it("names every adapter the web can print", () => {
    const unnamed = ingestAdapters().filter((a) => sourceName(a) === a);
    expect(unnamed).toEqual([]);
    expect(sourceName("openstates-people-retired")).toContain("Open States");
    expect(sourceName("ak-basis-hearings")).toContain("Alaska");
  });
});

describe("search ranking (F20)", () => {
  it("puts an exact bill number first, the reader's state and current session ahead", () => {
    const rows = [
      { abbr: "az", identifier: "HB 2114", sessionStart: "2025-01-01", lastActionOn: "2026-01-01" },
      { abbr: "wa", identifier: "HB 2114", sessionStart: "2025-01-01", lastActionOn: "2026-02-01" },
      { abbr: "az", identifier: "HB 2114", sessionStart: "2023-01-01", lastActionOn: "2024-01-01" },
    ];
    expect(orderExactBills(rows, "wa").map((r) => [r.abbr, r.sessionStart])).toEqual([
      ["wa", "2025-01-01"],
      ["az", "2025-01-01"],
      ["az", "2023-01-01"],
    ]);
    expect(orderExactBills(rows.filter((r) => r.abbr === "az")).map((r) => r.sessionStart)).toEqual(["2025-01-01", "2023-01-01"]);
  });

  it("does not stem housing to house", () => {
    expect(prefixTsQuery("housing")).toBe("housing:*");
    expect(unstemmedWords("housing")).toEqual(["housing"]);
    expect(unstemmedWords("house")).toEqual([]);
  });
});

describe("sign-up, menu, and footer (F7, F8, F40)", () => {
  it("shows the sign-up copy and its Click button", async () => {
    const html = renderToStaticMarkup((await SignUpPage()) as React.ReactElement);
    expect(html).toContain("<h1>Create a Kestrel account</h1>");
    expect(html).toContain(
      "Create a Click Platforms account with Google, Apple, or email.",
    );
    expect(html).toContain(">Sign up with email</a>");
    expect(html).toContain("Already have an account?");
    expect(html).toContain('href="/sign-in"');
  });

  it("puts Law and Executive orders in the phone Menu", async () => {
    const { menuSections } = await import("@/components/PublicNav");
    const layout = read("app/(public)/layout.tsx");
    // The popover card keeps the short "Orders" label; the Menu gets the full name (K-888).
    expect(layout).toContain("const MENU = menuSections();");
    expect(layout).toContain("<SiteMenu groups={MENU} />");
    const html = renderToStaticMarkup(<SiteMenu groups={menuSections()} />);
    expect(html).toContain(">Law overview</a>");
    expect(html).toContain(">Executive orders</a>");
    expect(html).not.toContain(">Orders</a>");
  });

  it("labels the footer's color scheme segment Device", () => {
    const html = renderToStaticMarkup(<SiteFooter />);
    expect(html).toContain(">Device</button>");
    expect(html).not.toContain("Match device");
  });
});

describe("hearings (F29)", () => {
  it("keeps the search placeholder short and marks filters to fold on phones", () => {
    const html = renderToStaticMarkup(
      <HearingFilterPanel
        state="ak"
        filters={NO_HEARING_FILTERS}
        typed={{ from: "", to: "" }}
        errors={[]}
        menus={{ chambers: [], committees: [] }}
        sentence="1 hearing."
        clearHref={null}
      >
        <p>list</p>
      </HearingFilterPanel>,
    );
    expect(html).toContain('placeholder="Committee or bill number"');
    expect(html).toContain("hearing-fold");
    expect(html).toContain("data-fold-on-phone");
  });

  it("writes the zone in plain words under the title", () => {
    const source = read("app/(public)/hearings/page.tsx");
    expect(source).toContain("All times are in ${zone} time.");
    expect(source).not.toContain("local time)");
  });
});

describe("compare text fallback (F2, F32)", () => {
  it("shows each bill's text under the exact sentence, with no empty source line", () => {
    const a = compareBill("01a20223-0000-7000-8000-000000000001", "SB 5831");
    const b = compareBill("01a215db-0000-7000-8000-000000000002", "HB 4352");
    const html = renderToStaticMarkup(
      <TextFallback
        bills={[a, b]}
        texts={[
          { bill: a, label: "Introduced", text: "First bill text.", asOf: null },
          { bill: b, label: "Introduced", text: "Second bill text.", asOf: null },
        ]}
      />,
    );
    expect(html).toContain(TEXT_FALLBACK_COPY);
    expect(html).toContain("First bill text.");
    expect(html).toContain("Second bill text.");
    expect(html).toContain("WA SB 5831");
    expect(html).toContain("WA HB 4352");
    expect(html).not.toContain("No source is recorded yet.");
  });
});

describe("public frame (F41)", () => {
  it("wraps invitations and unsubscribe links in the public site frame", () => {
    for (const dir of ["invite", "unsubscribe"]) {
      expect(read(`app/${dir}/layout.tsx`)).toContain('export { default } from "../(public)/layout"');
    }
  });
});
