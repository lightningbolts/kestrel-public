// Bill list filters and sorts (K-31, docs/decisions/0044-bill-filters.md; K-49,
// docs/decisions/0059-more-bill-filters.md): the query string is
// parsed into closed values, checked against what the database offers, and only then made into a
// cache key; each sort pages by keyset through every bill once; each filter keeps the right
// bills; and every order is served by an index, so a deep page costs no more than the first.
import type { Client, ClientBase } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  andList,
  checkFilters,
  droppedMessages,
  filterHref,
  filterSentence,
  listCacheKey,
  NO_FILTERS,
  parseBillFilters,
  parseDay,
  parseSubjects,
  BILL_TOPICS,
  topicOptions,
  topicQuery,
  type BillSort,
} from "@/lib/bill-filters";
import { filterMenus } from "@/lib/data/bill-filters";
import { countBills, jurisdiction, listBills, type BillListFilters, type BillListRow } from "@/lib/data/public";
import { keysetPage } from "@/lib/paging";
import { admin, tag, webClient } from "./fixtures";

const SPONSOR = "0190f3c2-0000-7000-8000-00000000abcd";
const SPONSOR2 = "0190f3c2-0000-7000-8000-00000000abce";

describe("parsing the query string", () => {
  it("keeps only known sorts, chambers, and stages", () => {
    const f = parseBillFilters({
      sort: "number",
      chamber: "upper",
      stage: "enacted",
    }).filters;
    expect(f).toMatchObject({
      sort: "number",
      chamber: "upper",
      stages: ["enacted"],
    });
    const junk = parseBillFilters({
      sort: "random()",
      chamber: "joint",
      stage: "dead",
    }).filters;
    expect(junk).toMatchObject({ sort: "latest", chamber: null, stages: [] });
  });

  it("keeps only known bill types, by their slug, and the any-role switch", () => {
    expect(parseBillFilters({ type: "joint-resolution" }).filters.billTypes).toEqual(["joint resolution"]);
    expect(parseBillFilters({ type: "BILL" }).filters.billTypes).toEqual(["bill"]);
    expect(parseBillFilters({ type: "joint resolution" }).filters.billTypes).toEqual([]);
    expect(parseBillFilters({ type: "law" }).filters.billTypes).toEqual([]);
    expect(parseBillFilters({ role: "any" }).filters.sponsorRole).toBe("any");
    expect(parseBillFilters({ role: "requester" }).filters.sponsorRole).toBe("primary");
    // Cosponsor only: the bills behind a member's cosponsored count on /people (Neon N-05).
    expect(parseBillFilters({ role: "cosponsor" }).filters.sponsorRole).toBe("cosponsor");
    for (const sort of ["earliest", "oldest", "title", "title-desc"] as const) {
      expect(parseBillFilters({ sort }).filters.sort).toBe(sort);
    }
  });

  it("keeps only known topics, in any case", () => {
    expect(parseBillFilters({ topic: "Education" }).filters.topics).toEqual(["education"]);
    expect(parseBillFilters({ topic: "astrology" }).filters.topics).toEqual([]);
    expect(topicQuery("education")).toContain("school");
    expect(topicQuery("astrology")).toBeNull();
    expect(topicQuery(null)).toBeNull();
    // The menu adds "Any topic" itself.
    expect(topicOptions()[0]).toEqual({ value: "agriculture", label: "Agriculture" });
    expect(new Set(BILL_TOPICS.map((t) => t.value)).size).toBe(BILL_TOPICS.length);
  });

  it("reads a session as a plain identifier", () => {
    for (const id of ["2025-2026", "119", "2024rs", "57th-1st-regular", "2024S2", "20252026 Special Session 1"]) {
      expect(parseBillFilters({ session: id }).filters.session).toBe(id);
    }
    for (const id of ["../2025", "-1", "x".repeat(81), "'; drop", "<script>"]) {
      expect(parseBillFilters({ session: id }).filters.session).toBeNull();
    }
  });

  it("reads a legislature as a two-letter code and a sponsor as an id", () => {
    expect(parseBillFilters({ state: "WA" }).filters.abbrs).toEqual(["wa"]);
    expect(parseBillFilters({ state: "wash" }).filters.abbrs).toEqual([]);
    expect(parseBillFilters({ state: "w'" }).filters.abbrs).toEqual([]);
    expect(parseBillFilters({ sponsor: SPONSOR.toUpperCase() }).filters.sponsors).toEqual([SPONSOR]);
    expect(parseBillFilters({ sponsor: "Jane Doe" }).filters.sponsors).toEqual([]);
  });

  it("reads several values from one comma-separated parameter, or a repeated one", () => {
    const f = parseBillFilters({
      state: "wa,OR,wash,wa",
      type: "resolution,bill,law",
      stage: "enacted,in_committee,dead",
      topic: "taxes,Housing",
      sponsor: `${SPONSOR2},nobody,${SPONSOR}`,
    }).filters;
    expect(f.abbrs).toEqual(["wa", "or"]);
    // Closed sets come back in their menu's order, so one choice gives one address.
    expect(f.billTypes).toEqual(["bill", "resolution"]);
    expect(f.stages).toEqual(["in_committee", "enacted"]);
    expect(f.topics).toEqual(["housing", "taxes"]);
    expect(f.sponsors).toEqual([SPONSOR2, SPONSOR]);
    const repeated = parseBillFilters({
      state: ["or", "wa"],
      q: `  ${"x".repeat(300)} `,
    }).filters;
    expect(repeated.abbrs).toEqual(["or", "wa"]);
    expect(repeated.q).toHaveLength(200);
    // At most 20 values of one filter.
    const states = Array.from({ length: 30 }, (_, i) => String.fromCharCode(97 + (i % 26)) + String.fromCharCode(97 + Math.floor(i / 26)));
    expect(parseBillFilters({ state: states.join(",") }).filters.abbrs).toHaveLength(20);
  });

  it("separates several subjects with a bar, so a subject may hold a comma", () => {
    // An old link to one subject with a comma still names that one subject.
    expect(parseBillFilters({ subject: "Taxation, property" }).filters.subjects).toEqual(["Taxation, property"]);
    expect(parseBillFilters({ subject: "Taxation, property|Housing| |Housing" }).filters.subjects).toEqual([
      "Taxation, property",
      "Housing",
    ]);
    expect(parseBillFilters({ subject: ["Taxation", "Housing"] }).filters.subjects).toEqual(["Taxation", "Housing"]);
    expect(parseSubjects("x".repeat(121))).toEqual([]);
  });

  it("reads real days in two forms and names a bad one", () => {
    expect(parseDay("2026-03-05")).toBe("2026-03-05");
    expect(parseDay("3/5/2026")).toBe("2026-03-05");
    expect(parseDay("2026-2-28")).toBe("2026-02-28");
    expect(parseDay("2026-02-30")).toBeNull();
    expect(parseDay("2024-02-29")).toBe("2024-02-29");
    expect(parseDay("1776-07-04")).toBeNull();
    expect(parseDay("yesterday")).toBeNull();
    const bad = parseBillFilters({ from: "2026-02-30", to: "3/1/2026" });
    expect(bad.filters).toMatchObject({ from: null, to: "2026-03-01" });
    expect(bad.typed.from).toBe("2026-02-30");
    expect(bad.errors).toEqual(["Check this date: 2026-02-30."]);
  });

  it("drops a range that ends before it starts, and says why", () => {
    const p = parseBillFilters({ from: "2026-04-01", to: "2026-03-01" });
    expect(p.filters).toMatchObject({ from: null, to: null });
    expect(p.errors).toEqual(["The From date is after the To date."]);
  });
});

describe("checking filters against the database", () => {
  const choices = {
    abbrs: ["us", "or", "wa"],
    chambers: ["lower", "upper"],
    subjects: ["Housing", "Taxation", "Taxation, property"],
    sessions: ["2025-2026"],
    billTypes: ["bill", "resolution"],
  };
  const parse = (sp: Record<string, string>) => checkFilters(parseBillFilters(sp).filters, choices);

  it("keeps a session only of one chosen legislature, and a bill type only where bills have it", () => {
    expect(parse({ state: "wa", session: "2025-2026" }).session).toBe("2025-2026");
    expect(parse({ state: "wa", session: "2023-2024" }).session).toBeNull();
    expect(parse({ session: "2025-2026" }).session).toBeNull();
    expect(parse({ state: "wa,or", session: "2025-2026" }).session).toBeNull();
    expect(parse({ type: "resolution" }).billTypes).toEqual(["resolution"]);
    expect(parse({ type: "memorial" }).billTypes).toEqual([]);
    expect(parse({ type: "memorial,resolution" }).billTypes).toEqual(["resolution"]);
  });

  it("says which session or bill types it dropped", () => {
    const say = (sp: Record<string, string>, names: string[]) => {
      const parsed = parseBillFilters(sp).filters;
      return droppedMessages(parsed, checkFilters(parsed, choices), names);
    };
    expect(say({ state: "wa", session: "2025-2026", type: "bill" }, ["Washington"])).toEqual([]);
    expect(say({ state: "wa", session: "2023-2024" }, ["Washington"])).toEqual([
      "Washington has no bills in a session called 2023-2024.",
    ]);
    expect(say({ session: "2023-2024" }, [])).toEqual(["Choose a legislature to see session 2023-2024."]);
    expect(say({ state: "or,wa", session: "2025-2026" }, ["Oregon", "Washington"])).toEqual([
      "Choose one legislature to see session 2025-2026.",
    ]);
    expect(say({ state: "wa", type: "joint-memorial" }, ["Washington"])).toEqual(["Kestrel has no joint memorials in Washington."]);
    expect(say({ type: "memorial" }, [])).toEqual(["Kestrel has no memorials."]);
    expect(say({ state: "or,wa", type: "memorial,petition,bill" }, ["Oregon", "Washington"])).toEqual([
      "Kestrel has no memorials or petitions in Oregon or Washington.",
    ]);
  });

  it("drops a legislature with no bills, and a subject or chamber it does not offer", () => {
    expect(parse({ state: "zz", subject: "Taxation" })).toMatchObject({
      abbrs: [],
      subjects: [],
    });
    expect(parse({ state: "wa", subject: "Taxation" })).toMatchObject({
      abbrs: ["wa"],
      subjects: ["Taxation"],
    });
    expect(parse({ state: "wa", subject: "Made up" }).subjects).toEqual([]);
    expect(parse({ state: "wa", subject: "Taxation, property" }).subjects).toEqual(["Taxation, property"]);
    expect(checkFilters({ ...NO_FILTERS, abbrs: ["wa"], chamber: "upper" }, { abbrs: ["wa"], chambers: [] }).chamber).toBeNull();
    // With no legislature, a chamber means that kind of chamber in every legislature.
    expect(parse({ chamber: "lower" }).chamber).toBe("lower");
  });

  it("keeps the known values of several, in menu order", () => {
    const f = parse({
      state: "wa,zz,us",
      subject: "Taxation|Made up|Housing",
      sponsor: `${SPONSOR2},${SPONSOR}`,
    });
    expect(f.abbrs).toEqual(["us", "wa"]);
    expect(f.subjects).toEqual(["Housing", "Taxation"]);
    expect(f.sponsors).toEqual([SPONSOR, SPONSOR2]);
  });
});

describe("the shared cache key", () => {
  const choices = {
    abbrs: ["or", "wa"],
    chambers: ["lower", "upper"],
    subjects: ["Housing", "Taxation", "Taxation, property"],
    sessions: ["2025-2026"],
    billTypes: ["bill", "joint resolution"],
  };
  const keyFor = (sp: Record<string, string>, after: string | null = null) =>
    listCacheKey(checkFilters(parseBillFilters(sp).filters, choices), after);

  it("is made only of checked values, so junk in the address shares the plain entry", () => {
    const plain = keyFor({});
    expect(plain).toEqual(["bills-v2", "latest", null, null, null, null, null, null, null, null, null, null, null, null]);
    expect(
      keyFor({
        state: "zz",
        stage: "<script>",
        topic: "astrology",
        sort: "x",
        subject: "drop table",
        from: "soon",
      }),
    ).toEqual(plain);
    expect(keyFor({ chamber: "LOWER", session: "2025-2026", type: "memorial" })).toEqual(plain);
    // The role means nothing without a sponsor, so it shares the plain entry.
    expect(keyFor({ role: "any" })).toEqual(plain);
  });

  it("names each checked filter and the cursor", () => {
    expect(
      keyFor(
        {
          state: "WA",
          session: "2025-2026",
          chamber: "upper",
          type: "joint-resolution",
          stage: "in_committee",
          topic: "Housing",
          subject: "Taxation",
          sponsor: SPONSOR,
          role: "any",
          from: "1/2/2026",
          to: "2026-03-01",
          sort: "title-desc",
        },
        SPONSOR,
      ),
    ).toEqual([
      "bills-v2",
      "title-desc",
      "wa",
      "2025-2026",
      "upper",
      "joint resolution",
      "in_committee",
      "housing",
      '["Taxation"]',
      SPONSOR,
      "any",
      "2026-01-02",
      "2026-03-01",
      SPONSOR,
    ]);
  });

  it("gives one key for one set of values, in any order", () => {
    const a = keyFor({
      state: "wa,or",
      type: "joint-resolution,bill",
      stage: "enacted,introduced",
      topic: "taxes,housing",
      subject: "Taxation, property|Housing",
      sponsor: `${SPONSOR2},${SPONSOR}`,
    });
    const b = keyFor({
      state: "or,wa,or",
      type: "bill,joint-resolution",
      stage: "introduced,enacted",
      topic: "housing,taxes",
      subject: "Housing|Taxation, property",
      sponsor: `${SPONSOR},${SPONSOR2}`,
    });
    expect(a).toEqual(b);
    expect(a).toEqual([
      "bills-v2",
      "latest",
      "or,wa",
      null,
      null,
      "bill,joint resolution",
      "introduced,enacted",
      "housing,taxes",
      '["Housing","Taxation, property"]',
      `${SPONSOR},${SPONSOR2}`,
      "primary",
      null,
      null,
      null,
    ]);
    // One subject with a comma and two subjects never share a key.
    expect(keyFor({ state: "wa", subject: "Taxation, property" })![8]).not.toEqual(
      keyFor({ state: "wa", subject: "Taxation|property" })![8],
    );
  });

  it("is null for a search, which goes straight to the database", () => {
    expect(keyFor({ q: "schools" })).toBeNull();
    expect(keyFor({ q: "   " })).not.toBeNull();
  });
});

describe("links and the filter sentence", () => {
  const f = {
    ...NO_FILTERS,
    abbrs: ["wa"],
    subjects: ["Taxation"],
    sponsors: [SPONSOR],
    stages: ["in_committee" as const],
  };

  it("keeps every filter in a link, starts over at the first page, and leaves the default sort out", () => {
    expect(filterHref(f, { sort: "number" })).toBe(
      `/bills?state=wa&stage=in_committee&subject=Taxation&sponsor=${SPONSOR}&sort=number`,
    );
    expect(filterHref({ ...f, sort: "number" }, { sort: "latest" })).toBe(
      `/bills?state=wa&stage=in_committee&subject=Taxation&sponsor=${SPONSOR}`,
    );
  });

  it("carries the session, bill types, and role in the address, by slug, with defaults left out", () => {
    const g = {
      ...NO_FILTERS,
      abbrs: ["wa"],
      session: "2025-2026",
      billTypes: ["joint resolution" as const],
      sponsors: [SPONSOR],
    };
    expect(filterHref(g, { role: "any" })).toBe(
      `/bills?state=wa&session=2025-2026&type=joint-resolution&sponsor=${SPONSOR}&role=any`,
    );
    expect(filterHref(g, { role: "cosponsor" })).toBe(
      `/bills?state=wa&session=2025-2026&type=joint-resolution&sponsor=${SPONSOR}&role=cosponsor`,
    );
    expect(filterHref({ ...g, sponsorRole: "cosponsor" }, {})).toBe(
      `/bills?state=wa&session=2025-2026&type=joint-resolution&sponsor=${SPONSOR}&role=cosponsor`,
    );
    expect(filterHref({ ...g, sponsorRole: "any" }, { role: "primary", type: "joint memorial" })).toBe(
      `/bills?state=wa&session=2025-2026&type=joint-memorial&sponsor=${SPONSOR}`,
    );
    expect(filterHref(g, { type: ["joint memorial", "bill"] })).toBe(
      `/bills?state=wa&session=2025-2026&type=joint-memorial,bill&sponsor=${SPONSOR}`,
    );
    expect(filterHref(g, { state: "us" })).toBe("/bills?state=us&type=joint-resolution");
  });

  it("writes several values with commas, and several subjects with a bar", () => {
    const h = {
      ...NO_FILTERS,
      abbrs: ["or", "wa"],
      stages: ["introduced" as const, "enacted" as const],
      topics: ["housing" as const, "taxes" as const],
      subjects: ["Taxation, property", "Housing"],
      sponsors: [SPONSOR, SPONSOR2],
    };
    const href = filterHref(h, {});
    expect(href).toBe(
      `/bills?state=or,wa&stage=introduced,enacted&topic=housing,taxes&subject=Taxation,+property%7CHousing&sponsor=${SPONSOR},${SPONSOR2}`,
    );
    // The address reads back as the same filters.
    const back = parseBillFilters(Object.fromEntries(new URLSearchParams(href.split("?")[1]))).filters;
    expect(back).toEqual(h);
    expect(filterHref(h, { stage: [] })).not.toContain("stage=");
    expect(filterHref(h, { subject: ["Housing"] })).toContain("subject=Housing&");
  });

  it("drops the session when the legislatures change, and the subjects and sponsors when one is taken away", () => {
    expect(filterHref(f, { state: "us" })).toBe("/bills?state=us&stage=in_committee");
    expect(filterHref(f, { state: "wa" })).toContain("subject=Taxation");
    expect(filterHref(f, { state: null })).toBe("/bills?stage=in_committee");
    // Adding a legislature keeps what belongs to the first.
    const added = filterHref({ ...f, session: "2025-2026" }, { state: ["wa", "or"] });
    expect(added).toBe(`/bills?state=wa,or&stage=in_committee&subject=Taxation&sponsor=${SPONSOR}`);
    // Taking one away drops them.
    expect(filterHref({ ...f, abbrs: ["or", "wa"] }, { state: ["or"] })).toBe("/bills?state=or&stage=in_committee");
  });

  it("says what the list holds in one plain sentence", () => {
    expect(filterSentence({ ...NO_FILTERS, abbrs: ["wa"], stages: ["in_committee"] }, { legislatures: ["Washington"] }, 312)).toBe(
      "Washington bills in committee, latest action first. 312 bills across all stored sessions.",
    );
    expect(filterSentence(NO_FILTERS, {}, 1)).toBe("Bills, latest action first. 1 bill across all stored sessions.");
    expect(filterSentence({ ...NO_FILTERS, abbrs: ["wa"], topics: ["education"] }, { legislatures: ["Washington"] }, 4)).toBe(
      "Washington bills about education, latest action first. 4 bills across all stored sessions.",
    );
    expect(
      filterSentence(
        {
          ...NO_FILTERS,
          abbrs: ["us"],
          chamber: "upper",
          stages: ["to_executive"],
          sponsors: [SPONSOR],
          from: "2026-01-02",
          sort: "number",
        },
        { legislatures: ["Congress"], chamber: "Senate", sponsors: ["Jane Doe (D)"] },
        0,
      ),
    ).toBe(
      "Congress Senate bills sent to the President, sponsored by Jane Doe (D), with a last action on or after Jan 2, 2026, in bill number order. No bills.",
    );
    expect(filterSentence({ ...NO_FILTERS, q: "schools" }, {}, null)).toBe(
      'Bills, matching "schools", latest action first.',
    );
    expect(
      filterSentence(
        {
          ...NO_FILTERS,
          abbrs: ["wa"],
          session: "2025-2026",
          billTypes: ["joint memorial"],
          sort: "oldest",
        },
        { legislatures: ["Washington"], session: "2025-2026 Regular Session" },
        3,
      ),
    ).toBe("Washington joint memorials of the 2025-2026 Regular Session, oldest introduced first. 3 bills.");
    expect(filterSentence({ ...NO_FILTERS, billTypes: ["resolution"], sort: "title" }, {}, null)).toBe(
      "Resolutions, by title from A to Z.",
    );
    expect(
      filterSentence(
        {
          ...NO_FILTERS,
          sponsors: [SPONSOR],
          sponsorRole: "any",
          sort: "earliest",
        },
        { sponsors: ["Jane Doe (D)"] },
        null,
      ),
    ).toBe("Bills, sponsored or cosponsored by Jane Doe (D), earliest last action first.");
    expect(
      filterSentence({ ...NO_FILTERS, sponsors: [SPONSOR], sponsorRole: "cosponsor" }, { sponsors: ["Jane Doe (D)"] }, null),
    ).toBe("Bills, cosponsored by Jane Doe (D), latest action first.");
  });

  it("names two of a filter's values and counts more", () => {
    expect(
      filterSentence(
        { ...NO_FILTERS, abbrs: ["or", "wa"], stages: ["in_committee", "passed_committee"], topics: ["housing"] },
        { legislatures: ["Oregon", "Washington"] },
        12,
      ),
    ).toBe("Bills in Oregon and Washington in committee or that passed committee about housing, latest action first. 12 bills across all stored sessions.");
    expect(
      filterSentence(
        {
          ...NO_FILTERS,
          abbrs: ["id", "or", "wa"],
          chamber: "lower",
          billTypes: ["bill", "resolution"],
          stages: ["introduced", "in_committee", "enacted"],
          topics: ["housing", "taxes", "labor"],
          subjects: ["Taxation", "Housing", "Schools"],
          sponsors: [SPONSOR, SPONSOR2],
        },
        { legislatures: ["Idaho", "Oregon", "Washington"], sponsors: ["Jane Doe (D)", null] },
        2,
      ),
    ).toBe(
      "House bills and resolutions in 3 legislatures at 3 stages about 3 topics and any of 3 subjects, sponsored by Jane Doe (D) or a legislator Kestrel does not know, latest action first. 2 bills across all stored sessions.",
    );
    expect(
      filterSentence(
        {
          ...NO_FILTERS,
          abbrs: ["us"],
          stages: ["to_executive", "enacted"],
          subjects: ["Taxation", "Housing"],
          sponsors: [SPONSOR, SPONSOR2, "0190f3c2-0000-7000-8000-00000000abcf"],
        },
        { legislatures: ["Congress"] },
        null,
      ),
    ).toBe(
      "Congress bills sent to the President or enacted into law about Taxation or Housing, sponsored by any of 3 legislators, latest action first.",
    );
    expect(filterSentence({ ...NO_FILTERS, billTypes: ["bill", "resolution", "memorial"] }, {}, null)).toBe(
      "Bills of 3 types, latest action first.",
    );
  });

  it("joins names in plain words", () => {
    expect(andList(["Washington"])).toBe("Washington");
    expect(andList(["Oregon", "Washington"])).toBe("Oregon and Washington");
    expect(andList(["Idaho", "Oregon", "Washington"], "or")).toBe("Idaho, Oregon, or Washington");
  });
});

describe("filtered keyset paging in the database", () => {
  const t = tag();
  // Every test bill carries this subject, so the subject filter keeps other files' bills out.
  const subject = `zq-k31-${t}`;
  const jurisdictionId = `ocd-jurisdiction/test:k31-${t}/government`;
  const abbr = `x${t}`;
  let web: Client;
  let personId = "";
  // type, number, introduced, last action, stage, origin chamber kind, title, classification,
  // session (0 or 1), one more subject
  type Row = [
    string,
    number,
    string | null,
    string | null,
    string,
    "lower" | "upper",
    string,
    string[],
    0 | 1,
    string?,
  ];
  const bills: Row[] = [
    [
      "HB",
      10,
      "2099-01-12",
      "2099-03-01",
      "in_committee",
      "lower",
      "Concerning parks",
      ["bill"],
      0,
      "Wolverine management",
    ],
    ["HB", 2, "2099-01-15", "2099-03-05", "enacted", "lower", "Allowing tax credits", ["bill"], 0],
    ["SB", 3, "2099-01-15", "2099-03-05", "in_committee", "upper", "Banning plastic bags", ["bill"], 0],
    ["SB", 40, null, null, "introduced", "upper", "Zoning reform", ["resolution"], 1],
    ["HB", 5, "2099-01-20", "2099-02-01", "passed_origin", "lower", "Concerning schools", ["appropriation", "bill"], 1],
    ["SB", 6, "2099-01-10", null, "introduced", "upper", "Memorial to Congress", ["joint memorial"], 1],
    ["HB", 7, "2099-02-01", "2099-04-01", "enacted", "lower", "Electric vehicles", ["bill"], 0],
  ];
  const BY_TITLE = ["HB 2", "SB 3", "HB 10", "HB 5", "HB 7", "SB 6", "SB 40"];
  const ORDERS: Record<BillSort, string[]> = {
    latest: ["HB 7", "HB 2", "SB 3", "HB 10", "HB 5", "SB 40", "SB 6"],
    // Oldest last action first, and bills with no action still last.
    earliest: ["HB 5", "HB 10", "HB 2", "SB 3", "HB 7", "SB 40", "SB 6"],
    introduced: ["HB 7", "HB 5", "HB 2", "SB 3", "HB 10", "SB 6", "SB 40"],
    oldest: ["SB 6", "HB 10", "HB 2", "SB 3", "HB 5", "HB 7", "SB 40"],
    number: ["HB 2", "HB 5", "HB 7", "HB 10", "SB 3", "SB 6", "SB 40"],
    title: BY_TITLE,
    "title-desc": [...BY_TITLE].reverse(),
  };
  const SESSIONS = ["2099-2100", "2101-2102"];
  const ids = new Map<string, string>();
  const list = (
    opts: BillListFilters & {
      sort?: BillSort;
      after?: string | null;
      limit?: number;
      plan?: "auto" | "sort" | "walk";
    },
  ) => listBills(web, { subjects: [subject], ...opts });
  // A second legislature with one bill, under its own subject, for filters of several legislatures.
  const subject2 = `${subject}-2`;
  const bigId = `ocd-jurisdiction/test:k31p-${t}/government`;
  const jurisdictionId2 = `ocd-jurisdiction/test:k31b-${t}/government`;
  const abbr2 = `y${t}`;

  beforeAll(async () => {
    web = await webClient();
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'district', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [jurisdictionId, `Test ${t}`, abbr],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title) values
         ($1 || '-lower', $2, 'lower', 'House', 'Representative'), ($1 || '-upper', $2, 'upper', 'Senate', 'Senator')`,
        [`k31-${t}`, jurisdictionId],
      );
      const sessionIds: string[] = [];
      for (const identifier of SESSIONS) {
        sessionIds.push(
          (
            await c.query<{ id: string }>(
              `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
               values ($1, $2, $2 || ' session', 'biennium', true, make_date(left($2, 4)::int, 1, 11)) returning id`,
              [jurisdictionId, identifier],
            )
          ).rows[0]!.id,
        );
      }
      for (const [type, n, intro, last, stage, chamber, title, classification, session, extra] of bills) {
        const id = (
          await c.query<{ id: string }>(
            `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                                     title, classification, subjects, stage, introduced_on, last_action_on,
                                     content_hash, changed_at)
             values ($1, $2, $3, $4, $5, $6, $7, $8, array[$9, 'Taxation'] || $10::text[], $11, $12, $13, '\\x00', now())
             returning id`,
            [
              jurisdictionId,
              sessionIds[session],
              `k31-${t}-${chamber}`,
              type,
              n,
              `${type} ${n}`,
              title,
              classification,
              subject,
              extra ? [extra] : [],
              stage,
              intro,
              last,
            ],
          )
        ).rows[0]!.id;
        ids.set(`${type} ${n}`, id);
      }
      personId = (
        await c.query<{ id: string }>(`insert into core.people (full_name, sort_name) values ($1, $1) returning id`, [`Sponsor ${t}`])
      ).rows[0]!.id;
      await c.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values
         ($1, $4, 'Sponsor', 'primary', 1), ($2, $4, 'Sponsor', 'primary', 1), ($3, $4, 'Sponsor', 'cosponsor', 2)`,
        [ids.get("HB 2"), ids.get("SB 3"), ids.get("HB 7"), personId],
      );
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'district', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [jurisdictionId2, `Test ${t} b`, abbr2],
      );
      const session2 = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '2099-2100', '2099-2100 session', 'biennium', true, '2099-01-11') returning id`,
          [jurisdictionId2],
        )
      ).rows[0]!.id;
      ids.set(
        "HB 1",
        (
          await c.query<{ id: string }>(
            `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title,
                                     classification, subjects, stage, introduced_on, last_action_on, content_hash, changed_at)
             values ($1, $2, 'HB', 1, 'HB 1', 'Concerning ferries', array['bill'], array[$3], 'enacted',
                     '2099-01-12', '2099-03-10', '\\x00', now()) returning id`,
            [jurisdictionId2, session2, subject2],
          )
        ).rows[0]!.id,
      );
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    await web?.end();
    const c = await admin();
    try {
      const both = [jurisdictionId, jurisdictionId2, bigId];
      await c.query("delete from core.bills where jurisdiction_id = any($1)", [both]);
      await c.query("delete from core.people where id = $1", [personId]);
      await c.query("delete from core.sessions where jurisdiction_id = any($1)", [both]);
      await c.query("delete from core.chambers where jurisdiction_id = any($1)", [both]);
      await c.query("delete from core.jurisdictions where id = any($1)", [both]);
    } finally {
      await c.end();
    }
  });

  for (const sort of Object.keys(ORDERS) as BillSort[]) {
    it(`walks every bill once, two at a time, in ${sort} order`, async () => {
      expect((await list({ sort })).map((r) => r.identifier)).toEqual(ORDERS[sort]);
      const seen: string[] = [];
      let after: string | null = null;
      for (let i = 0; i < 10; i++) {
        const fetched: BillListRow[] = await list({ sort, after, limit: 3 });
        const page = keysetPage(fetched, 2);
        seen.push(...page.rows.map((r) => r.identifier));
        if (!page.more) break;
        after = page.rows[page.rows.length - 1]!.id;
      }
      expect(seen).toEqual(ORDERS[sort]);
    });

    it(`pages the same when it sorts a list's matches, in ${sort} order (decision 0284)`, async () => {
      const seen: string[] = [];
      let after: string | null = null;
      for (let i = 0; i < 10; i++) {
        const fetched: BillListRow[] = await list({ sort, after, limit: 3, plan: "sort" });
        const page = keysetPage(fetched, 2);
        seen.push(...page.rows.map((r) => r.identifier));
        if (!page.more) break;
        after = page.rows[page.rows.length - 1]!.id;
      }
      expect(seen).toEqual(ORDERS[sort]);
    });

    it(`gives an empty page for a cursor that names no bill, in ${sort} order`, async () => {
      expect(await list({ sort, after: "00000000-0000-7000-8000-000000000000" })).toEqual([]);
    });
  }

  it("keeps the right bills for each filter, and counts them", async () => {
    const cases: [BillListFilters, string[]][] = [
      [{ abbrs: [abbr] }, ORDERS.latest],
      [{ chamber: "upper" }, ["SB 3", "SB 40", "SB 6"]],
      [{ stages: ["enacted"] }, ["HB 7", "HB 2"]],
      [{ sponsors: [personId] }, ["HB 2", "SB 3"]],
      [{ from: "2099-03-01", to: "2099-03-05" }, ["HB 2", "SB 3", "HB 10"]],
      [{ from: "2099-03-05" }, ["HB 7", "HB 2", "SB 3"]],
      [{ to: "2099-02-28" }, ["HB 5"]],
      [{ abbrs: [abbr], chamber: "lower", stages: ["enacted"], from: "2099-03-02" }, ["HB 7", "HB 2"]],
      [{ abbrs: ["zz"] }, []],
      [{ abbrs: [abbr], session: SESSIONS[1] }, ["HB 5", "SB 40", "SB 6"]],
      [{ abbrs: [abbr], session: SESSIONS[0], chamber: "upper" }, ["SB 3"]],
      // A session means nothing without its legislature, or with several.
      [{ session: SESSIONS[1] }, ORDERS.latest],
      [{ abbrs: [abbr, "zz"], session: SESSIONS[1] }, ORDERS.latest],
      [{ abbrs: [abbr], session: "1999-2000" }, []],
      [{ billTypes: ["bill"] }, ["HB 7", "HB 2", "SB 3", "HB 10", "HB 5"]],
      [{ billTypes: ["appropriation"] }, ["HB 5"]],
      [{ billTypes: ["joint memorial"] }, ["SB 6"]],
      [{ billTypes: ["memorial"] }, []],
      [{ sponsors: [personId], sponsorRole: "any" }, ["HB 7", "HB 2", "SB 3"]],
      [{ sponsors: [personId], sponsorRole: "primary" }, ["HB 2", "SB 3"]],
      [{ sponsors: [personId], sponsorRole: "cosponsor" }, ["HB 7"]],
      // Several values of one filter match any of them; different filters must all match.
      [{ stages: ["enacted", "introduced"] }, ["HB 7", "HB 2", "SB 40", "SB 6"]],
      [{ stages: ["enacted", "introduced"], chamber: "upper" }, ["SB 40", "SB 6"]],
      [{ billTypes: ["joint memorial", "resolution"] }, ["SB 40", "SB 6"]],
      [{ billTypes: ["appropriation", "memorial"] }, ["HB 5"]],
      [{ topics: ["education", "transportation"] }, ["HB 7", "HB 5"]],
      [{ topics: ["education", "transportation"], stages: ["enacted"] }, ["HB 7"]],
      [{ topics: ["astrology", "education"] }, ["HB 5"]],
      [{ sponsors: [personId, "0190f3c2-0000-7000-8000-00000000ffff"] }, ["HB 2", "SB 3"]],
      [{ abbrs: [abbr], subjects: ["Wolverine management", `zq-none-${t}`] }, ["HB 10"]],
      [{ abbrs: [abbr], subjects: [subject, "Wolverine management"] }, ORDERS.latest],
      // Several legislatures: each one's bills, in one order.
      [{ abbrs: [abbr, abbr2], subjects: [subject, subject2] }, ["HB 7", "HB 1", "HB 2", "SB 3", "HB 10", "HB 5", "SB 40", "SB 6"]],
      [{ abbrs: [abbr2, "zz"], subjects: [subject, subject2] }, ["HB 1"]],
      [{ abbrs: [abbr, abbr2], subjects: [subject, subject2], stages: ["enacted"] }, ["HB 7", "HB 1", "HB 2"]],
      // Search words match a subject as well as the title.
      [{ q: "wolverine" }, ["HB 10"]],
      [{ q: "plastic bags" }, ["SB 3"]],
      // A topic matches its words in the title or subjects; an unknown topic filters nothing.
      [{ topics: ["education"] }, ["HB 5"]],
      [{ topics: ["transportation"] }, ["HB 7"]],
      [{ topics: ["taxes"] }, ORDERS.latest],
      [{ topics: ["astrology"] }, ORDERS.latest],
    ];
    for (const [f, expected] of cases) {
      expect((await list(f)).map((r) => r.identifier), JSON.stringify(f)).toEqual(expected);
      for (const plan of ["sort", "walk"] as const) {
        expect((await list({ ...f, plan })).map((r) => r.identifier), `${plan} ${JSON.stringify(f)}`).toEqual(expected);
      }
      expect(await countBills(web, { subjects: [subject], ...f }), JSON.stringify(f)).toBe(expected.length);
    }
  });

  it("totals a list chosen only by legislature or session from the stored counts", async () => {
    // ml.bill_counts is the dashboards job's (decision 0148); a made-up count shows which one is read.
    const c = await admin();
    try {
      await c.query(
        `insert into ml.bill_counts (session_id, jurisdiction_id, bills, bill_types, counted_at)
         select s.id, s.jurisdiction_id, 900 + row_number() over (order by s.identifier), '{bill}', now()
           from core.sessions s where s.jurisdiction_id = $1`,
        [jurisdictionId],
      );
      expect(await countBills(web, { abbrs: [abbr] })).toBe(901 + 902);
      expect(await countBills(web, { abbrs: [abbr], session: SESSIONS[1] })).toBe(902);
      // Any other filter counts the bills themselves.
      expect(await countBills(web, { abbrs: [abbr], chamber: "upper" })).toBe(3);
      // A legislature with no stored count yet is counted live, and a list that takes in its bills
      // adds that live count to the stored counts of the rest (decision 0390), so its bills are
      // never left out of a total and the rest are never counted again.
      expect(await countBills(web, { abbrs: [abbr2] })).toBe(1);
      expect(await countBills(web, { abbrs: [abbr, abbr2] })).toBe(901 + 902 + 1);
      // The type menu's stored and live parts are checked in test/k317-steady-lists.test.tsx: here
      // the stored types ('{bill}') stand in for this legislature's own, which hold "joint memorial".
      // Once every legislature in the list is counted, the stored counts are read again.
      await c.query(
        `insert into ml.bill_counts (session_id, jurisdiction_id, bills, bill_types, counted_at)
         select s.id, s.jurisdiction_id, 50, '{bill}', now() from core.sessions s where s.jurisdiction_id = $1`,
        [jurisdictionId2],
      );
      expect(await countBills(web, { abbrs: [abbr, abbr2] })).toBe(901 + 902 + 50);
    } finally {
      await c.query("delete from ml.bill_counts where jurisdiction_id = any($1)", [[jurisdictionId, jurisdictionId2]]);
      await c.end();
    }
  });

  it("reads the subject and sponsor menus from the stored counts once the job has counted them", async () => {
    // ml.bill_menus is the dashboards job's (decision 0275). The job's own query is checked against
    // the live count in services/ml/tests/test_dashboards.py; here made-up counts show which is read.
    const c = await admin();
    try {
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Democratic', '2025-01-13')`,
        [personId, `k31-${t}-lower`],
      );
      const j = (await jurisdiction(web, abbr))!;
      const live = await filterMenus(web, j);
      expect(live.sponsors.map((s) => [s.id, s.bills, s.cosponsored])).toEqual([[personId, 2, 1]]);
      expect(live.subjects.find((s) => s.name === "Taxation")?.bills).toBe(3);
      const current = (
        await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1 and identifier = $2", [
          jurisdictionId,
          SESSIONS[1],
        ])
      ).rows[0]!.id;
      await c.query(
        `insert into ml.bill_menus (jurisdiction_id, session_id, subjects, sponsors, counted_at)
         values ($1, $2, '[{"name": "Taxation", "bills": 77}, {"name": "Aardvarks", "bills": 1}]', $3, now())`,
        [jurisdictionId, current, JSON.stringify([{ id: personId, bills: 40, cosponsored: 41 }])],
      );
      const stored = await filterMenus(web, j);
      expect(stored.subjects).toEqual([
        { name: "Aardvarks", bills: 1 },
        { name: "Taxation", bills: 77 },
      ]);
      expect(stored.sponsors.map((s) => [s.id, s.bills, s.cosponsored])).toEqual([[personId, 40, 41]]);
      // A member missing from the stored counts sponsors nothing, so leaves the menu.
      await c.query(`update ml.bill_menus set sponsors = '[]' where jurisdiction_id = $1`, [jurisdictionId]);
      expect((await filterMenus(web, j)).sponsors).toEqual([]);
      // Counts of an older session than the current one leave the subjects to the live count.
      await c.query(`update ml.bill_menus set session_id = gen_random_uuid() where jurisdiction_id = $1`, [jurisdictionId]);
      expect((await filterMenus(web, j)).subjects).toEqual(live.subjects);
    } finally {
      await c.query("delete from ml.bill_menus where jurisdiction_id = $1", [jurisdictionId]);
      await c.query("delete from core.person_roles where person_id = $1", [personId]);
      await c.end();
    }
  });

  it("matches a bill number typed in any case, with or without its space", async () => {
    for (const q of ["HB 10", "hb10", "Hb 10"]) {
      expect((await list({ q })).map((r) => r.identifier), q).toEqual(["HB 10"]);
    }
  });

  it("reads a typed bill number from an index, so a word search need not read every bill", async () => {
    // A search is "words or bill number". Postgres combines indexes for an "or" only when every
    // arm has one; the bill-number arm used to be an unindexed ilike, so on production every word
    // search read all of core.bills. A few test bills can't show the combined plan, so this checks
    // the arm the list really sends, on its own, against the index (decision 0148).
    let sql = "";
    let params: unknown[] = [];
    await countBills(
      {
        query: async (text: string, p: unknown[]) => {
          sql = text;
          params = p;
          return { rows: [{ n: 0 }] };
        },
      } as unknown as ClientBase,
      { q: "hb 10" },
    );
    const arm = /upper\(replace\(b\.identifier, ' ', ''\)\) = upper\(replace\(\$(\d+), ' ', ''\)\)/.exec(sql);
    expect(arm, sql).not.toBeNull();
    const c = await admin();
    try {
      await c.query("begin");
      await c.query("set local enable_seqscan = off");
      // The test database has a handful of bills, so walking another index of core.bills and
      // computing the number for each row costs about the same as the expression index, and the
      // planner may pick either (K-306). The point is that the number need not be computed per
      // bill: pricing each computed expression high makes the per-row filter cost what it would
      // on production's table, and leaves the index lookup's cost unchanged.
      await c.query("set local cpu_operator_cost = 1");
      // Other test files add and drop bills while this one runs, so the table's statistics can say
      // two live bills when there are hundreds, and reading those two through any index looks
      // cheapest (CI on main, 2026-12-01). Count the table as it is now before planning.
      await c.query("analyze core.bills");
      const plan = JSON.stringify(
        (
          await c.query(
            `explain (format json) select 1 from core.bills b
              where b.removed_at is null and ${arm![0].replace(`$${arm![1]}`, "$1")}`,
            [params[Number(arm![1]) - 1]],
          )
        ).rows[0]["QUERY PLAN"],
      );
      expect(plan).toMatch(/"Index Name":"bills_identifier_compact"/);
      expect(plan).toMatch(/"Index Cond":"\(upper\(replace/);
    } finally {
      await c.query("rollback");
      await c.end();
    }
  });

  it("keeps statistics on the bill-number expression, so the planner knows how few bills match", async () => {
    // The planner reads no expression statistics from a partial index such as
    // bills_identifier_compact. Without statistics of its own it guessed thousands of matches for
    // a typed bill number and read every bill to fill a page (decision 0154). Test bills are too
    // few to show that plan, so this checks the statistics cover exactly the expression the list sends.
    const c = await admin();
    try {
      const { rows } = await c.query<{ expr: string }>(
        `select unnest(pg_get_statisticsobjdef_expressions(s.oid)) as expr
           from pg_statistic_ext s where s.stxrelid = 'core.bills'::regclass`,
      );
      const { rows: index } = await c.query<{ expr: string }>(
        `select pg_get_indexdef('core.bills_identifier_compact'::regclass, 1, true) as expr`,
      );
      expect(rows.map((r) => r.expr)).toContain(index[0]!.expr);
    } finally {
      await c.end();
    }
  });

  it("pages a filtered list by keyset too", async () => {
    const first = keysetPage(await list({ chamber: "upper", sort: "number", limit: 2 }), 1);
    expect(first.rows.map((r) => r.identifier)).toEqual(["SB 3"]);
    const next = await list({
      chamber: "upper",
      sort: "number",
      after: first.rows[0]!.id,
    });
    expect(next.map((r) => r.identifier)).toEqual(["SB 6", "SB 40"]);
  });

  // The plan, not the timing: with sorting and sequential scans priced out, every order and every
  // deep page must still be readable straight from an index in order, with no Sort step.
  it("reads every order from an index, first page and deep page alike", async () => {
    const explain = (into: { plan?: unknown }): ClientBase =>
      ({
        query: async (text: string, params: unknown[]) => {
          const r = await web.query(`explain (format json) ${text}`, params);
          into.plan = r.rows[0]["QUERY PLAN"];
          return { rows: [] };
        },
      }) as unknown as ClientBase;
    const nodes = (plan: unknown): { type: string; index?: string }[] => {
      const out: { type: string; index?: string }[] = [];
      const walk = (n: Record<string, unknown>) => {
        out.push({
          type: n["Node Type"] as string,
          index: n["Index Name"] as string | undefined,
        });
        for (const child of (n.Plans as Record<string, unknown>[] | undefined) ?? []) walk(child);
      };
      walk((plan as { Plan: Record<string, unknown> }[])[0]!.Plan);
      return out;
    };
    // Fresh statistics, so the planner sees how few bills one session holds. With stale ones, the
    // legislature's index and the session's cost the same on a handful of test bills, and the
    // planner picks either from run to run.
    // The session's case has its own legislature, with 500 bills in its other session: with only a
    // few there, the session's index was 15% cheaper than the next one, and rows other test files
    // added turned the choice over (three CI runs, 2026-12-24).
    const big = `z${t}`;
    let bigAfter = "";
    const owner = await admin();
    try {
      await owner.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'district', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [bigId, `Test ${t} p`, big],
      );
      for (const [identifier, year, n] of [[SESSIONS[0], 2099, 8], ["2097-2098", 2097, 500]] as const) {
        const { rows } = await owner.query<{ id: string }>(
          `with s as (
             insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
             values ($1, $2, $2, 'biennium', true, make_date($3, 1, 11)) returning id)
           insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, classification,
                                   subjects, stage, introduced_on, last_action_on, content_hash, changed_at)
           select $1, s.id, 'HB', g, 'HB ' || g, 'Plan ' || g, array['bill'], array[$5], 'introduced',
                  make_date($3, 1, 12) + g % 60, make_date($3, 2, 1) + g % 60, '\\x00', now()
             from s, generate_series(1, $4::int) g returning id`,
          [bigId, identifier, year, n, `${subject}-plan`],
        );
        bigAfter ||= rows[4]!.id;
      }
      await owner.query("analyze core.bills");
    } finally {
      await owner.end();
    }
    await web.query("begin");
    try {
      // A few test bills make a sort look cheap, so the planner is told to avoid both kinds of
      // sort: the test then shows whether an index can deliver each order at all.
      await web.query("set local enable_sort = off");
      await web.query("set local enable_incremental_sort = off");
      await web.query("set local enable_seqscan = off");
      await web.query("set local enable_bitmapscan = off");
      for (const sort of Object.keys(ORDERS) as BillSort[]) {
        for (const f of [
          {},
          { abbrs: [abbr] },
          { abbrs: [big], session: SESSIONS[0] },
          { abbrs: [abbr, abbr2] },
        ] as BillListFilters[]) {
          for (const after of [null, f.session ? bigAfter : ids.get("HB 10")!]) {
            const into: { plan?: unknown } = {};
            await listBills(explain(into), { ...f, sort, after, limit: 51 });
            const plan = nodes(into.plan);
            const label = `${sort} ${JSON.stringify(f)} after=${after}`;
            expect(
              plan.some((n) => n.type === "Sort" || n.type === "Incremental Sort"),
              label,
            ).toBe(false);
            expect(
              plan.some((n) => n.index?.startsWith("bills_list_")),
              label,
            ).toBe(true);
            // A session reads its own index, never the legislature's other sessions.
            if (f.session)
              expect(
                plan.some((n) => n.index?.endsWith("_session")),
                label,
              ).toBe(true);
          }
        }
      }
    } finally {
      await web.query("rollback");
    }
  });
});
