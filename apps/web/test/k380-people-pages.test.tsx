// K-380 (decision 0447): the people, legislator, your-legislators, committee, finder, and civic pages
// in the redesign's layout, from the Person and Civic boards. Sections are told apart by space and a
// white band, tables lose their boxes, and every heading, source line, and control the page had is
// still there, in the same order, with the same words.
//
// One stand-in legislature plays a state: kind 'territory' with an abbreviation no real legislature
// uses, so real rows in a local database never meet these. Its House has two members on one
// committee; one has a sponsored bill, contact details, and scores.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import type { DistrictChoice } from "@/lib/data/districts";
import type { Member } from "@/lib/data/people";
import { admin, tag } from "./fixtures";
import { siteCss } from "./k377-css";

const page = vi.hoisted(() => ({ choice: null as unknown, members: [] as unknown[] }));
// The directory's filters are a client component that reads the router; outside the app it gets a
// stand-in, and everything else from next/navigation stays real.
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {}, refresh: () => {} }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/people",
}));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => {
  const real = await orig<typeof import("@/lib/data/reps")>();
  const emptyGrid = () => ({ votes: [], casts: new Map(), total: 0, skipped: 0, older: null, sources: [] });
  return {
    ...real,
    readDistrictCookie: async () => page.choice,
    // The members come from the district cookie; the fixture stands in for the finder's lookup.
    yourLegislators: async () => ({
      members: page.members, state: page.members, federal: [], committees: new Map(), votes: [],
      stateGrid: emptyGrid(), federalGrid: emptyGrid(), stateSources: [], federalSources: [], mapsAsOf: null,
      stateName: "Test", stateZone: "America/Los_Angeles", federalZone: "America/New_York", chamberNames: {},
    }),
  };
});

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

const t = tag();
// The stand-in's two-letter code: the first free one of the j pool, from a letter set by the run's
// tag. k427 draws from the same pool, and one shared code broke the unique index on (abbr, kind)
// and stopped a deploy (K-986). The x pool was shared too: another file holding the same code made
// the civic page, the people list, and the reps page show that file's legislature.
let XK = "";
const JID = `ocd-jurisdiction/test:k380-${t}/government`;
const PLACE = `Bandland ${t}`;
const LOWER = `k380-${t}-lower`;
const ids: Record<string, string> = {};

/** The text of every h1 to h3 in order, tags stripped. */
function headings(html: string): string[] {
  return [...html.matchAll(/<(h[1-3])\b[^>]*>([\s\S]*?)<\/\1>/g)].map((m) => `${m[1]} ${m[2]!.replace(/<[^>]+>/g, "")}`);
}

/** The opening tag of the section whose heading has this id. */
function sectionTag(html: string, headingId: string): string {
  const at = html.indexOf(`aria-labelledby="${headingId}"`);
  expect(at, headingId).toBeGreaterThan(-1);
  return html.slice(html.lastIndexOf("<section", at), html.indexOf(">", at) + 1);
}

/** The markup of the section whose heading has this id, to its closing tag. */
function section(html: string, headingId: string): string {
  const start = html.lastIndexOf("<section", html.indexOf(`aria-labelledby="${headingId}"`));
  let depth = 0;
  const re = /<\/?section\b/g;
  re.lastIndex = start;
  for (let m = re.exec(html); m; m = re.exec(html)) {
    depth += m[0] === "<section" ? 1 : -1;
    if (depth === 0) return html.slice(start, m.index + "</section>".length);
  }
  return html.slice(start);
}

async function render(el: unknown): Promise<string> {
  return renderToStaticMarkup((await el) as React.ReactElement);
}

beforeAll(async () => {
  const c = await admin();
  try {
    const offset = Number.parseInt(t.slice(0, 2), 16) % 26;
    for (let i = 0; i < 26 && !XK; i++) {
      const code = `j${String.fromCharCode(97 + ((offset + i) % 26))}`;
      // Any kind holding the code would share these pages, so skip it too.
      if ((await c.query("select 1 from core.jurisdictions where abbr = $1", [code])).rowCount) continue;
      try {
        await c.query(
          `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
           values ($1, 'territory', $2, $3, 'America/Chicago', 'Bandland Legislature')`,
          [JID, PLACE, code],
        );
        XK = code;
      } catch (error) {
        // Another file took the code between the check and the insert: try the next one.
        if ((error as { code?: string }).code !== "23505") throw error;
      }
    }
    if (!XK) throw new Error("No free two-letter test legislature code.");
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
       values ($1, $2, 'lower', 'House of Representatives', 'Representative', 2)`,
      [LOWER, JID],
    );
    ids.session = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-06') returning id`,
        [JID],
      )
    ).rows[0]!.id;
    for (const [key, name, party] of [
      ["d1", "Nora Banks", "Democratic"],
      ["r1", "Reed Hale", "Republican"],
    ] as const) {
      ids[key] = (
        await c.query<{ id: string }>(
          `insert into core.people (full_name, sort_name, contact, links) values ($1, $1, $2, $3) returning id`,
          [
            `${name} ${t}`,
            JSON.stringify(
              key === "d1" ? { email: "nora@example.org", offices: [{ address: "Room 336, Capitol", voice: "555-0100" }] } : {},
            ),
            JSON.stringify(key === "d1" ? [{ url: "https://example.org/nora" }] : []),
          ],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, $3, '2025-01-06')`,
        [ids[key], LOWER, party],
      );
    }
    ids.bill = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                                 stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', 1, 'HB 1', 'Concerning band halls', 'in_committee', '2025-02-03', '2025-02-03', '\\x00', now())
         returning id`,
        [JID, ids.session, LOWER],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, 'Banks', 'primary', 1)`,
      [ids.bill, ids.d1],
    );
    // One roll call on HB 1, so the voting record shows its filters and search.
    ids.vote = (
      await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                 record_kind, result, reported_counts, counts_match, source_key)
         values ($1, $2, $3, '2025-03-01', 'Final passage', 'passage', 'majority_elected', 'roll_call',
                 'pass', '{"aye": 1, "nay": 1}', true, $4) returning id`,
        [ids.session, LOWER, ids.bill, `k380-${t}-vote`],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote) values
       ($1, $2, 'Banks', 'aye', 'Democratic', '1'), ($1, $3, 'Hale', 'nay', 'Republican', '2')`,
      [ids.vote, ids.d1, ids.r1],
    );
    ids.committee = (
      await c.query<{ id: string }>(
        `insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, 'Music') returning id`,
        [JID, LOWER],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.committee_members (committee_id, person_id, session_id, role) values
       ($1, $2, $4, 'chair'), ($1, $3, $4, 'member')`,
      [ids.committee, ids.d1, ids.r1, ids.session],
    );
    ids.model = (
      await c.query<{ id: string }>(
        `insert into ml.models (name, version, trained_at) values ($1, '1', '2026-11-30T12:00:00Z') returning id`,
        [`k380-${t}`],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into ml.legislator_scores (person_id, session_id, model_id, ideal_point, party_unity, missed_vote_rate, bipartisan_cosponsor_rate)
       values ($1, $2, $3, -0.42, 0.95, 0.02, 0.3)`,
      [ids.d1, ids.session, ids.model],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    const people = [ids.d1, ids.r1].filter(Boolean);
    await c.query("delete from ml.legislator_scores where model_id = $1", [ids.model]);
    await c.query("delete from ml.models where id = $1", [ids.model]);
    await c.query("delete from core.committee_members where committee_id = $1", [ids.committee]);
    await c.query("delete from core.committees where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.vote_casts where vote_id = $1", [ids.vote]);
    await c.query("delete from core.votes where id = $1", [ids.vote]);
    await c.query("delete from core.bill_sponsors where bill_id = $1", [ids.bill]);
    await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.person_roles where person_id = any($1::uuid[])", [people]);
    await c.query("delete from core.people where id = any($1::uuid[])", [people]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.jurisdictions where id = $1", [JID]);
  } finally {
    await c.end();
  }
});

describe("the legislator page (Person board)", () => {
  let html: string;
  beforeAll(async () => {
    const { default: PersonPage } = await import("@/app/(public)/people/[id]/page");
    html = await render(PersonPage({ params: Promise.resolve({ id: ids.d1! }), searchParams: Promise.resolve({}) }));
  });

  it("keeps the headings in the board's order", () => {
    expect(headings(html)).toEqual([
      `h1 Nora Banks ${t}`,
      "h2 Scores",
      "h2 Bills sponsored",
      "h3 Committees",
      "h3 Offices",
      "h2 Ask AI",
      "h2 Voting record",
    ]);
  });

  it("keeps the scores in the first band, with the session in the head and the source under the figures", () => {
    expect(html).toContain('<div class="bands">');
    expect(sectionTag(html, "scores-h")).toContain('class="pp-sec"');
    expect(sectionTag(html, "scores-h")).not.toContain("pp-band");
    const scores = section(html, "scores-h");
    expect(scores).toMatch(/<h2 id="scores-h">Scores<\/h2><span class="note">2025-2026 Legislature<\/span>/);
    expect(scores).toContain('class="pp-stats"');
    for (const label of [
      "Missed votes",
      "Voted with party",
      "Bills with a cosponsor from the other party",
      "Voting spectrum score in this chamber",
    ]) {
      expect(scores).toContain(`<span>${label}</span>`);
    }
    // Every figure still links to the roll calls or bills behind it.
    expect(scores.match(/<b><a href="[^"]+">/g)?.length).toBe(4);
    expect(scores).toMatch(/<p class="source">[^<]*Kestrel roll-call analysis\.<\/p><\/section>$/);
  });

  it("lays the bills beside a 300 px aside, then the voting record on its own band", () => {
    expect(html).toContain('class="aside-layout pp-cols"');
    const bills = section(html, "bills-h");
    expect(bills).toMatch(/<h2 id="bills-h">Bills sponsored<\/h2><span class="note">Latest action first<\/span>/);
    expect(bills).toContain('class="scroll-x pp-flat"');
    expect(bills).not.toContain('class="box scroll-x"');
    expect(bills).toContain('class="source"');
    const votes = section(html, "votes-h");
    expect(sectionTag(html, "votes-h")).toContain("band-main");
    expect(votes).toContain('class="section pp-sub band-main"');
    expect(html).toContain('<aside class="aside">');
  });

  it("keeps every control the Person board lists: Follow, email, call, website, the record's filters and search", () => {
    // A div, because Follow's menu is a <div> and a <p> cannot hold one (K-922).
    expect(html).toMatch(/<div class="row pp-contact">/);
    expect(html).toMatch(/>Follow<\/a>/);
    expect(html).toContain('href="mailto:nora@example.org"');
    expect(html).toContain(">Email nora@example.org</a>");
    expect(html).toContain('href="tel:5550100"');
    expect(html).toMatch(/<a class="btn" href="https:\/\/example.org\/nora" rel="noopener">Official website<\/a>/);
    const votes = section(html, "votes-h");
    expect(votes).toContain(">Voting record</h2>");
    expect(votes).toContain('<label for="vq" class="label-inline mb-0">Bill number or title words</label>');
    expect(votes).toMatch(/<button class="btn" type="submit">Search<\/button>/);
  });

  it("keeps the aside's committees and offices, each with its source", () => {
    // The voting record now follows the aside on its own band (K-609), so the aside ends at its tag.
    const start = html.indexOf('<aside class="aside">');
    const aside = html.slice(start, html.indexOf("</aside>", start) + "</aside>".length);
    expect(aside).toContain(`href="/committees/${ids.committee}">Music</a>`);
    expect(aside).toContain("Room 336, Capitol");
    expect(aside.match(/class="source"/g)?.length).toBe(2);
  });
});

describe("the civic page (Civic board)", () => {
  let html: string;
  beforeAll(async () => {
    const { default: CivicPage } = await import("@/app/(public)/civic/page");
    html = await render(CivicPage({ searchParams: Promise.resolve({ state: XK }) }));
  });

  it("keeps the headings in the board's order", () => {
    expect(headings(html)).toEqual([
      "h1 Civic tools",
      "h2 Contact your legislators",
      "h2 Testify or comment on a bill",
      "h2 Voting",
      `h2 How a bill becomes law in ${PLACE}`,
      "h2 Deadlines, 2025-2026 Legislature",
    ]);
  });

  it("alternates white bands as the board does, with no boxes", () => {
    expect(sectionTag(html, "contact-h")).toContain('class="pp-sec pp-band"');
    expect(sectionTag(html, "testify-h")).toContain('class="pp-sec"');
    expect(sectionTag(html, "voting-h")).toContain('class="pp-sec pp-band"');
    expect(sectionTag(html, "how-h")).toContain('class="pp-sec"');
    expect(sectionTag(html, "deadlines-h")).toContain('class="pp-sec pp-band"');
    expect(html).not.toContain('class="box pad"');
    expect(html).not.toContain("deflist");
  });

  it("uses the live page's own words, as the board does", () => {
    const words = [
      '<a href="/reps#how-it-works">Type your address</a> to find your legislators and how to reach them.',
      "All hearings in the next 7 days",
      "No public hearings are scheduled in the next 7 days.",
      "<dt>Sign up to testify</dt>",
      "<dt>Comment on a bill</dt>",
      "<dt>Register to vote or check your registration</dt>",
      "<dt>Find your ballot and voters&#x27; guide</dt>",
      "<dt>Your election office</dt>",
      "Each bill moves through these stages:",
      "A session cutoff is the date a bill must clear a stage to stay alive for the session.",
      "The cutoff dates for this session are not entered yet.",
    ];
    for (const w of words) expect(html).toContain(w);
  });

  it("numbers the stages over a stage bar each, the bar hidden from screen readers", () => {
    const how = section(html, "how-h");
    expect(how).toContain('<ol class="pp-steps">');
    const items = how.match(/<li>[\s\S]*?<\/li>/g) ?? [];
    expect(items.length).toBeGreaterThan(4);
    items.forEach((li, i) => {
      expect(li).toContain('<span class="pips" aria-hidden="true">');
      expect(li.match(/class="pip on"/g)?.length).toBe(i + 1);
    });
  });

  it("keeps the source lines under Testify and Deadlines", () => {
    expect(section(html, "testify-h")).toContain('class="source"');
    expect(section(html, "deadlines-h")).toContain('class="source"');
  });
});

describe("the committee page", () => {
  it("uses the Person board's columns, an unboxed table, and the chart without a box", async () => {
    const { default: CommitteePage } = await import("@/app/(public)/committees/[id]/page");
    const html = await render(CommitteePage({ params: Promise.resolve({ id: ids.committee! }) }));
    expect(headings(html)).toEqual(["h1 Music", "h2 Members", "h3 Upcoming hearings", "h2 Ask AI", "h2 Members in the chamber"]);
    expect(html).toContain('class="bands"');
    expect(html).toContain('class="aside-layout pp-cols"');
    const members = section(html, "members-h");
    expect(members).toContain('class="scroll-x pp-flat"');
    expect(members).toContain('class="source"');
    expect(sectionTag(html, "chamber-h")).toContain("band-main");
    expect(sectionTag(html, "chamber-h")).toContain('class="pp-sub band-main"');
    expect(section(html, "chamber-h")).not.toContain('class="box pad"');
  });
});

describe("the people list", () => {
  it("puts the makeup chart on a white band and the list, unboxed, in a plain section", async () => {
    const { default: PeoplePage } = await import("@/app/(public)/people/(index)/page");
    const html = await render(PeoplePage({ searchParams: Promise.resolve({ leg: XK }) }));
    expect(sectionTag(html, "makeup-h")).toContain('class="pp-sec pp-band"');
    expect(section(html, "makeup-h")).not.toContain('class="box pad"');
    expect(html).toContain('<div class="pp-sec"><div class="box filters people-filters"');
    // The directory keeps its filters and its order menu.
    expect(html).toContain('aria-label="Filter the directory"');
    expect(html).toContain("Sort by");
    expect(html).toContain('<div class="scroll-x pp-flat"><table class="t stack people-list">');
  });
});

describe("your legislators", () => {
  it("alternates the member cards and the vote tables on white bands", async () => {
    const { default: RepsPage } = await import("@/app/(public)/reps/(index)/page");
    page.choice = {
      stateAbbr: XK,
      districts: [{ kind: "lower", code: "1" }],
    } as unknown as DistrictChoice;
    page.members = [
      {
        personId: ids.d1!, name: `Nora Banks ${t}`, party: "Democratic", chamberId: LOWER, chamberName: "House of Representatives",
        jurisdictionId: JID, memberTitle: "Representative", kind: "lower", district: "1", seatLabel: null, title: null,
        imageUrl: null, contact: {}, links: [], since: "2025-01-06", adapter: null, asOf: null, timeZone: "America/Chicago",
      } satisfies Member,
    ];
    const html = await render(RepsPage({ searchParams: Promise.resolve({}) }));
    page.choice = null;
    expect(headings(html).filter((h) => h.startsWith("h2"))).toEqual([
      "h2 In the legislature",
      "h2 In Congress",
      "h2 How they voted this session",
      "h2 How your members of Congress voted",
      "h2 On the bills you track",
      "h2 How the lookup works",
    ]);
    expect(sectionTag(html, "state-h")).toContain('class="pp-sec"');
    expect(sectionTag(html, "state-votes-h")).toContain('class="pp-sec"');
    expect(sectionTag(html, "federal-h")).toContain('class="pp-sec pp-band"');
    expect(sectionTag(html, "federal-votes-h")).toContain('class="pp-sec pp-band"');
    expect(sectionTag(html, "mine-h")).toContain('class="pp-sec"');
    expect(html).toContain('<article class="rep-card">');
    expect(html).toContain(">Use a different address</button>");
  });

  it("draws the two vote grids and the reader's record without boxes", () => {
    for (const f of ["components/VoteGridTable.tsx", "components/MyRecordTable.tsx"]) {
      expect(read(f)).toContain('className="grid-scroll scroll-x pp-flat"');
      expect(read(f)).not.toContain("box grid-scroll");
    }
  });
});

describe("the finder", () => {
  it("permanently redirects /find to /reps and keeps the query", async () => {
    const { GET } = await import("@/app/(public)/find/route");
    const res = await GET(new Request("https://kestrel.test/find?state=wa&q=x"));
    expect(res.status).toBe(308);
    expect(res.headers.get("location")).toBe("/reps?state=wa&q=x");
  });
});

describe("the area's stylesheet", () => {
  const css = read("app/styles/people.css");
  const site = siteCss();

  it("uses only the tokens, never a color of its own", () => {
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b/i);
    expect(css).not.toMatch(/\brgb\(|\bhsl\(/);
  });

  it("carries a band the full width without widening the page", () => {
    expect(site).toContain(
      ".pp-band { background: var(--raised); border-image: linear-gradient(var(--raised) 0 0) fill 0 / 0 / 0 100vmax; }",
    );
    expect(site).toContain(".pp-sec { padding-top: var(--section-gap); padding-bottom: var(--section-gap); }");
  });

  it("sets the board's columns, figures, and steps, each folding at 900 px", () => {
    expect(css).toContain(".aside-layout.pp-cols { grid-template-columns: minmax(0, 1fr) 300px; gap: 72px; }");
    expect(css).toContain(".pp-stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 40px; margin-top: 36px; }");
    expect(css).toContain(".pp-steps { list-style: none;");
    const narrow = css.slice(css.indexOf("@media (max-width: 900px)"));
    expect(narrow).toContain(".aside-layout.pp-cols { grid-template-columns: minmax(0, 1fr); gap: 48px; }");
    expect(narrow).toContain(".pp-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 28px; }");
    expect(narrow).toContain(".pp-steps { grid-template-columns: repeat(2, minmax(0, 1fr)); }");
  });
});
