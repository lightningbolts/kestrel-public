// K-764 Done when: countBills and findBills never fail on a duplicate. Abbreviations are unique
// only within a kind (jurisdictions_abbr), so a state and a district may share one; the legislature
// filter must pick one legislature (the state) instead of failing with "more than one row
// returned by a subquery"; the district's bill stays out of every count and list.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { countBills, findBills, type BillLookupFilters } from "@/lib/data/lookups";
import { listBills } from "@/lib/data/public";
import { admin, tag } from "./fixtures";

const t = tag();
let db: Client;
let abbr: string;
const stateId = `ocd-jurisdiction/test:k764s-${t}/government`;
const districtId = `ocd-jurisdiction/test:k764d-${t}/government`;
let committee: string;
const personIds: string[] = [];

/** An unused code with this file's own y prefix; no legislature starts with y. */
async function freeAbbr(): Promise<string> {
  const offset = Number.parseInt(t.slice(0, 2), 16) % 26;
  for (let i = 0; i < 26; i++) {
    const candidate = `y${String.fromCharCode(97 + ((offset + i) % 26))}`;
    if (!(await db.query("select 1 from core.jurisdictions where abbr = $1", [candidate])).rowCount) return candidate;
  }
  throw new Error("No free test legislature code.");
}

async function seat(id: string, kind: "state" | "district") {
  await db.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, $2, $3, $4, 'America/Los_Angeles', $3)`,
    [id, kind, `K764 ${kind} ${t}`, abbr],
  );
  await db.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
     values ($1, $2, 'lower', 'House', 'Representative', 10)`,
    [`${id}-lower`, id],
  );
  const session = await db.query<{ id: string }>(
    `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
     values ($1, '2027-2028', '2027-28', 'biennium', true, '2027-01-11') returning id`,
    [id],
  );
  return { chamber: `${id}-lower`, session: session.rows[0]!.id };
}

async function bill(j: string, s: { chamber: string; session: string }, n: number, stage: string, on: string) {
  return (
    await db.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
         identifier, title, stage, classification, introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, $3, 'HB', $4, $5, $6, $7, array['bill'], $8, $8, $9, now()) returning id`,
      [j, s.session, s.chamber, n, `HB ${n}`, `K764 ${t} ${n}`, stage, on, Buffer.from([0])],
    )
  ).rows[0]!.id;
}

async function member(chamber: string, name: string, party: string): Promise<string> {
  const id = (
    await db.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [
      `${name} ${t}`,
    ])
  ).rows[0]!.id;
  personIds.push(id);
  await db.query("insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, $3, '2020-01-01')", [
    id,
    chamber,
    party,
  ]);
  return id;
}

beforeAll(async () => {
  db = await admin();
  abbr = await freeAbbr();
  const s = await seat(stateId, "state");
  const d = await seat(districtId, "district");
  committee = (
    await db.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name, short_name, kind, classification, active)
       values ($1, $2, $3, 'K764', 'policy', 'committee', true) returning id`,
      [stateId, s.chamber, `K764 committee ${t}`],
    )
  ).rows[0]!.id;
  const b1 = await bill(stateId, s, 1, "introduced", "2027-02-10");
  const b2 = await bill(stateId, s, 2, "in_committee", "2027-02-20");
  await bill(stateId, s, 3, "passed_origin", "2027-03-05");
  await bill(districtId, d, 4, "dead", "2027-02-15");
  const dem = await member(s.chamber, "Dana", "Democratic");
  const rep = await member(s.chamber, "Ray", "Republican");
  for (const [b, p, n] of [[b1, dem, "Dana"], [b2, rep, "Ray"]] as const) {
    await db.query("insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, $3, 'primary', 1)", [b, p, n]);
    await db.query(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, committee_id, description, action_hash)
       values ($1, 1, '2027-02-11', $2, 'committee', $3, 'Referred', decode(md5($4), 'hex'))`,
      [b, s.chamber, committee, `${b}-referred`],
    );
  }
});

afterAll(async () => {
  if (!db) return;
  try {
    const bills = "select id from core.bills where jurisdiction_id = any($1::text[])";
    const js = [[stateId, districtId]];
    await db.query(`delete from core.bill_actions where bill_id in (${bills})`, js);
    await db.query(`delete from core.bill_sponsors where bill_id in (${bills})`, js);
    await db.query("delete from core.bills where jurisdiction_id = any($1::text[])", js);
    await db.query("delete from core.committees where jurisdiction_id = $1", [stateId]);
    await db.query("delete from core.person_roles where person_id = any($1::uuid[])", [personIds]);
    await db.query("delete from core.people where id = any($1::uuid[])", [personIds]);
    await db.query("delete from core.sessions where jurisdiction_id = any($1::text[])", js);
    await db.query("delete from core.chambers where jurisdiction_id = any($1::text[])", js);
    await db.query("delete from core.jurisdictions where id = any($1::text[])", js);
  } finally {
    await db.end();
  }
});

const filters = (): BillLookupFilters => ({
  sponsor: null,
  stages: null,
  committee: null,
  introducedFrom: null,
  introducedTo: null,
  lastActionFrom: null,
  lastActionTo: null,
  classifications: null,
  billType: null,
  states: [abbr],
  query: null,
});
const asMap = (r: { groups: { key: string; count: number }[] }) =>
  Object.fromEntries(r.groups.map((g) => [g.key, g.count]));

describe("a state and a district that share an abbreviation", () => {
  it("counts every grouping exactly", async () => {
    const stage = await countBills(db, filters(), "stage");
    expect(stage.total).toBe(3);
    expect(asMap(stage)).toEqual({ introduced: 1, in_committee: 1, passed_origin: 1 });

    const state = await countBills(db, filters(), "state");
    expect(state.total).toBe(3);
    expect(asMap(state)).toEqual({ [abbr]: 3 });

    const month = await countBills(db, filters(), "month");
    expect(month.total).toBe(3);
    expect(asMap(month)).toEqual({ "2027-02": 2, "2027-03": 1 });

    const party = await countBills(db, filters(), "sponsor_party");
    expect(party.total).toBe(3);
    expect(asMap(party)).toEqual({ Democratic: 1, Republican: 1, Unknown: 1 });

    const byCommittee = await countBills(db, filters(), "committee");
    expect(byCommittee.total).toBe(3);
    expect(asMap(byCommittee)).toEqual({ [committee]: 2, "No committee": 1 });
  });

  it("lists the state's bills under the shared code", async () => {
    const rows = await findBills(db, filters(), null, 10);
    expect(rows.map((r) => r.identifier).sort()).toEqual(["HB 1", "HB 2", "HB 3"]);
  });

  it("lists one session of the state when the district names it too", async () => {
    const rows = await listBills(db, { abbrs: [abbr], session: "2027-2028", limit: 10 });
    expect(rows.map((r) => r.identifier).sort()).toEqual(["HB 1", "HB 2", "HB 3"]);
  });
});
