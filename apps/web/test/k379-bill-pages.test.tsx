// K-379 (decision 0450): the bill list and the bill pages in the redesign's look. The page tests
// render each page from the local database, as a reader with no session sees it, and check the
// board's structure: the headings and their order, each section head with its source line, every
// control the redesign keeps, and the board's own words exactly as the board writes them.
//
// One stand-in legislature plays the bills: kind 'territory' with an abbreviation no real
// legislature uses, so real rows in a local database never meet these.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { BillFilterPanel, type BillFilterMenus } from "@/components/BillFilters";
import { StageBar, StageTrack } from "@/components/StageBar";
import { parseBillFilters } from "@/lib/bill-filters";
import { admin, tag } from "./fixtures";
import { siteCss } from "./k377-css";

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, refresh: () => {}, replace: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));

const t = tag();
const AB = "qk";
const JID = `ocd-jurisdiction/test:k379-${t}/government`;
const bills: Record<string, string> = {};

beforeAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'territory', $2, $3, 'America/Chicago', 'Test Legislature')`,
      [JID, `K-379 ${t}`, AB],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
       ($1, $3, 'lower', 'House', 'Representative', 99), ($2, $3, 'upper', 'Senate', 'Senator', 33)`,
      [`k379-${t}-lower`, `k379-${t}-upper`, JID],
    );
    const session = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-06') returning id`,
        [JID],
      )
    ).rows[0]!.id;
    for (const [n, title, stage] of [
      [7, "Concerning ferry fares", "passed_both"],
      [8, "Concerning ferry schedules", "in_committee"],
    ] as const) {
      bills[`HB ${n}`] = (
        await c.query<{ id: string }>(
          `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                                   title, description, stage, introduced_on, last_action_on, content_hash, changed_at)
           values ($1, $2, $3, 'HB', $4, $5, $6, 'Sets the fares on state ferries.', $7, '2025-03-25', '2026-02-20',
                   '\\x00', now()) returning id`,
          [JID, session, `k379-${t}-lower`, n, `HB ${n}`, title, stage],
        )
      ).rows[0]!.id;
    }
    const hb7 = bills["HB 7"]!;
    await c.query(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash) values
       ($1, 1, '2025-03-25', $2, 'chamber', 'First reading, referred to Transportation.', '\\x01'),
       ($1, 2, '2025-04-09', $2, 'chamber', 'Third reading, passed.', '\\x02'),
       ($1, 3, '2026-02-20', $3, 'chamber', 'Third reading, passed.', '\\x03')`,
      [hb7, `k379-${t}-lower`, `k379-${t}-upper`],
    );
    await c.query(
      `insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal) values ($1, 'Ada Byron', 'primary', 1),
       ($1, 'Grace Hopper', 'cosponsor', 2)`,
      [hb7],
    );
    await c.query(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date) values
       ($1, 'v1', 'Original bill', 1, 'https://example.test/hb7.pdf', '2025-03-25')`,
      [hb7],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    const ids = Object.values(bills);
    // A stored version queues an index_text job for its bill (decision 0448); remove the ones made here.
    await c.query("delete from ingest.jobs where payload->>'bill_id' = any($1::text[])", [ids]);
    for (const table of ["bill_actions", "bill_sponsors", "bill_versions"]) {
      await c.query(`delete from core.${table} where bill_id = any($1::uuid[])`, [ids]);
    }
    await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.jurisdictions where id = $1", [JID]);
  } finally {
    await c.end();
  }
});

const params = (id: string) => Promise.resolve({ state: AB, session: "2025-2026", id });
const html = async (page: Promise<unknown>) => renderToStaticMarkup((await page) as React.ReactElement);
/** The text of every h1 to h3, in document order, each with its level. */
const headings = (markup: string) =>
  [...markup.matchAll(/<h([1-3])[^>]*>([\s\S]*?)<\/h\1>/g)].map((m) => `h${m[1]} ${m[2]!.replace(/<[^>]+>/g, "")}`);
/** The markup of the section head whose h2 says `title`. */
const sectionHead = (markup: string, title: string) => {
  const m = new RegExp(`<div class="section-head"><h2[^>]*>${title}</h2>([\\s\\S]*?)</div>(?=<)`).exec(markup);
  return m ? m[0] : "";
};
const text = (markup: string) => markup.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'").replace(/&amp;/g, "&");

describe("the bill page", () => {
  it("draws the board's head: the number in the line above the title, the lede, Track, and the track", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = await html(BillPage({ params: params("hb-7"), searchParams: Promise.resolve({}) }));
    expect(page).toContain('class="bill-area bill-page"');
    expect(page).toContain('<p class="meta eyebrow"><span class="eyebrow-part"><span class="bill-no">HB 7</span></span>');
    expect(text(page)).toContain("HB 7, 2025-2026 Legislature");
    // K-603 clamps a long title inside the H1 with a span class.
    expect(page).toContain('<h1><span class="bill-title-clamp">Concerning ferry fares</span></h1>');
    // The board's lede, its first sentence, from the bill's introduced day and prime sponsor.
    expect(text(page)).toContain("Introduced March 25, 2025 by Ada Byron.");
    expect(page).toContain("Track this bill");
    expect(page).toContain('aria-label="Stage: Passed both chambers, 6 of 8 steps"');
    expect(page).toContain('<li class="on now" aria-current="step">');
    expect(text(page)).toContain("Not yet");
  });

  it("keeps every section, in the board's order, each head with its source line", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = await html(BillPage({ params: params("hb-7"), searchParams: Promise.resolve({}) }));
    const order = headings(page).filter((h) => !h.startsWith("h3 "));
    expect(order).toEqual([
      "h1 Concerning ferry fares",
      "h2 What it does",
      // K-701 (decision 0682): under the plain-English summary, or where it would be.
      "h2 Ask AI",
      "h2 Where it stands",
      "h2 How your legislators voted",
      "h2 Votes",
      "h2 History",
      "h2 Bill text",
      "h2 Fiscal note",
      // K-471 (decision 0524): after the fiscal note.
      "h2 Who signed in",
    ]);
    for (const title of ["What it does", "Where it stands", "Votes", "History", "Bill text", "Who signed in"]) {
      expect(sectionHead(page, title), title).toMatch(/<p class="source">/);
    }
    // The body is one band stack; Votes is a section in it, on the white band (decision 0636).
    expect(page).toContain('<div class="bands">');
    expect(page).toMatch(/<section class="section" id="votes"/);
    // The aside keeps every panel: weigh in, have your say, sponsors.
    expect(page).toContain("<h3>Sponsors</h3>");
    expect(page).toContain("<h3>Have your say</h3>");
    // K-617 (owner, decision 0643): sponsors sit at the top beside the summary; Weigh in and Have
    // your say moved down beside the history.
    expect(page.indexOf("<h3>Sponsors</h3>")).toBeLessThan(page.indexOf('id="history-h"'));
    expect(page.indexOf("<h3>Have your say</h3>")).toBeGreaterThan(page.indexOf('id="votes-h"'));
  });

  it("keeps the controls: address lookup, history, the text links, and the official text", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = await html(BillPage({ params: params("hb-7"), searchParams: Promise.resolve({}) }));
    expect(page).toContain("Read the full text");
    expect(page).toContain("Official text");
    expect(page).toContain(`/bills/${AB}/2025-2026/hb-7/text?version=`);
    expect(page).toMatch(/<form[^>]*>[\s\S]*?address/i);
    expect(page).toContain("Third reading, passed.");
    expect(page).toContain("3 actions");
    expect(page).toContain("No votes on this bill yet.");
  });

  it("leaves the lede out when the bill has no prime sponsor", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = await html(BillPage({ params: params("hb-8"), searchParams: Promise.resolve({}) }));
    expect(page).not.toContain("bill-lede");
    expect(page).toContain('aria-label="Stage: In committee, 2 of 8 steps"');
  });
});

describe("the text, compare, and embed pages take the bill page's look", () => {
  it("draws the text page in the bill area with its sections", async () => {
    const { default: TextPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/text/page");
    const page = await html(TextPage({ params: params("hb-7"), searchParams: Promise.resolve({}) }));
    expect(page).toContain("bill-area text-page");
    expect(headings(page)[0]).toBe("h1 Concerning ferry fares");
    expect(headings(page)).toContain("h2 Bill text");
    expect(page).toMatch(/<span class="bill-no">HB 7<\/span>/);
  });

  it("draws the comparison in the bill area", async () => {
    const { default: ComparePage } = await import("@/app/(public)/compare/page");
    const page = await html(ComparePage({ searchParams: Promise.resolve({ bills: `${bills["HB 7"]},${bills["HB 8"]}` }) }));
    expect(page).toContain("bill-area compare-page");
    expect(headings(page).slice(0, 2)).toEqual(["h1 Compare bills", "h2 At a glance"]);
    const empty = await html(ComparePage({ searchParams: Promise.resolve({}) }));
    expect(empty).toContain("bill-area compare-page");
  });

  it("keeps the embed card's weigh-in panel", async () => {
    const { default: Card } = await import("@/app/embed/bills/[state]/[session]/[id]/page");
    const page = await html(Card({ params: params("hb-7") }));
    expect(page).toContain('class="embed-card"');
    expect(page).toContain("weigh-in");
  });
});

describe("the bill list", () => {
  const menus: BillFilterMenus = {
    legislatures: [{ value: "wa", label: "Washington" }],
    chambers: [
      { kind: "lower", name: "House" },
      { kind: "upper", name: "Senate" },
    ],
    sessions: [
      { value: "2025-2026", label: "2025-26 session" },
      { value: "2023-2024", label: "2023-24 session" },
    ],
    billTypes: [
      { value: "hb", label: "House bill" },
      { value: "sb", label: "Senate bill" },
    ],
    subjects: [{ value: "Ferries", label: "Ferries" }],
    sponsors: [{ value: "00000000-0000-0000-0000-000000000001", label: "Ada Byron" }],
  };
  const panel = (clearHref: string | null) =>
    renderToStaticMarkup(
      <BillFilterPanel
        filters={parseBillFilters({ state: "wa" }).filters}
        typed={{ from: "", to: "" }}
        errors={[]}
        menus={menus}
        sentence="Washington bills, latest action first."
        clearHref={clearHref}
      >
        <table className="t bill-list" />
      </BillFilterPanel>,
    );

  it("puts the search across the top, the filters in an open fold named Filters, and the list beside them", () => {
    const page = panel("/bills");
    expect(page).toMatch(/^<div class="bill-area bill-browse"><form [^>]*class="bill-filter-form" role="search" aria-label="Filter bills"/);
    expect(page).toContain('<details class="bill-fold" open="" data-fold-on-phone=""><summary>Filters</summary>');
    expect(page.indexOf('class="row bill-search"')).toBeLessThan(page.indexOf("<summary>Filters</summary>"));
    // The list is outside the form (a Track button's own form never nests in it).
    expect(page.indexOf('<section class="list-panel"')).toBeGreaterThan(page.indexOf("</form>"));
  });

  it("keeps every filter, Search, Clear filters, and Sort by", () => {
    const page = panel("/bills");
    expect(page).toContain('<label for="q" class="sr-only">Search bills</label>');
    expect(page).toContain('placeholder="A bill number, such as HB 1427, or words in the title"');
    expect(page).toMatch(/<button class="btn" type="submit">Search<\/button>/);
    for (const label of ["Legislature", "Session", "Chamber", "Type", "Stage", "Topic", "Subject", "Sponsor"]) {
      expect(page, label).toContain(`<span class="label">${label}</span>`);
    }
    expect(page).toContain("Last action from");
    expect(page).toContain("Both chambers");
    expect(page).toContain("Prime or cosponsor");
    expect(page).toContain("Sort by");
    expect(page).toMatch(/<a class="k-quiet" data-keep-scroll="" href="\/bills">Clear filters<\/a>/);
    expect(panel(null)).not.toContain("Clear filters");
  });
});

describe("the stage track", () => {
  it("dates each step from the stage changes and says Not yet for the next one", () => {
    const markup = renderToStaticMarkup(
      <StageTrack
        stage="in_second_chamber"
        abbr="us"
        introducedOn="2025-03-25"
        changes={[
          { from: "introduced", to: "in_committee", occurredOn: "2025-03-25" },
          { from: "in_committee", to: "passed_committee", occurredOn: "2025-04-09" },
          { from: "passed_committee", to: "passed_origin", occurredOn: "2025-04-27" },
          { from: "passed_origin", to: "in_second_chamber", occurredOn: null },
        ]}
      />,
    );
    expect(markup).toMatch(/^<ol class="stage-track" aria-label="Stage: In second chamber, 5 of 8 steps">/);
    expect(markup).toContain('<span class="st-name"><abbr title="A committee approved it. A vote of the full chamber comes next.">Passed committee</abbr></span><span class="st-when">Apr 9, 2025</span>');
    expect(markup).toContain('<li class="on now" aria-current="step"><span class="st-bar" aria-hidden="true"></span><span class="st-name"><abbr title="The other chamber is reviewing it, with its own committees and vote.">In second chamber</abbr></span></li>');
    expect(markup).toContain('<span class="st-name"><abbr title="Both chambers passed it. It goes to the President once they agree on the same text.">Passed both chambers</abbr></span><span class="st-when">Not yet</span>');
    expect(markup).toContain("To the President");
    expect(markup.match(/Not yet/g)).toHaveLength(1);
  });

  it("drops the second-chamber steps in a one-chamber legislature and marks no step on a dead bill", () => {
    const one = renderToStaticMarkup(<StageTrack stage="passed_both" sole="Council" abbr="dc" changes={[]} />);
    expect(one).not.toContain("second chamber");
    expect(one).toContain("Passed the Council");
    expect(one).toContain("6 steps");
    const dead = renderToStaticMarkup(<StageTrack stage="dead" lastLive="in_committee" changes={[]} />);
    expect(dead).not.toContain("aria-current");
    expect(dead).not.toContain("Not yet");
    expect(dead).toContain("2 of 8 steps");
  });

  it("leaves the small stage bar as other pages use it", () => {
    expect(renderToStaticMarkup(<StageBar stage="enacted" />)).toMatch(/^<span class="stage" aria-label="Stage: Enacted">/);
  });
});

describe("the area's stylesheet", () => {
  const own = readFileSync(join(__dirname, "../app/styles/bills.css"), "utf8");
  const k379 = own.slice(own.indexOf("/* K-379"));
  const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

  it("uses only theme tokens for color", () => {
    expect(k379.length).toBeGreaterThan(1000);
    expect(k379.replace(/\/\*[\s\S]*?\*\//g, "")).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i);
  });

  it("draws the band edge to edge without scrolling the page sideways", () => {
    // A sideways-only border image, not a clipped shadow, so open menus are never cut (K-414, K-609).
    expect(css).toMatch(/\.bands > :nth-child\(even\) \{[^}]*border-image: linear-gradient\(var\(--raised\) 0 0\) fill 0 \/ 0 \/ 0 100vmax;/);
  });

  it("stacks the track and the browse columns at phone width and keeps controls 44 px", () => {
    expect(k379).toMatch(/@media \(max-width: 900px\) \{\n  \.stage-track \{ grid-auto-flow: row;/);
    expect(k379).toMatch(/\.bill-fold > summary \{[^}]*min-height: 44px/);
    expect(k379).toMatch(/@media \(min-width: 1121px\) \{\n  \.bill-browse \{ display: grid; grid-template-columns: 270px minmax\(0, 1fr\)/);
  });

  it("never lets a segmented control wrap into a second row", () => {
    expect(k379).not.toMatch(/\.seg[^{]*\{[^}]*(flex-wrap|grid-auto-flow: row|flex-direction: column)/);
  });
});
