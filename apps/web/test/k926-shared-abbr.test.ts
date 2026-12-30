// K-926: a county or city may share a state's abbreviation (schema.sql, jurisdictions_abbr), so a
// read by the code alone must pick the legislature and never fail with "more than one row".
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { committeeFacts } from "@/lib/ai/subjects/facts/committee";
import { membersFor } from "@/lib/data/people";
import { pastHearingCount, pastHearings, upcomingHearings } from "@/lib/data/public";
import { admin, tag } from "./fixtures";

const t = tag();
// Longer than two letters, so it names no legislature another file seeds.
const AB = `k${t}`;
const KINDS = ["county", "city", "district"] as const;
const id = (kind: string) => `ocd-jurisdiction/test:k926-${t}-${kind}/government`;
const LOWER = `k926-${t}-lower`;
const JIDS = KINDS.map(id);
let c: Client;
let person: string;
let upcoming: string;
let countyCommittee: string;

const one = async (sql: string, values: unknown[]) => (await c.query<{ id: string }>(sql, values)).rows[0]!.id;

beforeAll(async () => {
  c = await admin();
  // 'district' is the legislature (as for D.C.); the county and the city only share its code.
  for (const kind of KINDS) {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, $2, $3, $4, 'America/Chicago', 'Test Legislature')`,
      [id(kind), kind, `K-926 ${kind} ${t}`, AB],
    );
  }
  await c.query(
    "insert into core.chambers (id, jurisdiction_id, kind, name, member_title) values ($1, $2, 'lower', 'House', 'Representative')",
    [LOWER, id("district")],
  );
  person = await one("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [`Ada ${t}`]);
  const district = await one(
    `insert into core.districts (chamber_id, plan_year, valid_from, code, name, geom, centroid)
     values ($1, 2022, '2022-01-01', '1', 'District 1', st_geogfromtext($2), st_centroid(st_geogfromtext($2))) returning id`,
    [LOWER, "MULTIPOLYGON(((-90 30,-89 30,-89 31,-90 31,-90 30)))"],
  );
  await c.query(
    "insert into core.person_roles (person_id, chamber_id, district_id, party, start_date) values ($1, $2, $3, 'Democratic', '2020-01-01')",
    [person, LOWER, district],
  );
  await c.query(
    `insert into core.hearings (jurisdiction_id, chamber_id, starts_at, status, source_key, content_hash, kind)
     values ($1, $2, now() - interval '2 days', 'held', $3, '\\x00', 'committee')`,
    [id("district"), LOWER, `k926-${t}`],
  );
  // An upcoming hearing with a bill, so the search's bill lookup really runs.
  const session = await one(
    `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
     values ($1, '2025-2026', '2025-2026', 'biennium', true, '2025-01-06') returning id`,
    [id("district")],
  );
  const bill = await one(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                             stage, content_hash, changed_at)
     values ($1, $2, $3, 'HB', 1, 'HB 1', 'Concerning rivers', 'in_committee', '\\x00', now()) returning id`,
    [id("district"), session, LOWER],
  );
  upcoming = await one(
    `insert into core.hearings (jurisdiction_id, chamber_id, starts_at, status, source_key, content_hash, kind)
     values ($1, $2, now() + interval '2 days', 'scheduled', $3, '\\x00', 'committee') returning id`,
    [id("district"), LOWER, `k926-${t}-next`],
  );
  await c.query("insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing')", [upcoming, bill]);
  // The county's own hearings, which must stay out of the legislature's lists.
  countyCommittee = await one(
    "insert into core.committees (jurisdiction_id, name) values ($1, $2) returning id",
    [id("county"), `County Board ${t}`],
  );
  for (const [days, status] of [[1, "scheduled"], [-1, "held"]] as const) {
    await c.query(
      `insert into core.hearings (jurisdiction_id, committee_id, starts_at, status, source_key, content_hash, kind)
       values ($1, $2, now() + make_interval(days => $3::int), $4, $5, '\\x00', 'committee')`,
      [id("county"), countyCommittee, days, status, `k926-${t}-county-${status}`],
    );
  }
});

afterAll(async () => {
  await c.query("delete from core.hearing_items where hearing_id = $1", [upcoming]);
  await c.query("delete from core.hearings where jurisdiction_id = any($1)", [JIDS]);
  await c.query("delete from core.committees where jurisdiction_id = any($1)", [JIDS]);
  await c.query("delete from core.bills where jurisdiction_id = any($1)", [JIDS]);
  await c.query("delete from core.sessions where jurisdiction_id = any($1)", [JIDS]);
  await c.query("delete from core.person_roles where chamber_id = $1", [LOWER]);
  await c.query("delete from core.districts where chamber_id = $1", [LOWER]);
  await c.query("delete from core.people where id = $1", [person]);
  await c.query("delete from core.chambers where jurisdiction_id = any($1)", [JIDS]);
  await c.query("delete from core.jurisdictions where id = any($1)", [JIDS]);
  await c.end();
});

describe("a county and a city that share a legislature's code", () => {
  it("still finds the reader's members", async () => {
    const members = await membersFor(c, { stateAbbr: AB, districts: [{ kind: "lower", code: "1" }] });
    expect(members.map((m) => m.personId)).toEqual([person]);
  });

  it("still lists and counts the legislature's past hearings", async () => {
    expect(await pastHearings(c, { abbr: AB })).toHaveLength(1);
    expect(await pastHearingCount(c, { abbr: AB })).toBe(1);
  });

  it("lists only the legislature's upcoming hearings for the code", async () => {
    const found = await upcomingHearings(c, { abbr: AB });
    expect(found.map((h) => h.id)).toEqual([upcoming]);
  });

  it("still shows a county committee its own upcoming hearing", async () => {
    const facts = await committeeFacts(c, countyCommittee, {
      ref: { kind: "committee", id: countyCommittee, base: countyCommittee, part: null },
      workspace: null,
    });
    expect(JSON.stringify(facts)).toContain("Upcoming hearings: 1 in the next 14 days");
  });

  it("still searches hearings by the code", async () => {
    const found = await upcomingHearings(c, { abbr: AB, q: "rivers" });
    expect(found.map((h) => h.id)).toEqual([upcoming]);
  });
});
