// K-1052 (decision 0920): the public roll call page. Each open was sent every cast, every committee
// seat of the chamber, and its whole district plan. Now those rows are sent once, and a later open
// asks for one-row stamps that move when a cast, a name, a seat, or another vote on the bill does.
import { randomUUID } from "node:crypto";
import type { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";
import { cloudflare, counting, deploy, later, nextCache, worker } from "./k1052-harness";

vi.mock("@opennextjs/cloudflare", () => cloudflare());
vi.mock("next/cache", () => nextCache());

const { loadVotePage, loadMakeup } = await import("@/lib/data/pageLoads");
const { planOn } = await import("@/lib/data/votePage");

const t = tag();
const MEMBERS = 60;
let core: Core;
let c: Client;
let session: string;
let second: string;
let committee: string;
const people: string[] = [];

const open = async (id = core.voteId) => {
  // Each open is its own request.
  if (worker.ctx) worker.ctx = {};
  return (await loadVotePage(id))!;
};
/** The page's data, less the one field that says when the feed last ran. */
const data = (v: Awaited<ReturnType<typeof open>>) => JSON.parse(JSON.stringify({ ...v, head: { ...v.head, asOf: null } }));
const heavy = (statements: string[]) =>
  statements.filter((s) => /^select (c\.cast_id|m\.committee_id|k\.id|d\.code|d\.plan_year|distinct plan_year)/.test(s));

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  const j = core.jurisdictionId;
  session = (await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [j])).rows[0]!.id;
  second = (
    await c.query<{ id: string }>(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, source_key)
       values ($1, $2, $3, '2027-03-01', 'Second vote', 'passage', 'majority_elected', 'roll_call', 'pass', $4) returning id`,
      [session, core.lower, core.bills[1]!.id, `k1052-${t}-2`],
    )
  ).rows[0]!.id;
  for (let n = 1; n <= MEMBERS; n++) {
    const p = await c.query<{ id: string }>(
      "insert into core.people (full_name, given_name, family_name, sort_name) values ($1, 'Pat', $2, $3) returning id",
      [`Pat Member${n}-${t}`, `Member${n}`, `Member${String(n).padStart(3, "0")}-${t}`],
    );
    people.push(p.rows[0]!.id);
    await c.query("insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, $3, '2025-01-01')", [
      people[n - 1], core.lower, n % 2 ? "Democratic" : "Republican",
    ]);
    for (const vote of [core.voteId, second]) {
      await c.query("insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote) values ($1, $2, $3, $4, $5, $6)", [
        vote, people[n - 1], `Member${n}`, n % 3 ? "aye" : "nay", n % 2 ? "Democratic" : "Republican", String(n),
      ]);
    }
  }
  for (let k = 1; k <= 10; k++) {
    const id = (
      await c.query<{ id: string }>("insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, $3) returning id", [j, core.lower, `Committee ${k}`])
    ).rows[0]!.id;
    committee ??= id;
    for (let n = 0; n < 20; n++) {
      await c.query("insert into core.committee_members (committee_id, person_id, session_id, role) values ($1, $2, $3, $4)", [
        id, people[(k * 5 + n) % MEMBERS], session, n === 0 ? "chair" : "member",
      ]);
    }
  }
  for (const [year, from, to] of [[2012, "2013-01-01", "2023-01-01"], [2022, "2023-01-01", null]] as const) {
    await c.query(
      `with d as (
         insert into core.districts (chamber_id, plan_year, valid_from, valid_to, code, name, seats, geom, centroid)
         select $1, $2, $3, $4, n::text, 'District ' || n, 1,
                st_geogfromtext('MULTIPOLYGON(((0 0,1 0,1 1,0 0)))'), st_geogfromtext('POINT(0.5 0.5)')
           from generate_series(1, $5::int) n returning id, code)
       insert into core.district_tiles (district_id, col, row) select id, (code::int % 10) + ($2::int - 2012), code::int / 10 from d`,
      [core.lower, year, from, to, MEMBERS],
    );
  }
});

afterAll(async () => {
  const j = core.jurisdictionId;
  await c.query("delete from core.votes where session_id = $1", [session]);
  await c.query("delete from core.committee_members where session_id = $1", [session]);
  await c.query("delete from core.committees where jurisdiction_id = $1", [j]);
  await c.query("delete from core.person_roles where chamber_id = $1", [core.lower]);
  await c.query("delete from core.people where id = any($1::uuid[])", [people]);
  await c.query("delete from core.districts where chamber_id = $1", [core.lower]);
  await c.end();
  await cleanup(t);
});

beforeEach(() => {
  worker.ctx = {};
  worker.bucket.clear();
  worker.data.clear();
  later(60);
});

describe("the roll call page", () => {
  it("shows what a page read straight from the database shows", async () => {
    await open();
    deploy();
    const held = data(await open());
    expect(held.seats).toHaveLength(MEMBERS + 6);
    expect(held.tiles).toHaveLength(MEMBERS);
    expect(held.memberships).toHaveLength(10);
    worker.ctx = null;
    worker.data.clear();
    expect(data(await open())).toEqual(held);
  });

  it("asks the database for nothing while its entry is fresh", async () => {
    await open();
    later(120);
    expect((await counting(() => open())).statements).toEqual([]);
  });

  it("on the next build sends stamps, not casts, committee seats, or districts", async () => {
    const first = await counting(() => open());
    expect(heavy(first.statements)).toHaveLength(5);
    deploy();
    const again = await counting(() => open());
    expect(heavy(again.statements)).toEqual([]);
    expect(again.rows).toBeLessThanOrEqual(5);
    expect(again.bytes).toBeLessThan(first.bytes / 5);
    console.log(`roll call page: ${first.rows} rows, ${first.bytes} bytes, then ${again.rows} rows, ${again.bytes} bytes`);
  });

  it("sends a second roll call of the chamber only its own casts", async () => {
    await open();
    const other = await counting(() => open(second));
    expect(heavy(other.statements)).toHaveLength(1);
    expect(heavy(other.statements)[0]).toMatch(/^select c\.cast_id/);
  });

  it.each<[string, () => Promise<unknown>, (v: Awaited<ReturnType<typeof open>>) => unknown, unknown]>([
    ["a corrected cast", () => c.query("update core.vote_casts set position = 'nay' where vote_id = $1 and person_id = $2", [core.voteId, people[0]]), (v) => v.seats.find((s) => s.personId === people[0])!.position, "nay"],
    ["a cast's party", () => c.query("update core.vote_casts set party_at_vote = 'Independent' where vote_id = $1 and person_id = $2", [core.voteId, people[1]]), (v) => v.seats.find((s) => s.personId === people[1])!.party, "Independent"],
    ["a member's name", () => c.query("update core.people set full_name = 'New Name' where id = $1", [people[2]]), (v) => v.seats.find((s) => s.personId === people[2])!.fullName, "New Name"],
    ["a new chair", () => c.query("update core.committee_members set role = 'member' where committee_id = $1 and role = 'chair'", [committee]), (v) => v.memberships.find((m) => m.id === committee)!.chairs, []],
    ["a renamed committee", () => c.query("update core.committees set name = 'Renamed' where id = $1", [committee]), (v) => v.committees.find((k) => k.id === committee)!.name, "Renamed"],
    ["another vote on the bill", () => c.query("update core.votes set bill_id = $1 where id = $2", [core.bills[0]!.id, second]), (v) => v.others.map((o) => o.motion), ["Second vote"]],
  ])("reads again after %s", async (_name, change, look, want) => {
    expect(look(await open())).not.toEqual(want);
    await change();
    deploy();
    expect(look(await open())).toEqual(want);
  });

  describe("reads again after a change to the bill's other roll calls, or to anyone on them", () => {
    // Two more roll calls of the first bill, on one day, and a member who voted only on those two,
    // once for the bill and once against it: they are in the page's "changed sides" list alone.
    const late: string[] = [];
    let switcher: string;
    let district: string;
    let role: string;
    type Page = Awaited<ReturnType<typeof open>>;
    const switched = (v: Page) => v.changed.members.find((m) => m.personId === switcher);

    beforeAll(async () => {
      // Both votes share a day and nothing else sets their order, so it falls to their ids; two made
      // in one millisecond have those at random. These are given in order.
      const ids = [randomUUID(), randomUUID()].sort();
      for (const [i, motion] of ["Morning vote", "Evening vote"].entries()) {
        const { rows } = await c.query<{ id: string }>(
          `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, direction, source_key, id)
           values ($1, $2, $3, '2027-03-05', $4, 'passage', 'majority_elected', 'roll_call', 'pass', 1, $5, $6) returning id`,
          [session, core.lower, core.bills[0]!.id, motion, `k1052-${t}-${motion}`, ids[i]],
        );
        late.push(rows[0]!.id);
      }
      const p = await c.query<{ id: string }>("insert into core.people (full_name, given_name, family_name, sort_name) values ('Sam Switch', 'Sam', 'Switch', $1) returning id", [`Switch-${t}`]);
      switcher = p.rows[0]!.id;
      people.push(switcher);
      district = (await c.query<{ id: string }>("select id from core.districts where chamber_id = $1 and plan_year = 2022 and code = '7'", [core.lower])).rows[0]!.id;
      role = (
        await c.query<{ id: string }>("insert into core.person_roles (person_id, chamber_id, party, start_date, district_id) values ($1, $2, 'Democratic', '2025-01-01', $3) returning id", [switcher, core.lower, district])
      ).rows[0]!.id;
      for (const [i, position] of ["aye", "nay"].entries()) {
        await c.query("insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, $2, 'Switch', $3)", [late[i], switcher, position]);
      }
      // As older casts are: no stored party or district, so the page takes them from the member's role.
      await c.query("update core.vote_casts set party_at_vote = null, district_at_vote = null where person_id = $1", [switcher]);
    });

    const rolls = (v: Page) => v.changed.rollCalls.map((r) => r.motion).filter((m) => m.endsWith("ing vote"));
    const others = (v: Page) => v.others.map((o) => o.motion).filter((m) => m.endsWith("ing vote"));
    const evening = ["Evening vote", "Morning vote"];
    beforeEach(() => c.query("update core.votes set voted_at = null, day_seq = null where id = any($1::uuid[])", [late]));
    const order = (column: string, first: string, last: string) => async () => {
      // The evening vote is given the earlier place, so both lists turn round.
      await c.query(`update core.votes set ${column} = $2 where id = $1`, [late[1], first]);
      await c.query(`update core.votes set ${column} = $2 where id = $1`, [late[0], last]);
    };

    it.each<[string, () => Promise<unknown>, (v: Page) => unknown, unknown]>([
      ["only their times (the vote-order backfill)", order("voted_at", "2027-03-05T09:00:00Z", "2027-03-05T17:00:00Z"), rolls, evening],
      ["only their order in the day (the same backfill)", order("day_seq", "1", "2"), others, ["Morning vote", "Evening vote"]],
      ["a member's name", () => c.query("update core.people set full_name = 'Samira Switch' where id = $1", [switcher]), (v) => switched(v)?.name, "Samira Switch"],
      ["a member's party", () => c.query("update core.person_roles set party = 'Republican' where id = $1", [role]), (v) => switched(v)?.party, "Republican"],
      ["a district's number", () => c.query("update core.districts set code = '7A' where id = $1", [district]), (v) => switched(v)?.district, "7A"],
      ["a cast's own party", () => c.query("update core.vote_casts set party_at_vote = 'Independent' where person_id = $1", [switcher]), (v) => switched(v)?.party, "Independent"],
      ["the chamber's name", () => c.query("update core.chambers set name = 'House of Delegates' where id = $1", [core.lower]), (v) => v.others[0]!.chamberName, "House of Delegates"],
      ["a vote's kind", () => c.query("update core.votes set record_kind = 'voice' where id = $1", [late[1]]), (v) => v.others.find((o) => o.motion === "Evening vote")!.recordKind, "voice"],
    ])("%s", async (_name, change, look, want) => {
      expect(look(await open())).not.toEqual(want);
      await change();
      deploy();
      expect(look(await open())).toEqual(want);
    });
  });

  it.each<[string, () => Promise<unknown>, (v: Awaited<ReturnType<typeof open>>) => unknown, unknown]>([
    ["a committee's kind", () => c.query("update core.committees set kind = 'rules' where jurisdiction_id = $1", [core.jurisdictionId]), (v) => v.seats.find((s) => s.personId === people[10])!.committeeKind, "rules"],
    ["a term's first day", () => c.query("update core.person_roles set start_date = '2015-01-01' where person_id = $1", [people[3]]), (v) => v.seats.find((s) => s.personId === people[3])!.tenureYears, 12],
    ["a seat on a joint committee", async () => {
      const { rows } = await c.query<{ id: string }>("insert into core.committees (jurisdiction_id, name, kind) values ($1, 'Joint', 'fiscal') returning id", [core.jurisdictionId]);
      await c.query("update core.committees set kind = 'policy' where jurisdiction_id = $1 and name <> 'Joint'", [core.jurisdictionId]);
      deploy();
      await open();
      await c.query("insert into core.committee_members (committee_id, person_id, session_id, role) values ($1, $2, $3, 'member')", [rows[0]!.id, people[11], session]);
    }, (v) => v.seats.find((s) => s.personId === people[11])!.committeeKind, "fiscal"],
    ["a redrawn tile", () => c.query("update core.district_tiles set col = 99 where district_id = (select id from core.districts where chamber_id = $1 and plan_year = 2022 and code = '5')", [core.lower]), (v) => v.tiles.find((x) => x.district === "5")!.col, 99],
  ])("reads again after %s", async (_name, change, look, want) => {
    expect(look(await open())).not.toEqual(want);
    await change();
    deploy();
    expect(look(await open())).toEqual(want);
  });

  it("keeps the makeup's committee seats for the chamber too", async () => {
    await c.query("update core.jurisdictions set kind = 'territory' where id = $1", [core.jurisdictionId]);
    try {
      const first = (await loadMakeup(core.abbr, "lower"))!;
      expect(first.memberships.length).toBeGreaterThan(5);
      deploy();
      worker.ctx = {};
      const again = await counting(() => loadMakeup(core.abbr, "lower"));
      expect(again.value!.memberships).toEqual(first.memberships);
      expect(heavy(again.statements)).toEqual([]);
    } finally {
      await c.query("update core.jurisdictions set kind = 'city' where id = $1", [core.jurisdictionId]);
    }
  });
});

describe("planOn", () => {
  const plan = (year: number, from: string, to: string | null) => ({ year, spans: [{ from, to }], tiles: [] });
  const plans = [plan(2012, "2013-01-01", "2023-01-01"), plan(2022, "2023-01-01", null)];
  it("takes the plan in effect, and the nearest one before the first", () => {
    expect(planOn(plans, "2020-05-05")!.year).toBe(2012);
    expect(planOn(plans, "2023-01-01")!.year).toBe(2022);
    expect(planOn(plans, "2001-05-05")!.year).toBe(2012);
    expect(planOn([], "2020-01-01")).toBeNull();
  });
});
