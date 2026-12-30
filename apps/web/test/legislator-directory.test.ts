// The legislator directory (K-32 and K-50, decisions 0039 and 0060): parsing and cache keys from
// the query string, then filters, search, sort, and paging against seeded members.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  directoryKey,
  directoryPage,
  directorySentence,
  hasDirectoryFilters,
  legislatures,
  parseDirectory,
  searchQuery,
} from "@/lib/data/directory";
import { admin, tag, webClient } from "./fixtures";

describe("directory query string", () => {
  it("uses the defaults for missing or junk values", () => {
    const defaults = { leg: [], chamber: "all", party: "all", status: "current", committee: [], sort: "name", q: "", page: 1 };
    expect(parseDirectory({})).toEqual(defaults);
    expect(
      parseDirectory({
        leg: "washington",
        chamber: "both",
        party: "green",
        status: "retired",
        committee: "housing",
        sort: "age",
        page: "-2",
        q: "%%",
      }),
    ).toEqual(defaults);
  });

  it("keeps valid values, lower-cased", () => {
    const committee = "0190F3A2-0000-7000-8000-00000000C001";
    expect(
      parseDirectory({ leg: "WA", chamber: "upper", party: "rep", status: "former", committee, sort: "tenure", page: "3", q: "Moreno" }),
    ).toEqual({
      leg: ["wa"],
      chamber: "upper",
      party: "rep",
      status: "former",
      committee: [committee.toLowerCase()],
      sort: "tenure",
      q: "moreno",
      page: 3,
    });
    for (const sort of ["sponsored", "cosponsored", "activity", "district"]) expect(parseDirectory({ sort }).sort).toBe(sort);
    expect(parseDirectory({ status: "all" }).status).toBe("all");
  });

  it("takes several legislatures and committees, comma-separated or repeated", () => {
    const c1 = "0190f3a2-0000-7000-8000-00000000c001";
    const c2 = "0190f3a2-0000-7000-8000-00000000c002";
    expect(parseDirectory({ leg: "wa,OR, id" }).leg).toEqual(["wa", "or", "id"]);
    // A form with scripts off repeats the parameter.
    expect(parseDirectory({ leg: ["us", "wa"] }).leg).toEqual(["us", "wa"]);
    // Junk and repeats are dropped; the address's order is kept.
    expect(parseDirectory({ leg: "or,washington,,wa,or" }).leg).toEqual(["or", "wa"]);
    expect(parseDirectory({ committee: `${c2},housing,${c1.toUpperCase()},${c2}` }).committee).toEqual([c2, c1]);
    expect(parseDirectory({ committee: [c1, c2] }).committee).toEqual([c1, c2]);
  });

  it("cuts a search down to letters, digits, spaces, apostrophes, periods, and hyphens", () => {
    expect(searchQuery("  O'Brien-Smith,  Jr.  ")).toBe("o'brien-smith jr.");
    expect(searchQuery("Núñez")).toBe("núñez");
    expect(searchQuery("a_b%c\\d")).toBe("a b c d");
    expect(searchQuery("District 15")).toBe("district 15");
    expect(searchQuery("x".repeat(80))).toHaveLength(40);
    expect(searchQuery(undefined)).toBe("");
    // A district number alone is a search.
    expect(parseDirectory({ q: "15" }).q).toBe("15");
  });

  it("builds the cache key only from parsed values", () => {
    const a = directoryKey(parseDirectory({ leg: "WA", q: " Moreno ", junk: "1" }));
    const b = directoryKey(parseDirectory({ leg: "wa", q: "moreno" }));
    expect(a).toEqual(b);
    expect(a).toEqual(["legislators", "wa", "all", "all", "current", "", "name", "moreno", 1]);
  });

  it("keys several values in the address's order, the same however they were written", () => {
    const c1 = "0190f3a2-0000-7000-8000-00000000c001";
    const c2 = "0190f3a2-0000-7000-8000-00000000c002";
    const a = directoryKey(parseDirectory({ leg: "WA,or", committee: `${c1},${c2}` }));
    expect(a).toEqual(directoryKey(parseDirectory({ leg: ["wa", "or", "wa"], committee: [c1, c2] })));
    expect(a).toEqual(["legislators", "wa,or", "all", "all", "current", `${c1},${c2}`, "name", "", 1]);
    expect(a).not.toEqual(directoryKey(parseDirectory({ leg: "wa" })));
  });
});

describe("directory summary", () => {
  // Each legislature carries its chamber names, as legislatures() reads them from core.chambers.
  const legOf = (abbr: string, name: string) => ({
    abbr,
    name,
    members: 100,
    chambers: ["lower", "upper"],
    chamberNames: { lower: "House of Representatives", upper: "Senate" },
  });
  const wa = legOf("wa", "Washington");
  const or = legOf("or", "Oregon");
  const id = legOf("id", "Idaho");
  const mt = legOf("mt", "Montana");
  const committeeOf = (cid: string, name: string) => ({
    id: cid,
    name,
    chamberName: "House of Representatives",
    legislature: "Washington",
    abbr: "wa",
    side: "lower" as const,
  });
  const housing = committeeOf("c1", "Housing");
  const transportation = committeeOf("c2", "Transportation");
  const finance = committeeOf("c3", "Finance");
  const labor = committeeOf("c4", "Labor");

  it("says how many members, which ones, where, and in what order", () => {
    const f = parseDirectory({});
    expect(directorySentence(f, { total: 7512, legs: [], chamber: "all", picked: [] }, 52)).toBe(
      "7,512 sitting members in all 52 legislatures, by name.",
    );
    const g = parseDirectory({ party: "dem", q: "lee", sort: "sponsored" });
    expect(directorySentence(g, { total: 1, legs: [wa], chamber: "lower", picked: [housing] }, 52)).toBe(
      '1 sitting Democrat in Washington, House only, on Housing, matching "lee", most bills sponsored first.',
    );
    expect(directorySentence(parseDirectory({ status: "former", party: "ind" }), { total: 2, legs: [wa], chamber: "all", picked: [] }, 52)).toBe(
      "2 former independents and other members in Washington, by name.",
    );
    expect(directorySentence(parseDirectory({ status: "all", sort: "activity" }), { total: 0, legs: [wa], chamber: "all", picked: [] }, 52)).toBe(
      "0 sitting and former members in Washington, latest sponsorship or vote first.",
    );
  });

  it("names two or three legislatures and committees, and counts more", () => {
    const f = parseDirectory({});
    const say = (legs: (typeof wa)[], picked: (typeof housing)[]) =>
      directorySentence(f, { total: 40, legs, chamber: "all", picked }, 52);
    expect(say([wa, or], [])).toBe("40 sitting members in Washington and Oregon, by name.");
    expect(say([wa, or, id], [])).toBe("40 sitting members in Washington, Oregon, and Idaho, by name.");
    expect(say([wa, or, id, mt], [])).toBe("40 sitting members in 4 legislatures, by name.");
    expect(say([wa], [housing, transportation])).toBe("40 sitting members in Washington, on Housing or Transportation, by name.");
    expect(say([wa], [housing, transportation, finance])).toBe(
      "40 sitting members in Washington, on Housing, Transportation, or Finance, by name.",
    );
    expect(say([wa, or], [housing, transportation, finance, labor])).toBe(
      "40 sitting members in Washington and Oregon, on any of 4 committees, by name.",
    );
  });

  it("offers Clear filters only when a filter beyond the legislatures is set", () => {
    const none = { chamber: "all" as const, picked: [] };
    expect(hasDirectoryFilters(parseDirectory({ leg: "wa", sort: "tenure" }), none)).toBe(false);
    expect(hasDirectoryFilters(parseDirectory({ leg: "wa,or" }), none)).toBe(false);
    expect(hasDirectoryFilters(parseDirectory({ status: "former" }), none)).toBe(true);
    expect(hasDirectoryFilters(parseDirectory({ q: "lee" }), none)).toBe(true);
    expect(hasDirectoryFilters(parseDirectory({}), { chamber: "all", picked: [housing] })).toBe(true);
    expect(hasDirectoryFilters(parseDirectory({}), { chamber: "all", picked: [housing, transportation] })).toBe(true);
    expect(hasDirectoryFilters(parseDirectory({}), { chamber: "upper", picked: [] })).toBe(true);
  });
});

let web: Client;

beforeAll(async () => {
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
});

describe("directory reads", () => {
  const t = tag();
  // People's names carry the tag spelled in letters only, so a search for it finds only this
  // file's rows. (Name searches once dropped digits, and a hex tag then left single letters that
  // matched other files' people.) The letters for digits are ones no name searched for here needs:
  // with "l" for 5, a tag that held "5ee" put "lee" in every member's name.
  const nt = t.replace(/[0-9]/g, (d) => "hjkmquwxyz"[Number(d)]!);
  const abbr = `x${t.slice(0, 6)}`;
  const jid = `ocd-jurisdiction/country:us/state:k32-${t}/government`;
  const lower = `k32-${t}-lower`;
  const upper = `k32-${t}-upper`;
  // A one-chamber legislature, like Nebraska: its chamber counts as upper.
  const uniAbbr = `u${t.slice(0, 6)}`;
  const uniJid = `ocd-jurisdiction/country:us/state:k32u-${t}/government`;
  const uni = `k32-${t}-unicameral`;
  const ids: Record<string, string> = {};
  let sessionId = "";
  let committeeId = "";
  let transportId = "";

  beforeAll(async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'state', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [jid, `Teststate ${t}`, abbr],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
         ($1, $3, 'lower', 'House of Representatives', 'Representative', 98),
         ($2, $3, 'upper', 'Senate', 'Senator', 49)`,
        [lower, upper, jid],
      );
      sessionId = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '2027-2028', '2027-28 session', 'biennium', true, '2027-01-11') returning id`,
          [jid],
        )
      ).rows[0]!.id;
      const district = async (chamber: string, code: string) =>
        (
          await c.query<{ id: string }>(
            `insert into core.districts (chamber_id, plan_year, valid_from, code, name, geom, centroid)
             values ($1, 2022, '2022-01-01', $2, $3, st_geogfromtext($4), st_centroid(st_geogfromtext($4)))
             returning id`,
            [chamber, code, `District ${code}`, "MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))"],
          )
        ).rows[0]!.id;
      const d = {
        l15: await district(lower, "15"),
        l2: await district(lower, "2"),
        l10: await district(lower, "10"),
        l7: await district(lower, "7"),
        u3: await district(upper, "3"),
        u15: await district(upper, "15"),
      };
      const members: [string, string, string, string, string, string | null][] = [
        // key, full name, sort name, chamber, party, district
        ["moreno", "Anna Moreno", "Moreno, Anna", lower, "Democratic", d.l15],
        ["lee", "Ben Lee", "Lee, Ben", lower, "Democratic", d.l2],
        ["park", "Cara Park", "Park, Cara", lower, "Republican", d.l10],
        ["fox", "Dan Fox", "Fox, Dan", upper, "Independent", d.u3],
        ["diaz", "Eve Diaz", "Diaz, Eve", upper, "Republican", d.u15],
        ["former", "Former Member", "Member, Former", lower, "Democratic", d.l7],
      ];
      for (const [key, full, sort] of members) {
        ids[key] = (
          await c.query<{ id: string }>(
            "insert into core.people (full_name, sort_name) values ($1, $2) returning id",
            [`${full} ${nt}`, `${sort} ${nt}`],
          )
        ).rows[0]!.id;
      }
      const since: Record<string, string> = {
        moreno: "2019-01-14",
        lee: "2025-01-13",
        park: "2011-01-10",
        fox: "2021-01-11",
        diaz: "2023-01-09",
      };
      for (const [key, , , chamber, party, districtId] of members) {
        if (key === "former") {
          await c.query(
            `insert into core.person_roles (person_id, chamber_id, district_id, party, start_date, end_date, end_reason)
             values ($1, $2, $3, $4, '2015-01-12', '2019-01-14', 'term_end')`,
            [ids[key], chamber, districtId, party],
          );
        } else {
          await c.query(
            `insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)
             values ($1, $2, $3, $4, $5)`,
            [ids[key], chamber, districtId, party, since[key]],
          );
        }
      }
      committeeId = (
        await c.query<{ id: string }>(
          `insert into core.committees (jurisdiction_id, chamber_id, name, kind) values ($1, $2, 'Housing', 'policy') returning id`,
          [jid, lower],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.committee_members (committee_id, person_id, session_id, role) values ($1, $2, $3, 'chair')`,
        [committeeId, ids.moreno, sessionId],
      );
      // A second committee, in the Senate, for the several-committee filter.
      transportId = (
        await c.query<{ id: string }>(
          `insert into core.committees (jurisdiction_id, chamber_id, name, kind) values ($1, $2, 'Transportation', 'policy') returning id`,
          [jid, upper],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.committee_members (committee_id, person_id, session_id, role) values ($1, $2, $4, 'member'), ($1, $3, $4, 'member')`,
        [transportId, ids.diaz, ids.fox, sessionId],
      );
      // The member activity job's rows (kestrel_ml.members), standing in for the job: each with
      // the member's one seat as the listed one. Fox has none yet.
      await c.query(
        `insert into ml.member_activity
           (person_id, listed_role_id, current, sponsored, cosponsored, last_active_on, computed_at)
         select x.person_id, r.id, r.end_date is null, x.sponsored, x.cosponsored, x.active, '2026-11-20 12:00Z'
           from unnest($1::uuid[], $2::int[], $3::int[], $4::date[]) x(person_id, sponsored, cosponsored, active)
           join core.person_roles r on r.person_id = x.person_id`,
        [
          [ids.moreno, ids.lee, ids.park, ids.diaz, ids.former],
          [3, 5, 3, 0, 0],
          [1, 0, 7, 2, 0],
          ["2026-02-01", "2026-03-01", null, "2025-12-01", null],
        ],
      );
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'state', $2, $3, 'America/Chicago', 'Test Unicameral')`,
        [uniJid, `Unistate ${t}`, uniAbbr],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
         values ($1, $2, 'unicameral', 'Legislature', 'Senator', 49)`,
        [uni, uniJid],
      );
      ids.solo = (
        await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $2) returning id", [
          `Gil Solo ${nt}`,
          `Solo, Gil ${nt}`,
        ])
      ).rows[0]!.id;
      await c.query(
        "insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Nonpartisan', '2023-01-04')",
        [ids.solo, uni],
      );
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from ml.member_activity where person_id = any($1::uuid[])", [Object.values(ids)]);
      await c.query("delete from core.committee_members where committee_id in ($1, $2)", [committeeId, transportId]);
      await c.query("delete from core.committees where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.person_roles where chamber_id in ($1, $2, $3)", [lower, upper, uni]);
      await c.query("delete from core.people where full_name like $1", [`% ${nt}`]);
      await c.query("delete from core.districts where chamber_id in ($1, $2)", [lower, upper]);
      await c.query("delete from core.sessions where id = $1", [sessionId]);
      await c.query("delete from core.chambers where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.chambers where id = $1", [uni]);
      await c.query("delete from core.jurisdictions where id in ($1, $2)", [jid, uniJid]);
    } finally {
      await c.end();
    }
  });

  const base = parseDirectory({});
  const names = (rows: { name: string }[]) => rows.map((r) => r.name.replace(` ${nt}`, ""));

  it("lists the legislature with its sitting members and chambers", async () => {
    const leg = (await legislatures(web)).find((l) => l.abbr === abbr);
    expect(leg).toMatchObject({ name: `Teststate ${t}`, members: 5, chambers: ["lower", "upper"] });
  });

  it("lists only sitting members, by name", async () => {
    const page = await directoryPage(web, { ...base, leg: [abbr] });
    expect(page.legs.map((l) => l.abbr)).toEqual([abbr]);
    expect(page.total).toBe(5);
    expect(names(page.rows)).toEqual(["Eve Diaz", "Dan Fox", "Ben Lee", "Anna Moreno", "Cara Park"]);
  });

  it("gives each row its district, chamber, tenure start, and committees", async () => {
    const page = await directoryPage(web, { ...base, leg: [abbr], q: "moreno" });
    expect(page.rows).toHaveLength(1);
    expect(page.rows[0]).toMatchObject({
      personId: ids.moreno,
      party: "Democratic",
      district: "15",
      kind: "lower",
      chamberName: "House of Representatives",
      since: "2019-01-14",
      committees: [{ committeeId, name: "Housing", role: "chair" }],
    });
  });

  it("filters by chamber and party", async () => {
    expect(names((await directoryPage(web, { ...base, leg: [abbr], chamber: "upper" })).rows)).toEqual(["Eve Diaz", "Dan Fox"]);
    expect(names((await directoryPage(web, { ...base, leg: [abbr], chamber: "lower", party: "dem" })).rows)).toEqual([
      "Ben Lee",
      "Anna Moreno",
    ]);
    expect(names((await directoryPage(web, { ...base, leg: [abbr], party: "rep" })).rows)).toEqual(["Eve Diaz", "Cara Park"]);
    expect(names((await directoryPage(web, { ...base, leg: [abbr], party: "ind" })).rows)).toEqual(["Dan Fox"]);
  });

  it("drops a chamber filter the chosen legislature does not have", async () => {
    // House chosen across every legislature, then a one-chamber legislature picked.
    const page = await directoryPage(web, { ...base, leg: [uniAbbr], chamber: "lower" });
    expect(page.chamber).toBe("all");
    expect(names(page.rows)).toEqual(["Gil Solo"]);
    // A chamber the legislature has is kept, and so is any chamber across all legislatures.
    expect((await directoryPage(web, { ...base, leg: [uniAbbr], chamber: "upper" })).chamber).toBe("upper");
    expect((await directoryPage(web, { ...base, leg: [abbr], chamber: "lower" })).chamber).toBe("lower");
    expect((await directoryPage(web, { ...base, chamber: "lower", q: searchQuery(`solo ${nt}`) })).rows).toEqual([]);
  });

  it("matches every word of a name search anywhere in the name", async () => {
    expect(names((await directoryPage(web, { ...base, leg: [abbr], q: searchQuery("anna mor") })).rows)).toEqual(["Anna Moreno"]);
    expect(names((await directoryPage(web, { ...base, leg: [abbr], q: searchQuery("anna park") })).rows)).toEqual([]);
  });

  it("sorts by district number, House first, and by tenure, longest first", async () => {
    const byDistrict = (await directoryPage(web, { ...base, leg: [abbr], sort: "district" })).rows;
    expect(byDistrict.map((r) => `${r.kind} ${r.district}`)).toEqual(["lower 2", "lower 10", "lower 15", "upper 3", "upper 15"]);
    const byTenure = (await directoryPage(web, { ...base, leg: [abbr], sort: "tenure" })).rows;
    expect(names(byTenure)).toEqual(["Cara Park", "Anna Moreno", "Dan Fox", "Eve Diaz", "Ben Lee"]);
  });

  it("pages by number and shows the last page for a page past the end", async () => {
    const p1 = await directoryPage(web, { ...base, leg: [abbr] }, 2);
    expect({ page: p1.page, pages: p1.pages, first: p1.first, total: p1.total }).toEqual({ page: 1, pages: 3, first: 1, total: 5 });
    const p2 = await directoryPage(web, { ...base, leg: [abbr], page: 2 }, 2);
    expect(names(p2.rows)).toEqual(["Ben Lee", "Anna Moreno"]);
    expect(p2.first).toBe(3);
    const past = await directoryPage(web, { ...base, leg: [abbr], page: 99 }, 2);
    expect(past.page).toBe(3);
    expect(names(past.rows)).toEqual(["Cara Park"]);
  });

  it("treats an unknown legislature as all of them", async () => {
    const page = await directoryPage(web, { ...base, leg: ["zz"], q: searchQuery(`moreno ${nt}`) });
    expect(page.legs).toEqual([]);
    expect(names(page.rows)).toEqual(["Anna Moreno"]);
  });

  it("searches district numbers and names and committee names as well as member names", async () => {
    const search = async (q: string) => names((await directoryPage(web, { ...base, leg: [abbr], q: searchQuery(q) })).rows);
    expect(await search("15")).toEqual(["Eve Diaz", "Anna Moreno"]);
    expect(await search("district 15")).toEqual(["Eve Diaz", "Anna Moreno"]);
    // A number matches a whole district number, not a digit in one.
    expect(await search("5")).toEqual([]);
    expect(await search("anna 15")).toEqual(["Anna Moreno"]);
    expect(await search("lee 15")).toEqual([]);
    expect(await search("housing")).toEqual(["Anna Moreno"]);
  });

  it("lists a committee's members, and drops a committee that is not one", async () => {
    const page = await directoryPage(web, { ...base, leg: [abbr], committee: [committeeId] });
    expect(page.picked).toMatchObject([{ id: committeeId, name: "Housing", side: "lower", abbr }]);
    expect(names(page.rows)).toEqual(["Anna Moreno"]);
    expect(page.committees).toEqual([
      { id: committeeId, name: "Housing", chamberName: "House of Representatives", legislature: `Teststate ${t}` },
      { id: transportId, name: "Transportation", chamberName: "Senate", legislature: `Teststate ${t}` },
    ]);
    const unknown = await directoryPage(web, { ...base, leg: [abbr], committee: ["00000000-0000-7000-8000-00000000dead"] });
    expect(unknown.picked).toEqual([]);
    expect(unknown.total).toBe(5);
    // Across every legislature, the committee still narrows the list.
    expect(names((await directoryPage(web, { ...base, committee: [committeeId] })).rows)).toEqual(["Anna Moreno"]);
  });

  it("lists the members of several legislatures, in the order chosen", async () => {
    const page = await directoryPage(web, { ...base, leg: [uniAbbr, abbr, "zz"] });
    expect(page.legs.map((l) => l.abbr)).toEqual([uniAbbr, abbr]);
    expect(page.total).toBe(6);
    expect(names(page.rows)).toEqual(["Eve Diaz", "Dan Fox", "Ben Lee", "Anna Moreno", "Cara Park", "Gil Solo"]);
    // The committee menu lists each chosen legislature's committees, naming the legislature.
    expect(page.committees.map((c) => [c.legislature, c.name])).toEqual([
      [`Teststate ${t}`, "Housing"],
      [`Teststate ${t}`, "Transportation"],
    ]);
  });

  it("keeps a chamber any chosen legislature has, and drops one none has", async () => {
    // The one-house legislature has no House, but the other one does.
    const both = await directoryPage(web, { ...base, leg: [uniAbbr, abbr], chamber: "lower" });
    expect(both.chamber).toBe("lower");
    expect(names(both.rows)).toEqual(["Ben Lee", "Anna Moreno", "Cara Park"]);
    // Senate takes in the unicameral chamber too.
    expect(names((await directoryPage(web, { ...base, leg: [uniAbbr, abbr], chamber: "upper" })).rows)).toEqual([
      "Eve Diaz",
      "Dan Fox",
      "Gil Solo",
    ]);
    expect((await directoryPage(web, { ...base, leg: [uniAbbr], chamber: "lower" })).chamber).toBe("all");
  });

  it("lists members on any of several committees, once each", async () => {
    const page = await directoryPage(web, { ...base, leg: [abbr], committee: [transportId, committeeId] });
    expect(page.picked.map((c) => c.name)).toEqual(["Transportation", "Housing"]);
    expect(names(page.rows)).toEqual(["Eve Diaz", "Dan Fox", "Anna Moreno"]);
    expect(page.total).toBe(3);
    // Filters are AND: Democrats, or Senate members, on either committee.
    const on = async (extra: Partial<typeof base>) =>
      names((await directoryPage(web, { ...base, leg: [abbr], committee: [transportId, committeeId], ...extra })).rows);
    expect(await on({ party: "dem" })).toEqual(["Anna Moreno"]);
    expect(await on({ chamber: "upper" })).toEqual(["Eve Diaz", "Dan Fox"]);
  });

  it("drops committees outside the chosen legislatures", async () => {
    const page = await directoryPage(web, { ...base, leg: [uniAbbr], committee: [committeeId, transportId] });
    expect(page.picked).toEqual([]);
    expect(names(page.rows)).toEqual(["Gil Solo"]);
    // With the committees' legislature chosen as well, they apply.
    const both = await directoryPage(web, { ...base, leg: [uniAbbr, abbr], committee: [committeeId] });
    expect(both.picked.map((c) => c.id)).toEqual([committeeId]);
    expect(names(both.rows)).toEqual(["Anna Moreno"]);
  });

  it("lists former members by their last seat, or everyone", async () => {
    const former = await directoryPage(web, { ...base, leg: [abbr], status: "former" });
    expect(names(former.rows)).toEqual(["Former Member"]);
    expect(former.rows[0]).toMatchObject({ current: false, endDate: "2019-01-14", since: "2015-01-12", district: "7" });
    const everyone = await directoryPage(web, { ...base, leg: [abbr], status: "all" });
    expect(everyone.total).toBe(6);
    expect(everyone.rows.find((r) => r.personId === ids.moreno)).toMatchObject({ current: true, endDate: null });
    // The legislature's count is of sitting members only.
    expect(everyone.legs[0]?.members).toBe(5);
  });

  it("sorts by bills sponsored, bills cosponsored, and latest activity, most first", async () => {
    const sorted = async (sort: "sponsored" | "cosponsored" | "activity") =>
      (await directoryPage(web, { ...base, leg: [abbr], sort })).rows;
    const bySponsored = await sorted("sponsored");
    expect(names(bySponsored)).toEqual(["Ben Lee", "Anna Moreno", "Cara Park", "Eve Diaz", "Dan Fox"]);
    expect(bySponsored[0]).toMatchObject({ sponsored: 5, cosponsored: 0, lastActiveOn: "2026-03-01" });
    // A member the job has not counted yet shows no counts, not zeros.
    expect(bySponsored.find((r) => r.personId === ids.fox)).toMatchObject({ sponsored: null, cosponsored: null, lastActiveOn: null });
    expect(names(await sorted("cosponsored"))).toEqual(["Cara Park", "Eve Diaz", "Anna Moreno", "Ben Lee", "Dan Fox"]);
    expect(names(await sorted("activity"))).toEqual(["Ben Lee", "Anna Moreno", "Eve Diaz", "Dan Fox", "Cara Park"]);
    // The counts' own as-of time, for the source line.
    expect((await directoryPage(web, { ...base, leg: [abbr], sort: "sponsored" })).activityAsOf).toEqual(
      new Date("2026-11-20T12:00:00Z"),
    );
  });

  it("says so when nothing matches", async () => {
    const page = await directoryPage(web, { ...base, leg: [abbr], q: "nobody" });
    expect(page.total).toBe(0);
    expect(page.rows).toEqual([]);
    expect(page.page).toBe(1);
  });
});
