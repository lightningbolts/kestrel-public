// K-335 (decision 0407): each legislator's state named, committees and sponsors linked, and the
// people pages fixed (second website review, 2026-12-01: T-N4, T-P9, U-N2, U-S2, T-P8a, L-N6a,
// L-N5a, U-N10, T-P13, T-N5b, T-N7, T-N9c, T-N9d, T-N5a).
//
// One stand-in legislature plays a state: kind 'territory' with an abbreviation no real
// legislature uses, so real rows in a local database never meet these. Its House has three
// members, two Democrats and a Republican; one bill has a Democratic prime sponsor and a
// Republican cosponsor, another only Democrats; one committee has members and no chair.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { districtLabel } from "@/lib/chambers";
import { districtLabel as memberDistrict } from "@/lib/data/people";
import { billsHref, hasFilters, listCacheKey, NO_FILTERS, parseBillFilters, filterSentence } from "@/lib/bill-filters";
import { countBills, listBills } from "@/lib/data/public";
import { ORDER_SORTS } from "@/lib/data/orders";
import { MemberCard } from "@/components/MemberCard";
import type { Member } from "@/lib/data/people";
import { admin, tag, webClient } from "./fixtures";

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

const t = tag();
const XQ = "xq";
const JID = `ocd-jurisdiction/test:k335-${t}/government`;
const PLACE = `Placeland ${t}`;
const LOWER = `k335-${t}-lower`;
const ids: Record<string, string> = {};
let web: Client;

beforeAll(async () => {
  web = await webClient();
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'territory', $2, $3, 'America/Chicago', 'Placeland Legislature')`,
      [JID, PLACE, XQ],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
       values ($1, $2, 'lower', 'House of Representatives', 'Representative', 3)`,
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
      ["d1", "Dana Diaz", "Democratic"],
      ["d2", "Drew Dunn", "Democratic"],
      ["r1", "Robin Reyes", "Republican"],
    ] as const) {
      ids[key] = (
        await c.query<{ id: string }>(
          `insert into core.people (full_name, sort_name) values ($1, $1) returning id`,
          [`${name} ${t}`],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, $3, '2025-01-06')`,
        [ids[key], LOWER, party],
      );
    }
    const bill = async (n: number, cosponsor: string) => {
      const id = (
        await c.query<{ id: string }>(
          `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                                   stage, introduced_on, last_action_on, content_hash, changed_at)
           values ($1, $2, $3, 'HB', $4, $5, 'Concerning sponsors', 'introduced', '2025-02-03', '2025-02-03', '\\x00', now())
           returning id`,
          [JID, ids.session, LOWER, n, `HB ${n}`],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values
         ($1, $2, 'Diaz', 'primary', 1), ($1, $3, 'Other', 'cosponsor', 2)`,
        [id, ids.d1, cosponsor],
      );
      return id;
    };
    ids.bipartisan = await bill(1, ids.r1!);
    ids.oneParty = await bill(2, ids.d2!);
    ids.committee = (
      await c.query<{ id: string }>(
        `insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, 'Housing') returning id`,
        [JID, LOWER],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.committee_members (committee_id, person_id, session_id, role) values
       ($1, $2, $4, 'member'), ($1, $3, $4, 'member')`,
      [ids.committee, ids.d1, ids.r1, ids.session],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await web?.end();
  const c = await admin();
  try {
    const people = [ids.d1, ids.d2, ids.r1].filter(Boolean);
    await c.query("delete from core.committee_members where committee_id = $1", [ids.committee]);
    await c.query("delete from core.committees where jurisdiction_id = $1", [JID]);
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

describe("which state (T-N4, T-P9, U-N2)", () => {
  it("names the state of a U.S. House district", () => {
    expect(districtLabel("congress", "CA-33")).toBe("California's 33rd Congressional District");
    expect(districtLabel("congress", "NY-1")).toBe("New York's 1st Congressional District");
    expect(districtLabel("congress", "AK-AL")).toBe("Alaska, at large");
    expect(memberDistrict({ kind: "congress", district: "CA-33", seatLabel: null })).toBe(
      "California's 33rd Congressional District",
    );
    // A state seat is unchanged.
    expect(districtLabel("lower", "34")).toBe("District 34");
  });

  it("does not repeat the district in parentheses on a member card", () => {
    const m: Member = {
      personId: "0190f0aa-0000-7000-8000-000000000001",
      name: "Pat Lee",
      party: "Democratic",
      chamberId: "us-lower",
      chamberName: "House of Representatives",
      jurisdictionId: "ocd-jurisdiction/country:us/government",
      memberTitle: "Representative",
      kind: "congress",
      district: "CA-33",
      seatLabel: null,
      title: null,
      imageUrl: null,
      contact: {},
      links: [],
      since: "2021-01-03",
      adapter: null,
      asOf: null,
      timeZone: "America/New_York",
    };
    const html = renderToStaticMarkup(<MemberCard member={m} committees={[{ committeeId: "c1", name: "Rules", role: "member", chamberName: null, adapter: null }]} votes={[]} />);
    expect(html).not.toContain("(D-");
    expect(html).toContain("California&#x27;s 33rd Congressional District");
    // Committee names are names, styled like a person's link (L-N6a).
    expect(html).toMatch(/<a class="person-link" href="\/committees\/c1">Rules<\/a>/);
  });

  it("renders the legislature's name on a state legislator's page", async () => {
    const { default: PersonPage } = await import("@/app/(public)/people/[id]/page");
    const html = renderToStaticMarkup(
      (await PersonPage({ params: Promise.resolve({ id: ids.d1! }), searchParams: Promise.resolve({}) })) as React.ReactElement,
    );
    expect(html).toContain(PLACE);
  });
});

describe("the bipartisan filter (U-S2)", () => {
  it("parses, keeps, and writes the filter", () => {
    const { filters } = parseBillFilters({ bipartisan: "1" });
    expect(filters.bipartisan).toBe(true);
    expect(parseBillFilters({}).filters.bipartisan).toBe(false);
    expect(parseBillFilters({ bipartisan: "yes" }).filters.bipartisan).toBe(false);
    expect(hasFilters(filters)).toBe(true);
    expect(billsHref(filters)).toBe("/bills?bipartisan=1");
    expect(listCacheKey(filters, null)).not.toEqual(listCacheKey(NO_FILTERS, null));
    expect(filterSentence(filters, {}, null)).toContain("with Democratic and Republican sponsors");
  });

  it("lists a bill with a D prime sponsor and an R cosponsor, not one with only Democrats", async () => {
    const f = { abbrs: [XQ], sponsors: [ids.d1!], bipartisan: true };
    const rows = await listBills(web, { ...f, limit: 10 });
    expect(rows.map((r) => r.id)).toEqual([ids.bipartisan]);
    expect(await countBills(web, f)).toBe(1);
    const all = await listBills(web, { abbrs: [XQ], sponsors: [ids.d1!], limit: 10 });
    expect(all.map((r) => r.id).sort()).toEqual([ids.bipartisan, ids.oneParty].sort());
  });

  it("links the profile's figure to the member's bipartisan bills", () => {
    const page = read("app/(public)/people/[id]/page.tsx");
    expect(page).toMatch(/bipartisan: "1"/);
  });
});

describe("names and links (T-P8a, L-N6a, L-N5a, U-N10, T-P13, T-N5b)", () => {
  it("styles committee names as names everywhere they are listed", () => {
    for (const path of [
      "app/(public)/people/(index)/page.tsx",
      "app/(public)/people/[id]/page.tsx",
      "app/(public)/hearings/page.tsx",
      "app/(public)/(home)/page.tsx",
      "components/MemberCard.tsx",
    ]) {
      expect(read(path)).toMatch(/<Link (?=[^>]*className="person-link")[^>]*href=\{`\/committees\//);
    }
  });

  it("names Congress the one way", () => {
    expect(read("lib/data/directory.ts")).not.toContain("U.S. Congress");
  });

  it("labels the hearings button column and uses a small button", () => {
    const page = read("app/(public)/hearings/page.tsx");
    expect(page).toMatch(/<th role="columnheader">\s*<span className="sr-only">/);
    expect(page).toContain('className="btn small"');
  });

  it("links the home page's votes section to /votes", () => {
    const home = read("app/(public)/(home)/page.tsx");
    const votes = home.slice(home.indexOf('id="votes"'), home.indexOf("</section>", home.indexOf('id="votes"')));
    expect(votes).toContain('href="/votes"');
  });

  it("clamps long bill titles and cites the Offices panel's source", () => {
    const page = read("app/(public)/people/[id]/page.tsx");
    expect(page).toMatch(/className="clamp-2" title=\{b\.title\}/);
    const offices = page.slice(page.indexOf("<h3>Offices</h3>"));
    expect(offices).toMatch(/<SourceLine sources=\{source\}/);
  });
});

describe("orders and committees (T-N7, T-N9c, T-N9d, T-N5a, T-N5b)", () => {
  it("writes the title sort like the others", () => {
    expect(ORDER_SORTS.find((s) => s.value === "title")?.label).toBe("Title, A to Z");
  });

  it("ends the order page's crumbs at the order and cites the text's read", () => {
    const page = read("app/(public)/executive-orders/[state]/[number]/page.tsx");
    expect(page).toMatch(/<\/Link> \/\{" "\}\s*Executive Order \{o\.number\}\s*<\/>/);
    expect(page).toContain("textFetchedAt");
  });

  it("names places through the place-name helpers", () => {
    expect(read("app/(public)/executive-orders/page.tsx")).toMatch(/from "@\/lib\/congress"/);
    expect(read("app/(public)/committees/[id]/page.tsx")).toContain("placeLabel(");
  });

  it("says the chair is ringed only when a seat is the chair", async () => {
    const { default: CommitteePage } = await import("@/app/(public)/committees/[id]/page");
    const html = renderToStaticMarkup(
      (await CommitteePage({ params: Promise.resolve({ id: ids.committee! }) })) as React.ReactElement,
    );
    expect(html).toContain("2 of 3 members sit on this");
    expect(html).not.toContain("chair is ringed");
    // The empty hearings list still says when Kestrel last read the legislature.
    const aside = html.slice(html.indexOf("Upcoming hearings"));
    expect(aside).toContain('class="source"');
  });
});

describe("the bipartisan filter's scope", () => {
  it("needs a legislature or a sponsor", async () => {
    const { checkFilters } = await import("@/lib/bill-filters");
    const f = parseBillFilters({ bipartisan: "1" }).filters;
    expect(checkFilters(f, { abbrs: ["wa"] }).bipartisan).toBe(false);
    expect(checkFilters({ ...f, abbrs: ["wa"] }, { abbrs: ["wa"] }).bipartisan).toBe(true);
    expect(checkFilters({ ...f, sponsors: ["0190f0aa-0000-7000-8000-000000000001"] }, { abbrs: [] }).bipartisan).toBe(true);
  });
});
