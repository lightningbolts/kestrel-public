// K-915: public OpenGraph/Twitter metadata builders, the hearings calendar link, page wiring,
// and the executive print stylesheet.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  permanentRedirect: () => {
    throw new Error("redirect");
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/hearings",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

const hearingFixture = vi.hoisted(() => ({
  state: { id: "ocd-jurisdiction/oh", abbr: "oh", name: "Ohio", legislatureName: "Ohio General Assembly", timezone: "America/New_York" },
  data: null as unknown,
  totals: { hearings: 1, legislatures: 1, since: "2025-01-01" },
}));

vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: unknown[]) =>
    key[0] === "legislature-codes"
      ? ["oh"]
      : key[0] === "hearing-totals"
        ? hearingFixture.totals
        : key[0] === "jurisdiction"
          ? hearingFixture.state
          : hearingFixture.data,
}));

import { billSocialMetadata, personSocialMetadata, primarySponsor, voteSocialMetadata } from "@/lib/publicMetadata";
import HearingsPage from "@/app/(public)/hearings/page";
import type { HearingRow } from "@/lib/data/public";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

describe("bill OpenGraph and Twitter metadata", () => {
  it("emits bill number, stage, prime sponsor, place, and session with no workspace data", () => {
    const social = billSocialMetadata({
      identifier: "HB 1427",
      title: "Concerning affordable housing",
      stage: "In committee",
      sponsor: { name: "Jane Doe", party: "Democratic", district: "15" },
      jurisdiction: "Washington",
      session: "2025-26 Regular Session",
      url: "https://kestrel.example/bills/wa/2025-2026/hb-1427",
    });
    expect(social.title).toBe("HB 1427, In committee");
    expect(social.description).toContain("Concerning affordable housing");
    expect(social.description).toContain("Prime sponsor Jane Doe (D-15)");
    expect(social.description).toContain("Washington, 2025-26 Regular Session");
    expect(social.openGraph).toMatchObject({
      title: "HB 1427, In committee",
      url: "https://kestrel.example/bills/wa/2025-2026/hb-1427",
      siteName: "Kestrel",
      type: "article",
    });
    expect(social.twitter).toMatchObject({ card: "summary", title: "HB 1427, In committee" });
    expect(social.alternates.canonical).toBe("https://kestrel.example/bills/wa/2025-2026/hb-1427");
    expect(JSON.stringify(social)).not.toMatch(/workspace|position|client|draft/i);
  });

  it("still reads plainly with no sponsor on file", () => {
    const social = billSocialMetadata({
      identifier: "SB 1",
      title: "A short title",
      stage: "Introduced",
      sponsor: null,
      jurisdiction: "Congress",
      session: "119th Congress",
      url: "https://kestrel.example/bills/us/119/sb-1",
    });
    expect(social.title).toBe("SB 1, Introduced");
    expect(social.description).not.toContain("Prime sponsor");
    expect(social.description).toContain("Congress, 119th Congress");
  });

  it("selects only a primary sponsor, never promoting the first cosponsor", () => {
    expect(
      primarySponsor([
        { kind: "cosponsor", name: "First Cosponsor" },
        { kind: "primary", name: "Prime Sponsor" },
      ]),
    ).toEqual({ kind: "primary", name: "Prime Sponsor" });
    expect(primarySponsor([{ kind: "cosponsor", name: "First Cosponsor" }])).toBeNull();
  });
});

describe("vote OpenGraph and Twitter metadata", () => {
  it("emits result, Aye/Nay tally, and the party split", () => {
    const social = voteSocialMetadata({
      label: "HB 1427",
      motion: "Final passage",
      result: "Passed",
      tally: { aye: 57, nay: 40 },
      parties: [
        { name: "Democrats", aye: 41, nay: 2 },
        { name: "Republicans", aye: 16, nay: 38 },
      ],
      jurisdiction: "Washington",
      session: "2025-26 Regular Session",
      url: "https://kestrel.example/votes/v1",
    });
    expect(social.title).toBe("HB 1427, Passed");
    expect(social.description).toContain("Final passage");
    expect(social.description).toContain("Passed, Aye 57 to Nay 40");
    expect(social.description).toContain("Democrats 41 aye, 2 nay; Republicans 16 aye, 38 nay");
    expect(social.description).toContain("Washington, 2025-26 Regular Session");
    expect(social.openGraph).toMatchObject({ title: "HB 1427, Passed", url: "https://kestrel.example/votes/v1", type: "article" });
    expect(social.twitter.card).toBe("summary");
    expect(JSON.stringify(social)).not.toMatch(/workspace|client|draft/i);
  });

  it("handles a vote with no tally or party rows", () => {
    const social = voteSocialMetadata({
      label: "Voice vote",
      motion: "Voice vote",
      result: null,
      tally: null,
      parties: [],
      jurisdiction: "Congress",
      session: "119th Congress",
      url: "https://kestrel.example/votes/v2",
    });
    expect(social.title).toBe("Voice vote");
    expect(social.description).toContain("Congress, 119th Congress");
  });
});

describe("person OpenGraph and Twitter metadata", () => {
  it("emits the legislator, party, district, role, and place", () => {
    const social = personSocialMetadata({
      name: "Jane Doe",
      party: "Democratic",
      partySuffix: "D-15",
      district: "District 15",
      role: "Representative",
      chamber: "House",
      legislature: "Washington",
      url: "https://kestrel.example/people/p1",
    });
    expect(social.title).toBe("Jane Doe (D-15)");
    expect(social.description).toContain("Representative");
    expect(social.description).toContain("Democratic, District 15");
    expect(social.description).toContain("House, Washington");
    expect(social.openGraph).toMatchObject({ type: "profile", url: "https://kestrel.example/people/p1" });
    expect(social.twitter).toMatchObject({ card: "summary", title: "Jane Doe (D-15)" });
    expect(JSON.stringify(social)).not.toMatch(/workspace|client|draft/i);
  });
});

describe("hearings Add to calendar link", () => {
  it("renders a plain link to the public .ics route on every hearing row, with no scripts required", async () => {
    const id = "01900000-0000-7000-8000-00000000c001";
    const hearing: HearingRow = {
      id,
      sourceKey: "k1",
      day: "2026-12-02",
      time: "9:00 AM EST",
      startsAt: new Date("2026-12-02T14:00:00Z"),
      timeZone: "America/New_York",
      committeeId: "c1",
      committeeName: "Finance",
      chamberName: "Senate",
      location: null,
      status: "scheduled",
      agendaUrl: null,
      abbr: "oh",
      items: [
        {
          billId: "b1",
          identifier: "HB 1",
          path: "/bills/oh/136/hb-1",
          title: "A bill",
          kind: "public_hearing",
          description: null,
          baseNumber: 1,
          session: "136",
        },
      ],
      adapter: "oh",
      asOf: new Date("2026-12-02T12:00:00Z"),
    };
    hearingFixture.data = {
      state: hearingFixture.state,
      hearings: [hearing],
      links: [],
      states: [{ ...hearingFixture.state, kind: "state" }],
      today: "2026-12-02",
      from: null,
      read: null,
    };
    const element = await (HearingsPage as unknown as (p: unknown) => Promise<React.ReactElement>)({
      searchParams: Promise.resolve({ state: "oh" }),
    });
    const html = renderToStaticMarkup(element);
    expect(html).toContain(`<a class="hearing-agenda" href="/api/hearings/${id}/ics">Add to calendar</a>`);
    expect(html).toContain("Add to calendar");
  });
});

describe("public page wiring", () => {
  it("wires CopyCitationButton and rich metadata into the Bill and Vote pages", () => {
    const bill = read("app/(public)/bills/[state]/[session]/[id]/page.tsx");
    expect(bill).toContain("CopyCitationButton");
    expect(bill).toContain("billSocialMetadata");
    expect(bill).toContain("versionLabel: latestVersion?.label ?? null");
    expect(bill).toContain("openGraph: social.openGraph");
    expect(bill).toContain("twitter: social.twitter");

    const vote = read("app/(public)/votes/[id]/page.tsx");
    expect(vote).toContain("CopyCitationButton");
    expect(vote).toContain("voteSocialMetadata");
    expect(vote).toContain("openGraph: social.openGraph");
    expect(vote).toContain("twitter: social.twitter");

    const person = read("app/(public)/people/[id]/page.tsx");
    expect(person).toContain("personSocialMetadata");
    expect(person).toContain("openGraph: social.openGraph");
    expect(person).toContain("twitter: social.twitter");
  });

  it("keeps the guidance about workspace data out of the public metadata", () => {
    for (const file of ["app/(public)/bills/[state]/[session]/[id]/page.tsx", "app/(public)/votes/[id]/page.tsx", "app/(public)/people/[id]/page.tsx"]) {
      const src = read(file);
      expect(src).not.toMatch(/openGraph[\s\S]{0,400}(workspaceName|workspace_name|clientName)/);
    }
  });

  it("moves metadata helpers out of page modules so pages only export Next.js-supported values", () => {
    const bills = read("app/(public)/bills/[state]/[session]/[id]/page.tsx");
    const people = read("app/(public)/people/[id]/page.tsx");
    const votes = read("app/(public)/votes/[id]/page.tsx");
    expect(bills).not.toMatch(/export (?:function|const|type) (?:billSocialMetadata|BillSocialInput)/);
    expect(people).not.toMatch(/export (?:function|const|type) (?:personSocialMetadata|PersonSocialInput)/);
    expect(votes).not.toMatch(/export (?:function|const|type) (?:voteSocialMetadata|VoteSocialInput)/);
    for (const src of [bills, people, votes]) expect(src).toContain('from "@/lib/publicMetadata"');
  });
});

describe("print stylesheet", () => {
  const css = read("app/globals.css");

  it("defines clean @media print rules in globals.css without adding a new file to app/styles", () => {
    expect(css).toContain("@media print {");
    expect(css).toContain("@page {");
    const layout = read("app/layout.tsx");
    expect(layout).toContain('import "./globals.css";');
    expect(layout).not.toContain('"./styles/print.css"');
  });

  it("hides the sticky header, navigation, footer switches, and interactive buttons", () => {
    expect(css).toMatch(/\.pub-nav[\s\S]*display: none !important;/);
    expect(css).toContain(".site-foot .foot-prefs");
    expect(css).toContain(".site-foot .foot-cols");
    expect(css).toContain("button");
    expect(css).toContain(".btn");
    expect(css).toContain(".actions");
  });

  it("keeps the title, bill text, diffs, vote tallies, seat chart, and source lines on white paper", () => {
    expect(css).toContain("background: #ffffff !important");
    expect(css).toContain("h1, h2, h3");
    expect(css).toContain(".bill-body");
    expect(css).toContain(".diffview");
    expect(css).toContain(".tally");
    expect(css).toContain(".seat-svg");
    expect(css).toContain(".source");
    expect(css).toContain("print-color-adjust: exact");
  });

  it("resets the bill title clamp and hidden overflow so long titles print whole", () => {
    const rule = css.match(/\.bill-title-clamp\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).toContain("display: block !important");
    expect(rule).toMatch(/-webkit-line-clamp:\s*(?:unset|none|initial) !important/);
    expect(rule).toContain("overflow: visible !important");
  });
});
