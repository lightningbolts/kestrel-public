// K-71 My legislators' record (spec section 18, B10; design spec section 9): on /reps, a signed-in
// reader sees one row per bill they track or took a position on, one column per legislator, with
// each member's latest floor vote, Aye or Nay. It is private:
// another user on the same pooled connection never sees it, and a signed-out reader gets no table.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace } from "@/lib/db";
import { createList } from "@/lib/data/lists";
import { trackBill } from "@/lib/data/track";
import { myLegislatorsRecord } from "@/lib/data/myRecord";
import type { Member } from "@/lib/data/people";
import type { DistrictChoice } from "@/lib/data/districts";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";

const page = vi.hoisted(() => ({
  userId: null as string | null,
  choice: null as DistrictChoice | null,
  members: [] as Member[],
}));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => page.userId }));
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
vi.mock("@/lib/data/follows", async (orig) => ({
  ...(await orig<object>()),
  followTargets: async () => ({ workspaces: [] }),
}));

const t = tag();
let core: Core;
let c: Client;
let shared: Client;
let alice: { id: string };
let bob: { id: string };
const people: Record<string, string> = {};
const votes: Record<string, string> = {};
let hb9Id: string;

function member(name: string, party: string): Member {
  return {
    personId: people[name]!, name: `${name} ${t}`, party, chamberId: core.lower, chamberName: "House of Representatives",
    jurisdictionId: core.jurisdictionId, memberTitle: "Representative", kind: "lower", district: "15", seatLabel: null,
    title: null, imageUrl: null, contact: {}, links: [], since: "2025-01-13", adapter: null, asOf: null,
    timeZone: "America/Los_Angeles",
  };
}

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  for (const name of ["Moreno", "Diaz", "Fox"]) {
    const r = await c.query<{ id: string }>(
      "insert into core.people (full_name, sort_name) values ($1, $1) returning id",
      [`${name} ${t}`],
    );
    people[name] = r.rows[0]!.id;
  }
  // makeCore's roll call on HB 1: Moreno aye, Diaz nay, Fox nay.
  votes.hb1 = core.voteId;
  for (const name of ["Moreno", "Diaz", "Fox"]) {
    await c.query("update core.vote_casts set person_id = $1 where vote_id = $2 and name_raw = $3", [
      people[name], core.voteId, name,
    ]);
  }
  const sessionId = (await c.query<{ id: string }>("select session_id as id from core.votes where id = $1", [core.voteId]))
    .rows[0]!.id;
  // A roll call on each other bill: HB 2 (Alice took a position), HB 3 (only Bob tracks it).
  for (const [key, bill, moreno, diaz] of [
    ["hb2", core.bills[1]!.id, "nay", "aye"],
    ["hb3", core.bills[2]!.id, "aye", "aye"],
  ] as const) {
    const v = await c.query<{ id: string }>(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                               record_kind, result, reported_counts, counts_match, source_key)
       values ($1, $2, $3, '2027-02-25', 'Final passage', 'passage', 'majority_elected', 'roll_call',
               'pass', '{"aye": 1, "nay": 1}', true, $4) returning id`,
      [sessionId, core.lower, bill, `k71-${t}-${key}`],
    );
    votes[key] = v.rows[0]!.id;
    await c.query(
      `insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, $2, 'Moreno', $3), ($1, $4, 'Diaz', $5)`,
      [v.rows[0]!.id, people.Moreno, moreno, people.Diaz, diaz],
    );
  }
  // An older second-reading roll call on HB 1: the row shows each member's newest vote instead.
  const older = await c.query<{ id: string }>(
    `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                             record_kind, result, reported_counts, counts_match, source_key)
     values ($1, $2, $3, '2027-02-10', 'Amendment 4', 'amendment', 'majority_voting', 'roll_call',
             'fail', '{"aye": 1, "nay": 1}', true, $4) returning id`,
    [sessionId, core.lower, core.bills[0]!.id, `k71-${t}-older`],
  );
  votes.older = older.rows[0]!.id;
  await c.query(
    `insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, $2, 'Moreno', 'nay'), ($1, $3, 'Fox', 'aye')`,
    [votes.older, people.Moreno, people.Fox],
  );
  // HB 9, which Alice tracks, has no floor vote yet.
  const hb9 = await c.query<{ id: string }>(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                             identifier, title, stage, introduced_on, content_hash, changed_at)
     values ($1, $2, $3, 'HB', 9, 'HB 9', 'Concerning ferries', 'in_committee', '2027-01-20', '\\x00', now())
     returning id`,
    [core.jurisdictionId, sessionId, core.lower],
  );
  hb9Id = hb9.rows[0]!.id;
  // A committee vote on HB 1 is not a floor roll call and stays out.
  const committee = await c.query<{ id: string }>(
    `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                             record_kind, result, reported_counts, source_key)
     values ($1, $2, $3, '2027-02-03', 'Do pass', 'committee', 'majority_committee', 'committee_report', 'pass', '{}', $4)
     returning id`,
    [sessionId, core.lower, core.bills[0]!.id, `k71-${t}-committee`],
  );
  votes.committee = committee.rows[0]!.id;

  alice = await makeUser(t, "Alice");
  bob = await makeUser(t, "Bob");
  const aliceWs = await makeWorkspace(alice.id, `alice-${t}`, "Alice");
  await makeWorkspace(bob.id, `bob-${t}`, "Bob");
  await inWorkspace(alice.id, `alice-${t}`, async (tx) => {
    const list = await createList(tx, "Watchlist", null);
    await trackBill(tx, list, core.bills[0]!.id);
    await trackBill(tx, list, hb9Id);
  });
  await inWorkspace(bob.id, `bob-${t}`, async (tx) => {
    const list = await createList(tx, "Watchlist", null);
    await trackBill(tx, list, core.bills[2]!.id);
  });
  // A position Alice set on HB 2 counts as a bill she follows.
  await c.query(
    "insert into app.positions (workspace_id, bill_id, grade, tags, set_by) values ($1, $2, 'oppose', '{}', $3)",
    [aliceWs, core.bills[1]!.id, alice.id],
  );
  shared = await webClient();
});

afterAll(async () => {
  await shared?.end();
  await cleanup(t);
  await c.query("delete from core.people where id = any($1)", [Object.values(people)]);
  await c.end();
});

const ids = () => [people.Moreno!, people.Diaz!, people.Fox!];

describe("my legislators' record", () => {
  it("gives one row per followed bill with each member's newest floor vote", async () => {
    const record = await myLegislatorsRecord(alice.id, ids());
    // HB 2 (voted 2027-02-25) before HB 1 (2027-02-20); HB 3 is Bob's; HB 9 has no vote.
    expect(record.rows.map((r) => r.billId)).toEqual([core.bills[1]!.id, core.bills[0]!.id]);
    expect(record.unvoted).toBe(1);
    const [hb2, hb1] = record.rows;
    expect(hb1!.casts.get(people.Moreno!)).toMatchObject({ position: "aye", voteId: votes.hb1 });
    expect(hb1!.casts.get(people.Diaz!)).toMatchObject({ position: "nay", voteId: votes.hb1 });
    expect(hb1!.casts.get(people.Fox!)).toMatchObject({ position: "nay", voteId: votes.hb1 });
    expect(hb1!.lastVotedOn).toBe("2027-02-20");
    expect(hb2!.casts.get(people.Moreno!)).toMatchObject({ position: "nay", voteId: votes.hb2 });
    expect(hb2!.casts.get(people.Diaz!)).toMatchObject({ position: "aye", voteId: votes.hb2 });
    expect(hb2!.casts.get(people.Fox!)).toBeUndefined();
  });

  it("never shows one user's record to another on the same pooled connection", async () => {
    const a = await myLegislatorsRecord(alice.id, ids(), { client: shared });
    const b = await myLegislatorsRecord(bob.id, ids(), { client: shared });
    expect(a.rows.map((r) => r.billId)).toContain(core.bills[0]!.id);
    expect(b.rows.map((r) => r.billId)).toEqual([core.bills[2]!.id]);
    expect(b.unvoted).toBe(0);
    const after = await shared.query<{ v: string | null }>("select current_setting('app.user_id', true) as v");
    expect(after.rows[0]?.v ?? "").toBe("");
  });

  it("is empty for a reader who tracks nothing and for no members", async () => {
    const carol = await makeUser(t, "Carol");
    expect(await myLegislatorsRecord(carol.id, ids())).toMatchObject({ rows: [], unvoted: 0 });
    expect(await myLegislatorsRecord(alice.id, [])).toMatchObject({ rows: [], unvoted: 3 });
  });

  it("shows the table with Aye and Nay to a signed-in reader on /reps", async () => {
    page.userId = alice.id;
    page.choice = { stateAbbr: core.abbr, districts: [{ kind: "lower", code: "15" }] };
    page.members = [member("Moreno", "Democratic"), member("Diaz", "Republican")];
    const html = await renderReps();
    expect(html).toContain("On the bills you track");
    const section = html.slice(html.indexOf("On the bills you track"));
    expect(section).toContain("latest vote to pass a bill, agree to changes, or override a veto. Otherwise, their latest floor vote.");
    expect(section).toContain("<th>Latest vote shown</th>");
    expect(section).toContain("Only you can see this table.");
    // One row per bill: HB 2 and HB 1, each cell linked to the member's newest roll call on it.
    expect(section.match(/<tbody>[\s\S]*<\/tbody>/)![0].match(/<tr>/g)).toHaveLength(2);
    expect(section).toContain(`/votes/${votes.hb1}`);
    expect(section).toContain(`/votes/${votes.hb2}`);
    expect(section).not.toContain(`/votes/${votes.older}`);
    expect(section).not.toContain(`/votes/${votes.hb3}`);
    expect(section).not.toContain(`/votes/${votes.committee}`);
    expect(section).toContain("1 other bill you track has no floor vote by your legislators yet.");
    expect(section).toContain("Aye");
    expect(section).toContain("Nay");
    expect(section).not.toMatch(/>(Yes|No)</);
  });

  it("gives a signed-out reader no table, only the way to sign in", async () => {
    page.userId = null;
    const html = await renderReps();
    expect(html).toContain("On the bills you track");
    const section = html.slice(html.indexOf("On the bills you track"));
    expect(section).not.toContain(`/votes/${votes.hb1}`);
    expect(section).toContain("/sign-in?redirect_url=%2Freps");
  });

  it("shows the address field, and no record, to a reader with no districts", async () => {
    for (const userId of [null, alice.id]) {
      page.userId = userId;
      page.choice = null;
      const html = await renderReps();
      expect(html).toContain('id="address"');
      expect(html).not.toContain("On the bills you track");
      expect(html).not.toContain(`/votes/${votes.hb1}`);
    }
  });
});

async function renderReps(): Promise<string> {
  const { default: RepsPage } = await import("@/app/(public)/reps/(index)/page");
  return renderToStaticMarkup(await RepsPage({ searchParams: Promise.resolve({}) }));
}
