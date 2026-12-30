// K-726 facts builders (decision 0702): each public subject kind's builder against a seeded local
// database. Checks the exact facts text, its links, its as-of time, the list caps, the statements
// it sends, and that a missing id is null. The last block runs the K-725 routes with these real
// builders and the recorded provider, one call each.
import type { Client } from "pg";
import { randomUUID } from "node:crypto";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { asUser } from "@/lib/db";
import type { ClientBase } from "pg";
import { admin, cleanup, makeCore, makeUser, tag, type Core } from "./fixtures";
import { fakeFetch } from "./ai-fixtures";
import { factsBuilder, type FactsBuilder } from "@/lib/ai/subjects/facts";
import { personFacts, PERSON_UNITY_SQL } from "@/lib/ai/subjects/facts/person";
import { committeeFacts } from "@/lib/ai/subjects/facts/committee";
import { voteFactsBuilder } from "@/lib/ai/subjects/facts/vote";
import { dashboardFacts } from "@/lib/ai/subjects/facts/dashboard";
import { trendFacts, SCOPE_SQL, WEEKS_SQL } from "@/lib/ai/subjects/facts/trend";
import { districtMapFacts, DISTRICT_SQL, MAP_SQL, SHAPES_SQL } from "@/lib/ai/subjects/facts/district_map";
import type { National } from "@/lib/data/dashboards";
import type { SubjectRef } from "@/lib/ai/subjects/presets";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const { POST: generatePost } = await import("@/app/api/ai/generate/route");

const t = tag();
const ABBR = `t${t}`;
const MAP_KEY = `${ABBR}-lower`;
const EMPTY_MAP_KEY = `${ABBR}-empty`;
const EMPTY_ABBR = `e${t}`;
const RUN_AT = "2026-11-20T12:00:00.000Z";
const PANEL_AT = "2026-11-20T06:00:00.000Z";
const WEEK_AT = "2026-11-20T06:30:00.000Z";
const MAP_AT = "2026-11-20T07:00:00.000Z";
const AS_OF = "2026-11-20T12:00:00.000Z";

const p1 = randomUUID();
const p2 = randomUUID();
const p3 = randomUUID();
const p4 = randomUUID();
const p5 = randomUUID();
const committeeId = randomUUID();
const emptyCommitteeId = randomUUID();
const mapKey = MAP_KEY;
let h1: string;
let h2: string;
let h3: string;
let olderSessionId: string;
const districtIds: string[] = [];
const figureIds = {
  summary: randomUUID(),
  seatsAll: randomUUID(),
  seatsDem: randomUUID(),
  seatsRep: randomUUID(),
  seatsUpperAll: randomUUID(),
  seatsUpperDem: randomUUID(),
  seatsUpperRep: randomUUID(),
  sponsored0: randomUUID(),
  unity0: randomUUID(),
  enacted0: randomUUID(),
};
const subject = (kind: string, id: string): SubjectRef => ({
  kind: kind as SubjectRef["kind"],
  id,
  base: id,
  part: null,
});

let core: Core;
let db: Client;
let sessionId: string;
let runId: string;
let userId: string;

function counted(client: ClientBase): { client: ClientBase; count: () => number } {
  let n = 0;
  const wrapped = new Proxy(client, {
    get(target, prop, receiver) {
      if (prop === "query") {
        return (...args: unknown[]) => {
          n += 1;
          return (target.query as (...a: unknown[]) => unknown)(...args);
        };
      }
      return Reflect.get(target, prop, receiver);
    },
  });
  return { client: wrapped, count: () => n };
}

/** Run one builder as an anonymous public reader, and the statements it sent. */
async function build(
  fn: FactsBuilder,
  id: string,
  ref: SubjectRef,
): Promise<{ result: Awaited<ReturnType<FactsBuilder>>; statements: number }> {
  return asUser(
    null,
    async (_db, client) => {
      const c = counted(client);
      const result = await fn(c.client, id, { ref, workspace: null });
      return { result, statements: c.count() };
    },
    { readOnly: true },
  );
}

/** A new SQL statement's generic plan uses an index (decision 0687). */
async function indexPlan(sql: string, params: unknown[]): Promise<string> {
  const literal = (value: unknown) => (typeof value === "number" ? String(value) : `'${String(value).replace(/'/g, "''")}'`);
  await db.query("begin");
  try {
    await db.query("set local plan_cache_mode = force_generic_plan");
    // The local seed is small, so the planner would prefer a sequential scan; this shows the
    // index the same generic plan reads once the table has a map's worth of rows.
    await db.query("set local enable_seqscan = off");
    // A bitmap scan can hide a full-index scan, so require a plain index scan of the named index.
    await db.query("set local enable_bitmapscan = off");
    await db.query("deallocate all");
    await db.query(`prepare k726_explain as ${sql}`);
    const { rows } = await db.query<{ "QUERY PLAN": string }>(
      `explain (costs off) execute k726_explain(${params.map(literal).join(", ")})`,
    );
    return rows.map((r) => r["QUERY PLAN"]).join("\n");
  } finally {
    await db.query("rollback");
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  db = await admin();
  await db.query("update core.jurisdictions set kind = 'state', name = $2, legislature_name = $3 where id = $1", [
    core.jurisdictionId,
    `Test ${t}`,
    `Test ${t} Legislature`,
  ]);
  sessionId = (
    await db.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId])
  ).rows[0]!.id;
  runId = (
    await db.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
       values ('k726-test', $1, 'live', 'succeeded', $2::timestamptz - interval '1 hour', $2, 'k726')
       returning id`,
      [core.jurisdictionId, RUN_AT],
    )
  ).rows[0]!.id;
  // An older session, so a person with unity only there must not print its figures under the
  // newest session's name.
  olderSessionId = (
    await db.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13') returning id`,
      [core.jurisdictionId],
    )
  ).rows[0]!.id;

  // Twelve base districts for the lower chamber, so a whole map has a top and a bottom ten.
  await db.query(
    `insert into core.districts (chamber_id, plan_year, valid_from, code, name, seats, geom, centroid)
     select $1, 2022, '2022-01-01', n::text, 'District ' || n, 1,
            ST_Multi(ST_GeomFromText('POLYGON((' || (n * 2) || ' 0, ' || (n * 2 + 1) || ' 0, ' ||
              (n * 2 + 1) || ' 1, ' || (n * 2) || ' 1, ' || (n * 2) || ' 0))', 4326))::geography,
            ST_GeomFromText('POINT(' || (n * 2 + 0.5) || ' 0.5)', 4326)::geography
       from generate_series(1, 12) n`,
    [core.lower],
  );
  const districts = (
    await db.query<{ id: string; code: string }>("select id, code from core.districts where chamber_id = $1 order by code::int", [
      core.lower,
    ])
  ).rows;
  districtIds.push(...districts.map((d) => d.id));

  for (const [id, name, sort, party, district] of [
    [p1, "Ana Ruiz", "Ruiz, Ana", "Democratic", "12"],
    [p2, "Ben Lee", "Lee, Ben", "Democratic", "3"],
    [p3, "Cara Diaz", "Diaz, Cara", "Republican", "9"],
  ] as const) {
    await db.query(
      `insert into core.people (id, full_name, given_name, family_name, sort_name, last_run_id)
       values ($1, $2, split_part($2, ' ', 1), split_part($2, ' ', 2), $3, $4)`,
      [id, name, sort, runId],
    );
    await db.query(
      `insert into core.person_roles (person_id, chamber_id, district_id, party, start_date, voting)
       values ($1, $2, $3, $4, '2023-01-10', true)`,
      [id, core.lower, districts.find((d) => d.code === district)!.id, party],
    );
  }
  // Two more members in the upper chamber: one with no votes at all, and one with unity in two
  // chambers. Neither touches the lower chamber's live makeup, so the committee golden stays put.
  for (const [id, name, sort, party] of [
    [p4, "Dana Ito", "Ito, Dana", "Independent"],
    [p5, "Eli Stone", "Stone, Eli", "Democratic"],
  ] as const) {
    await db.query(
      `insert into core.people (id, full_name, given_name, family_name, sort_name, last_run_id)
       values ($1, $2, split_part($2, ' ', 1), split_part($2, ' ', 2), $3, $4)`,
      [id, name, sort, runId],
    );
    await db.query(
      `insert into core.person_roles (person_id, chamber_id, party, start_date, voting)
       values ($1, $2, $3, '2023-01-10', true)`,
      [id, core.upper, party],
    );
  }

  // Two prime sponsorships for Ana, and the makeCore rolls get people and a direction.
  for (const [i, bill] of core.bills.slice(0, 2).entries()) {
    await db.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)
       values ($1, $2, 'Ana Ruiz', 'primary', $3, '2027-01-12')`,
      [bill.id, p1, i + 1],
    );
  }
  await db.query("update core.votes set direction = 1, last_run_id = $2 where id = $1", [core.voteId, runId]);
  await db.query(
    `update core.vote_casts set person_id = $1 where vote_id = $2 and name_raw = 'Moreno'`,
    [p1, core.voteId],
  );
  await db.query(
    `update core.vote_casts set person_id = $1 where vote_id = $2 and name_raw = 'Lee'`,
    [p2, core.voteId],
  );
  await db.query(
    `update core.vote_casts set person_id = $1 where vote_id = $2 and name_raw = 'Park'`,
    [p3, core.voteId],
  );
  await db.query(
    `update core.vote_casts set district_at_vote = '15' where vote_id = $1 and name_raw = 'Fox'`,
    [core.voteId],
  );
  // A second roll call on the same bill, in the other direction: Ana changed sides.
  const vote2 = (
    await db.query<{ id: string }>(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                               direction, record_kind, result, reported_counts, counts_match, source_key, last_run_id)
       values ($1, $2, $3, '2027-02-21', 'Concurrence', 'concurrence', 'majority_elected', -1,
               'roll_call', 'pass', '{}', null, $4, $5) returning id`,
      [sessionId, core.lower, core.bills[0]!.id, `k726-${t}-vote2`, runId],
    )
  ).rows[0]!.id;
  await db.query(
    `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote) values
     ($1, $2, 'Ana Ruiz', 'aye', 'Democratic', '15'),
     ($1, $3, 'Ben Lee', 'nay', 'Democratic', '3'),
     ($1, $4, 'Cara Diaz', 'nay', 'Republican', '9')`,
    [vote2, p1, p2, p3],
  );

  await db.query(
    "insert into ml.member_vote_refreshes (jurisdiction_id, refreshed_at, full_at) values ($1, $2, $2)",
    [core.jurisdictionId, RUN_AT],
  );
  await db.query(
    `insert into ml.member_session_votes (person_id, session_id, jurisdiction_id, roll_calls, last_voted_on,
       aye, nay, not_voting, broke, computed_at)
     values ($1, $2, $3, 12, '2027-02-21', 7, 4, 1, 1, $4)`,
    [p1, sessionId, core.jurisdictionId, RUN_AT],
  );
  await db.query(
    "insert into ml.member_party_breaks (person_id, session_id, vote_id, jurisdiction_id) values ($1, $2, $3, $4)",
    [p1, sessionId, core.voteId, core.jurisdictionId],
  );
  await db.query(
    `insert into ml.member_party_unity (person_id, session_id, chamber_id, jurisdiction_id, with_party,
       eligible, broke_with_party)
     values ($1, $2, $3, $4, 9, 11, 2)`,
    [p1, sessionId, core.lower, core.jurisdictionId],
  );
  // Cara has a current voting record but unity only in the older session: it must not be printed.
  await db.query(
    `insert into ml.member_session_votes (person_id, session_id, jurisdiction_id, roll_calls, last_voted_on,
       aye, nay, not_voting, broke, computed_at)
     values ($1, $2, $3, 4, '2027-02-21', 3, 1, 0, 0, $4)`,
    [p3, sessionId, core.jurisdictionId, RUN_AT],
  );
  await db.query(
    `insert into ml.member_party_unity (person_id, session_id, chamber_id, jurisdiction_id, with_party,
       eligible, broke_with_party)
     values ($1, $2, $3, $4, 2, 4, 2)`,
    [p3, olderSessionId, core.lower, core.jurisdictionId],
  );
  // Eli held both chambers in the newest session: one unity line for each.
  await db.query(
    `insert into ml.member_session_votes (person_id, session_id, jurisdiction_id, roll_calls, last_voted_on,
       aye, nay, not_voting, broke, computed_at)
     values ($1, $2, $3, 6, '2027-02-21', 5, 1, 0, 0, $4)`,
    [p5, sessionId, core.jurisdictionId, RUN_AT],
  );
  await db.query(
    `insert into ml.member_party_unity (person_id, session_id, chamber_id, jurisdiction_id, with_party,
       eligible, broke_with_party)
     values ($1, $2, $3, $4, 8, 10, 2), ($1, $2, $5, $4, 4, 6, 2)`,
    [p5, sessionId, core.lower, core.jurisdictionId, core.upper],
  );

  await db.query(
    `insert into core.committees (id, jurisdiction_id, chamber_id, name, kind, classification, active, source_key, last_run_id)
     values ($1, $2, $3, 'House Housing Committee', 'policy', 'committee', true, $4, $5)`,
    [committeeId, core.jurisdictionId, core.lower, `k726-${t}-committee`, runId],
  );
  await db.query(
    `insert into core.committee_members (committee_id, person_id, session_id, role, start_date) values
     ($1, $2, $3, 'chair', '2023-01-10'),
     ($1, $4, $3, 'vice_chair', '2023-01-10'),
     ($1, $5, $3, 'member', '2023-01-10')`,
    [committeeId, p1, sessionId, p2, p3],
  );
  // A joint committee with no members and no hearings, for the "not recorded" golden.
  await db.query(
    `insert into core.committees (id, jurisdiction_id, chamber_id, name, kind, classification, active, source_key, last_run_id)
     values ($1, $2, null, 'Joint Rules Committee', 'policy', 'committee', true, $3, $4)`,
    [emptyCommitteeId, core.jurisdictionId, `k726-${t}-empty-committee`, runId],
  );
  // A legislature with no dashboard panels, for the unloaded golden.
  await db.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'state', $2, $3, 'America/Los_Angeles', $4)`,
    [`ocd-jurisdiction/test:k726-empty-${t}/government`, `Empty ${t}`, EMPTY_ABBR, `Empty ${t} Legislature`],
  );

  const hearing = async (key: string, startsAt: string, items: string[]) => {
    const id = (
      await db.query<{ id: string }>(
        `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, starts_at, location,
                                    status, source_key, content_hash, last_run_id)
         values ($1, $2, $3, $4, $5, 'Olympia, Room A', 'scheduled', $6, '\\x00', $7) returning id`,
        [core.jurisdictionId, sessionId, core.lower, committeeId, startsAt, key, runId],
      )
    ).rows[0]!.id;
    for (const [i, billId] of items.entries()) {
      await db.query(
        `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, $2, $3, 'public_hearing')`,
        [id, i + 1, billId],
      );
    }
    return id;
  };
  await hearing(`k726-${t}-h1`, "2026-12-14T18:00:00.000Z", [core.bills[0]!.id, core.bills[1]!.id]).then((id) => (h1 = id));
  await hearing(`k726-${t}-h2`, "2026-12-16T18:00:00.000Z", [core.bills[2]!.id]).then((id) => (h2 = id));
  await hearing(`k726-${t}-h3`, "2026-12-07T18:00:00.000Z", [core.bills[0]!.id]).then((id) => (h3 = id));

  // The dashboard's precomputed panels and figures for the test legislature.
  await db.query(
    `insert into ml.dashboard_panels (scope, panel, jurisdiction_id, session_id, computed_at, sources, facts) values
     ($1, 'summary', $2, $3, $4, $5, '{"billTypes":["all","bills"],"billCounts":{"|introduced":3}}'),
     ($1, 'makeup', $2, $3, $4, $5, $6)`,
    [
      ABBR,
      core.jurisdictionId,
      sessionId,
      PANEL_AT,
      JSON.stringify([{ adapter: "k726-test", asOf: RUN_AT }]),
      JSON.stringify({ control: { [core.lower]: { name: "House of Representatives", majority: "Democratic" } } }),
    ],
  );
  await db.query(
    `insert into ml.dashboard_figures (id, scope, panel, chamber_id, grp, label, measure, value, bill_ids, ord) values
     ($1, $2, 'summary', null, '*', 'Bills introduced', 'introduced', 3, $3::uuid[], 1)`,
    [figureIds.summary, ABBR, core.bills.map((b) => b.id)],
  );
  await db.query(
    `insert into ml.dashboard_figures (id, scope, panel, chamber_id, grp, label, measure, value, person_ids, ord) values
     ($1, $4, 'makeup', $5, '*', 'All members', 'seats', 3, $6::uuid[], 1),
     ($2, $4, 'makeup', $5, 'Democratic', 'Democrats', 'seats', 2, $7::uuid[], 2),
     ($3, $4, 'makeup', $5, 'Republican', 'Republicans', 'seats', 1, $8::uuid[], 3)`,
    [figureIds.seatsAll, figureIds.seatsDem, figureIds.seatsRep, ABBR, core.lower, [p1, p2, p3], [p1, p2], [p3]],
  );
  // The second chamber's makeup, so the facts name the chamber and two "Democrats" lines differ.
  await db.query(
    `insert into ml.dashboard_figures (id, scope, panel, chamber_id, grp, label, measure, value, person_ids, ord) values
     ($1, $4, 'makeup', $5, '*', 'All members', 'seats', 1, $6::uuid[], 4),
     ($2, $4, 'makeup', $5, 'Democratic', 'Democrats', 'seats', 1, $7::uuid[], 5),
     ($3, $4, 'makeup', $5, 'Republican', 'Republicans', 'seats', 0, $8::uuid[], 6)`,
    [figureIds.seatsUpperAll, figureIds.seatsUpperDem, figureIds.seatsUpperRep, ABBR, core.upper, [p4], [p4], []],
  );

  await db.query(
    `insert into ml.dashboard_weeks (scope, bill_type, week, introduced, enacted, acted, actions,
       introduced_count, enacted_count, acted_count, introduced_enacted, computed_at) values
     ($1, 'all', '2026-11-02', $2::uuid[], $2::uuid[], $2::uuid[], 2, 1, 0, 1, 0, $5),
     ($1, 'all', '2026-11-09', $3::uuid[], $3::uuid[], $3::uuid[], 5, 4, 1, 3, 1, $5),
     ($1, 'all', '2026-11-16', $4::uuid[], $4::uuid[], $4::uuid[], 3, 2, 2, 2, 2, $5)`,
    [ABBR, [core.bills[0]!.id], [core.bills[1]!.id], [core.bills[2]!.id], WEEK_AT],
  );
  // Enough distinct scopes that the generic plan shows the primary-key range the builder relies
  // on, rather than the wider (bill_type, week) index a nearly empty test table would choose.
  await db.query(
    `insert into ml.dashboard_weeks (scope, bill_type, week, introduced, enacted, acted, actions,
       introduced_count, enacted_count, acted_count, introduced_enacted, computed_at)
     select $1 || '-' || n, 'all', date '2020-01-06' + (n % 100) * 7,
            '{}', '{}', '{}', 1, 0, 0, 0, 0, $2
       from generate_series(1, 300) n`,
    [`k726-fill-${t}`, WEEK_AT],
  );
  await db.query("analyze ml.dashboard_weeks");

  await db.query(
    `insert into ml.district_maps (map_key, jurisdiction_id, chamber_id, name, computed_at, bbox)
     values ($1, $2, $3, $4, $5, $6::float8[])`,
    [mapKey, core.jurisdictionId, core.lower, `Test ${t} House districts`, MAP_AT, [-123, 46, -122, 48]],
  );
  for (const [i, d] of districts.entries()) {
    const figures: Record<string, { id: string; value: number; bills: number }> = {
      sponsored: { id: randomUUID(), value: i + 1, bills: i + 1 },
    };
    if (i === 5) {
      figures.unity = { id: figureIds.unity0, value: 87.5, bills: 0 };
      figures.enacted = { id: figureIds.enacted0, value: 3, bills: 6 };
      figures.sponsored = { id: figureIds.sponsored0, value: 6, bills: 6 };
    }
    await db.query(
      `insert into ml.district_shapes (map_key, district_id, code, name, seats, members, figures)
       values ($1, $2, $3, $4, 1, $5, $6)`,
      [
        mapKey,
        d.id,
        d.code,
        `District ${d.code}`,
        JSON.stringify(i === 5 ? [{ id: p1, name: "Ana Ruiz", party: "Democratic", seat: "Position 1" }] : []),
        JSON.stringify(figures),
      ],
    );
  }
  // A map with no districts, for the "no districts are recorded" golden.
  await db.query(
    `insert into ml.district_maps (map_key, jurisdiction_id, chamber_id, name, computed_at, bbox)
     values ($1, $2, $3, $4, $5, $6::float8[])`,
    [EMPTY_MAP_KEY, core.jurisdictionId, core.upper, `Empty ${t} Senate districts`, MAP_AT, [-123, 46, -122, 48]],
  );

  userId = (await makeUser(t, "Kai")).id;
});

afterAll(async () => {
  const subjects = [
    `person:${p1}`,
    `committee:${committeeId}`,
    `vote:${core.voteId}`,
    `dashboard:${ABBR}`,
    `dashboard:${ABBR}/summary`,
    `trend:${ABBR}@2026-11-02..2026-11-16`,
    `district_map:${mapKey}`,
    `district_map:${mapKey}/${districtIds[5]!}`,
  ];
  await db.query("delete from app.ai_generations where user_id = $1", [userId]);
  // Rows store the bare id under subject_kind, so match both parts of "kind:id".
  await db.query(
    "delete from app.ai_outputs where (subject_kind || ':' || subject_id) = any($1::text[])",
    [subjects],
  );
  await db.query("delete from ml.dashboard_weeks where scope = $1", [ABBR]);
  await db.query("delete from ml.dashboard_weeks where scope like $1", [`k726-fill-${t}-%`]);
  await db.query("delete from ml.dashboard_panels where scope = $1", [ABBR]);
  await db.query("delete from ml.district_maps where map_key = any($1::text[])", [[mapKey, EMPTY_MAP_KEY]]);
  await db.query("delete from ml.member_party_unity where person_id = any($1::uuid[])", [[p1, p3, p5]]);
  await db.query("delete from ml.member_party_breaks where person_id = $1", [p1]);
  await db.query("delete from ml.member_session_votes where person_id = any($1::uuid[])", [[p1, p3, p5]]);
  await db.query("delete from ml.member_vote_refreshes where jurisdiction_id = $1", [core.jurisdictionId]);
  await db.query("delete from core.hearings where committee_id = any($1::uuid[])", [[committeeId, emptyCommitteeId]]);
  await db.query("delete from core.committee_members where committee_id = any($1::uuid[])", [[committeeId, emptyCommitteeId]]);
  await db.query("delete from core.committees where id = any($1::uuid[])", [[committeeId, emptyCommitteeId]]);
  await db.query("delete from core.bill_sponsors where person_id = $1", [p1]);
  await db.query("delete from core.vote_casts where person_id = any($1::uuid[])", [[p1, p2, p3]]);
  await db.query("delete from core.person_roles where person_id = any($1::uuid[])", [[p1, p2, p3, p4, p5]]);
  await db.query("delete from core.people where id = any($1::uuid[])", [[p1, p2, p3, p4, p5]]);
  await db.query("delete from core.districts where chamber_id = $1", [core.lower]);
  await db.query("delete from core.jurisdictions where abbr = $1", [EMPTY_ABBR]);
  await cleanup(t);
  await db.query("delete from ingest.runs where id = $1", [runId]);
  await db.end();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the facts registry", () => {
  it("has a builder for every public kind and for ws_insights (K-729)", () => {
    for (const kind of ["person", "committee", "vote", "dashboard", "trend", "district_map", "ws_insights"] as const) {
      expect(factsBuilder(kind)).not.toBeNull();
    }
  });
});

describe("the person builder", () => {
  it("writes the exact facts, links, as-of time, and statements", async () => {
    const { result, statements } = await build(personFacts, p1, subject("person", p1));
    expect(result).not.toBeNull();
    const built = result!;
    expect(built.label).toBe(`Rep. Ana Ruiz (D), Test ${t} House of Representatives, District 12`);
    expect(built.asOf).toBe(AS_OF);
    expect(built.text).toBe(
      [
        `Rep. Ana Ruiz (D), Test ${t} House of Representatives, District 12`,
        "- Party: Democratic",
        "- Seat: District 12; in office since Jan 10, 2023",
        "- Committee: House Housing Committee (Chair), House of Representatives",
        "- Voting record, 2027-28 session: voted on 11 roll calls, missed 1, broke with party on 1",
        "- 2027-28 session: 12 roll calls",
        "- Party unity, 2027-28 session, House of Representatives: 9 of 11 Aye and Nay votes with the party majority (82%)",
        "- Broke with party: Feb 20, 2027, Final passage (HB 1)",
        "- Bills sponsored: 2",
        "- Sponsored: HB 1, Concerning tenant protections (Passed origin chamber)",
        "- Sponsored: HB 2, Concerning water rights (Passed origin chamber)",
      ].join("\n"),
    );
    expect(built.facts).toEqual([
      { kind: "profile", text: "Party: Democratic", href: `/people/${p1}` },
      { kind: "profile", text: "Seat: District 12; in office since Jan 10, 2023", href: `/people/${p1}` },
      {
        kind: "committee",
        text: "Committee: House Housing Committee (Chair), House of Representatives",
        href: `/committees/${committeeId}`,
      },
      {
        kind: "votes",
        text: "Voting record, 2027-28 session: voted on 11 roll calls, missed 1, broke with party on 1",
        href: `/people/${p1}?vsession=${sessionId}#votes`,
      },
      {
        kind: "votes",
        text: "2027-28 session: 12 roll calls",
        href: `/people/${p1}?vsession=${sessionId}#votes`,
      },
      {
        kind: "unity",
        text: "Party unity, 2027-28 session, House of Representatives: 9 of 11 Aye and Nay votes with the party majority (82%)",
        href: `/people/${p1}?vsession=${sessionId}&vote=voted#votes`,
      },
      {
        kind: "break",
        text: "Broke with party: Feb 20, 2027, Final passage (HB 1)",
        href: `/votes/${core.voteId}`,
      },
      { kind: "sponsor", text: "Bills sponsored: 2", href: `/people/${p1}#bills` },
      {
        kind: "sponsor",
        text: "Sponsored: HB 1, Concerning tenant protections (Passed origin chamber)",
        href: `/bills/${ABBR}/2027-2028/hb-1`,
      },
      {
        kind: "sponsor",
        text: "Sponsored: HB 2, Concerning water rights (Passed origin chamber)",
        href: `/bills/${ABBR}/2027-2028/hb-2`,
      },
    ]);
    expect(built.text.length).toBeLessThanOrEqual(6_000);
    expect(built.facts.filter((f) => f.text.startsWith("Sponsored:")).length).toBe(2);
    // K-727 drops the latest-read statement: it is not a fact input and moved after every ingest run.
    expect(statements).toBe(9);
  });

  it("caps the sponsored bill list at 40", async () => {
    // More than the cap: the block names the newest 40 and stays compact.
    await db.query(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
         identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
       select $1, $2, $3, 'HB', n, 'HB ' || n, 'A sponsored bill ' || n, 'introduced',
              '2027-01-12', '2027-02-20', '\\x00', now()
         from generate_series(100, 144) n`,
      [core.jurisdictionId, sessionId, core.lower],
    );
    await db.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)
       select b.id, $2, 'Ana Ruiz', 'primary', 1, '2027-01-12'
         from core.bills b where b.jurisdiction_id = $1 and b.base_number between 100 and 144`,
      [core.jurisdictionId, p1],
    );
    const { result } = await build(personFacts, p1, subject("person", p1));
    expect(result).not.toBeNull();
    expect(result!.facts.filter((f) => f.text.startsWith("Sponsored:")).length).toBe(40);
    expect(result!.text.length).toBeLessThanOrEqual(6_000);
  });

  it("does not print another session's party unity under the newest session", async () => {
    const { result } = await build(personFacts, p3, subject("person", p3));
    expect(result!.text).toContain("- Party unity: not recorded");
    expect(result!.text).not.toContain("2 of 4");
  });

  it("prints one party unity line for each chamber in the newest session", async () => {
    const { result } = await build(personFacts, p5, subject("person", p5));
    expect(result!.facts.filter((f) => f.kind === "unity").map((f) => f.text)).toEqual([
      "Party unity, 2027-28 session, House of Representatives: 8 of 10 Aye and Nay votes with the party majority (80%)",
      "Party unity, 2027-28 session, Senate: 4 of 6 Aye and Nay votes with the party majority (67%)",
    ]);
  });

  it("writes the empty-source facts for a person with no votes", async () => {
    const { result } = await build(personFacts, p4, subject("person", p4));
    expect(result!.label).toBe(`Sen. Dana Ito (I), Test ${t} Senate`);
    expect(result!.asOf).toBe(AS_OF);
    expect(result!.text).toBe(
      [
        `Sen. Dana Ito (I), Test ${t} Senate`,
        "- Party: Independent",
        "- Seat: not recorded; in office since Jan 10, 2023",
        "- Committees: not recorded",
        "- Voting record: not recorded",
        "- Party unity: not recorded",
        "- Bills sponsored: 0",
      ].join("\n"),
    );
  });

  it("keeps the voting record and unity behind forty long bill titles", async () => {
    await db.query(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
         identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
       select $1, $2, $3, 'HB', n, 'HB ' || n, repeat('A very long federal bill title ', 12) || n, 'introduced',
              '2027-01-12', '2027-03-20', '\\x00', now()
         from generate_series(200, 239) n`,
      [core.jurisdictionId, sessionId, core.lower],
    );
    await db.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)
       select b.id, $2, 'Ana Ruiz', 'primary', 1, '2027-01-12'
         from core.bills b where b.jurisdiction_id = $1 and b.base_number between 200 and 239`,
      [core.jurisdictionId, p1],
    );
    const { result } = await build(personFacts, p1, subject("person", p1));
    expect(result!.text).toContain("- Voting record, 2027-28 session:");
    expect(result!.text).toContain("- Party unity, 2027-28 session, House of Representatives:");
    expect(result!.text.length).toBeLessThanOrEqual(6_000);
    const titles = result!.facts.filter((f) => f.text.startsWith("Sponsored:"));
    expect(titles.length).toBeGreaterThan(0);
    expect(titles.every((f) => f.text.length < 260)).toBe(true);
    expect(titles.some((f) => f.text.includes("…"))).toBe(true);
  });

  it("is null for a missing person", async () => {
    const { result } = await build(personFacts as never, randomUUID(), subject("person", randomUUID()));
    expect(result).toBeNull();
  });

  it("reads party unity on the primary key", async () => {
    const plan = await indexPlan(PERSON_UNITY_SQL, [p1]);
    expect(plan).toMatch(/Index (Only )?Scan using member_party_unity_pkey/);
    expect(plan).toMatch(/Index Cond: .*person_id = \$1/);
    expect(plan).toMatch(/Index (Only )?Scan using member_session_votes_pkey/);
  });
});

describe("the committee builder", () => {
  // The fixture hearings sit around 2026-12-14; freeze the clock so h1 is upcoming in every run.
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-09T12:00:00Z"));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("writes the exact facts, links, as-of time, and statements", async () => {
    const { result, statements } = await build(committeeFacts as never, committeeId, subject("committee", committeeId));
    expect(result).not.toBeNull();
    const built = result!;
    const committeeHref = `/committees/${committeeId}`;
    const allHearings = `/hearings?state=${ABBR}&committee=${committeeId}`;
    const pastHearingsHref = `/hearings?state=${ABBR}&view=past&committee=${committeeId}`;
    expect(built.label).toBe(`House Housing Committee, House of Representatives, Test ${t}`);
    expect(built.asOf).toBe(AS_OF);
    expect(built.text).toBe(
      [
        `House Housing Committee, House of Representatives, Test ${t}`,
        "- Chamber: House of Representatives",
        "- Session: 2027-28 session",
        "- Members by party: Democrats: 2, Republicans: 1",
        "- Member: Ana Ruiz (Democratic), District 12 - Chair",
        "- Member: Ben Lee (Democratic), District 3 - Vice chair",
        "- Member: Cara Diaz (Republican), District 9 - Member",
        "- Upcoming hearings: 2 in the next 14 days",
        "- Hearing: Monday, Dec 14, 2026, 10:00 AM PST, Olympia, Room A; HB 1, Concerning tenant protections; HB 2, Concerning water rights",
        "- Hearing: Wednesday, Dec 16, 2026, 10:00 AM PST, Olympia, Room A; HB 3, Concerning school levies",
        "- Past hearings: 1 recorded",
        "- Past hearing: Monday, Dec 7, 2026, 10:00 AM PST",
        "- Chamber seats today, House of Representatives: Democrats: 2, Republicans: 1",
      ].join("\n"),
    );
    expect(built.facts).toEqual([
      { kind: "profile", text: "Chamber: House of Representatives", href: committeeHref },
      { kind: "profile", text: "Session: 2027-28 session", href: committeeHref },
      { kind: "members", text: "Members by party: Democrats: 2, Republicans: 1", href: committeeHref },
      { kind: "members", text: "Member: Ana Ruiz (Democratic), District 12 - Chair", href: `/people/${p1}` },
      { kind: "members", text: "Member: Ben Lee (Democratic), District 3 - Vice chair", href: `/people/${p2}` },
      { kind: "members", text: "Member: Cara Diaz (Republican), District 9 - Member", href: `/people/${p3}` },
      { kind: "hearings", text: "Upcoming hearings: 2 in the next 14 days", href: allHearings },
      {
        kind: "hearings",
        text: "Hearing: Monday, Dec 14, 2026, 10:00 AM PST, Olympia, Room A; HB 1, Concerning tenant protections; HB 2, Concerning water rights",
        href: `/hearings?state=${ABBR}&committee=${committeeId}&from=2026-12-14&to=2026-12-14#hearing-${h1}`,
      },
      {
        kind: "hearings",
        text: "Hearing: Wednesday, Dec 16, 2026, 10:00 AM PST, Olympia, Room A; HB 3, Concerning school levies",
        href: `/hearings?state=${ABBR}&committee=${committeeId}&from=2026-12-16&to=2026-12-16#hearing-${h2}`,
      },
      { kind: "hearings", text: "Past hearings: 1 recorded", href: pastHearingsHref },
      {
        kind: "hearings",
        text: "Past hearing: Monday, Dec 7, 2026, 10:00 AM PST",
        href: `/hearings?state=${ABBR}&view=past&committee=${committeeId}&from=2026-12-07&to=2026-12-07#hearing-${h3}`,
      },
      {
        kind: "makeup",
        text: "Chamber seats today, House of Representatives: Democrats: 2, Republicans: 1",
        href: committeeHref,
      },
    ]);
    expect(built.facts.filter((f) => f.text.startsWith("Hearing:")).length).toBe(2);
    expect(statements).toBe(10);
  });

  it("caps members, agenda bills, and upcoming hearings", async () => {
    // A separate committee so the golden committee and its live chamber makeup stay untouched.
    const capCommittee = randomUUID();
    const capSession = sessionId;
    const capPeople = Array.from({ length: 45 }, () => randomUUID());
    try {
      await db.query(
        `insert into core.committees (id, jurisdiction_id, chamber_id, name, kind, classification, active, source_key, last_run_id)
         values ($1, $2, $3, 'Capped Committee', 'policy', 'committee', true, $4, $5)`,
        [capCommittee, core.jurisdictionId, core.lower, `k726-${t}-cap-committee`, runId],
      );
      await db.query(
        `insert into core.people (id, full_name, sort_name, last_run_id)
         select x, 'Member ' || row_number() over (), 'Member ' || row_number() over (), $2
           from unnest($1::uuid[]) x`,
        [capPeople, runId],
      );
      await db.query(
        `insert into core.committee_members (committee_id, person_id, session_id, role, start_date)
         select $1, x, $2, 'member', '2023-01-10' from unnest($3::uuid[]) x`,
        [capCommittee, capSession, capPeople],
      );
      const member = await build(committeeFacts as never, capCommittee, subject("committee", capCommittee));
      expect(member.result!.facts.filter((f) => f.text.startsWith("Member: ")).length).toBe(40);

      // One hearing with 30 agenda items: only 25 are written.
      const hearingId = (
        await db.query<{ id: string }>(
          `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, starts_at, location,
                                      status, source_key, content_hash, last_run_id)
           values ($1, $2, $3, $4, '2026-12-10T18:00:00.000Z', 'Olympia, Room A', 'scheduled', $5, '\\x00', $6)
           returning id`,
          [core.jurisdictionId, sessionId, core.lower, capCommittee, `k726-${t}-cap-hearing`, runId],
        )
      ).rows[0]!.id;
      await db.query(
        `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind)
         select $1, n, $2, 'public_hearing' from generate_series(1, 30) n`,
        [hearingId, core.bills[0]!.id],
      );
      const agenda = await build(committeeFacts as never, capCommittee, subject("committee", capCommittee));
      const hearingLine = agenda.result!.facts.find((f) => f.text.startsWith("Hearing: "))!;
      expect((hearingLine.text.match(/HB 1,/g) ?? []).length).toBe(25);

      // Twelve upcoming hearings: only ten are written.
      await db.query("delete from core.hearing_items where hearing_id = $1", [hearingId]);
      await db.query(
        `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, starts_at, location,
                                    status, source_key, content_hash, last_run_id)
         select $1, $2, $3, $4, '2026-12-11T18:00:00.000Z'::timestamptz + (n || ' hours')::interval,
                'Olympia, Room A', 'scheduled', 'k726-${t}-cap-' || n, '\\x00', $5
           from generate_series(1, 12) n`,
        [core.jurisdictionId, sessionId, core.lower, capCommittee, runId],
      );
      const hearings = await build(committeeFacts as never, capCommittee, subject("committee", capCommittee));
      expect(hearings.result!.text).toContain("- Upcoming hearings: 13 in the next 14 days");
      expect(hearings.result!.facts.filter((f) => f.text.startsWith("Hearing: ")).length).toBe(10);
    } finally {
      await db.query("delete from core.hearings where committee_id = $1", [capCommittee]);
      await db.query("delete from core.committee_members where committee_id = $1", [capCommittee]);
      await db.query("delete from core.committees where id = $1", [capCommittee]);
      await db.query("delete from core.people where id = any($1::uuid[])", [capPeople]);
    }
  });

  it("keeps past hearings and chamber makeup behind long agenda descriptions", async () => {
    const longCommittee = randomUUID();
    try {
      await db.query(
        `insert into core.committees (id, jurisdiction_id, chamber_id, name, kind, classification, active, source_key, last_run_id)
         values ($1, $2, $3, 'Long Agenda Committee', 'policy', 'committee', true, $4, $5)`,
        [longCommittee, core.jurisdictionId, core.lower, `k726-${t}-long-committee`, runId],
      );
      const hearing = async (key: string, startsAt: string) =>
        (
          await db.query<{ id: string }>(
            `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, starts_at, location,
                                        status, source_key, content_hash, last_run_id)
             values ($1, $2, $3, $4, $5, 'Olympia, Room A', 'scheduled', $6, '\\x00', $7) returning id`,
            [core.jurisdictionId, sessionId, core.lower, longCommittee, startsAt, key, runId],
          )
        ).rows[0]!.id;
      const upcoming = await hearing(`k726-${t}-long-upcoming`, "2026-12-10T18:00:00.000Z");
      await hearing(`k726-${t}-long-past`, "2026-12-01T18:00:00.000Z");
      await db.query(
        `insert into core.hearing_items (hearing_id, ordinal, item_kind, description)
         select $1, n, 'public_hearing', repeat('A long agenda description ', 20) || n
           from generate_series(1, 25) n`,
        [upcoming],
      );
      const { result } = await build(committeeFacts as never, longCommittee, subject("committee", longCommittee));
      expect(result!.text).toContain("- Past hearings: 1 recorded");
      expect(result!.text).toContain("- Chamber seats today, House of Representatives:");
      const agenda = result!.facts.find((f) => f.text.startsWith("Hearing: "))!;
      expect(agenda.text).toContain("…");
    } finally {
      await db.query("delete from core.hearings where committee_id = $1", [longCommittee]);
      await db.query("delete from core.committees where id = $1", [longCommittee]);
    }
  });

  it("writes the empty-source facts for a committee with no members", async () => {
    const { result, statements } = await build(
      committeeFacts as never,
      emptyCommitteeId,
      subject("committee", emptyCommitteeId),
    );
    expect(result!.label).toBe(`Joint Rules Committee, Joint committee, Test ${t}`);
    expect(result!.asOf).toBe(AS_OF);
    expect(result!.text).toBe(
      [
        `Joint Rules Committee, Joint committee, Test ${t}`,
        "- Chamber: Joint committee",
        "- Members by party: none recorded",
        "- Members: not recorded",
        "- Upcoming hearings: 0 in the next 14 days",
        "- Upcoming hearings: none recorded in the next 14 days",
        "- Past hearings: 0 recorded",
      ].join("\n"),
    );
    expect(statements).toBe(5);
  });

  it("is null for a missing committee", async () => {
    const { result } = await build(committeeFacts as never, randomUUID(), subject("committee", randomUUID()));
    expect(result).toBeNull();
  });
});

describe("the vote builder", () => {
  it("writes the exact facts, links, as-of time, and statements", async () => {
    const { result, statements } = await build(voteFactsBuilder as never, core.voteId, subject("vote", core.voteId));
    expect(result).not.toBeNull();
    const built = result!;
    const voteHref = `/votes/${core.voteId}`;
    expect(built.label).toBe("HB 1, Final passage, House of Representatives, Feb 20, 2027");
    expect(built.asOf).toBe(AS_OF);
    expect(built.text).toBe(
      [
        "HB 1, Final passage, House of Representatives, Feb 20, 2027",
        "- Roll call: Final passage, Feb 20, 2027, House of Representatives",
        "- Bill: HB 1, Concerning tenant protections",
        "- Result: passed; Aye 3, Nay 2, not voting 1",
        "- Democrats: Aye 2, Nay 0, majority Aye",
        "- Republicans: Aye 1, Nay 2, majority Nay",
        "- Members against their party majority: 1",
        "- Against party: Cara Diaz (Republican), District 9 voted Aye while the party majority voted Nay",
        "- Members who changed sides across the bill's roll calls: 1",
        "- Changed sides: Ana Ruiz (Democratic)",
        "- Split districts: 1",
        "- District 15: Aye 1, Nay 1",
      ].join("\n"),
    );
    expect(built.facts).toEqual([
      { kind: "vote", text: "Roll call: Final passage, Feb 20, 2027, House of Representatives", href: voteHref },
      { kind: "bill", text: "Bill: HB 1, Concerning tenant protections", href: `/bills/${ABBR}/2027-2028/hb-1` },
      { kind: "result", text: "Result: passed; Aye 3, Nay 2, not voting 1", href: voteHref },
      { kind: "party", text: "Democrats: Aye 2, Nay 0, majority Aye", href: voteHref },
      { kind: "party", text: "Republicans: Aye 1, Nay 2, majority Nay", href: voteHref },
      { kind: "party", text: "Members against their party majority: 1", href: voteHref },
      {
        kind: "party",
        text: "Against party: Cara Diaz (Republican), District 9 voted Aye while the party majority voted Nay",
        href: `/people/${p3}`,
      },
      {
        kind: "changed",
        text: "Members who changed sides across the bill's roll calls: 1",
        href: voteHref,
      },
      { kind: "changed", text: "Changed sides: Ana Ruiz (Democratic)", href: `/people/${p1}` },
      { kind: "split", text: "Split districts: 1", href: voteHref },
      { kind: "split", text: "District 15: Aye 1, Nay 1", href: voteHref },
    ]);
    expect(built.facts.filter((f) => f.text.startsWith("Against party:")).length).toBe(1);
    expect(built.facts.filter((f) => f.text.startsWith("Changed sides:")).length).toBe(1);
    expect(built.facts.filter((f) => f.text.startsWith("District ")).length).toBe(1);
    expect(statements).toBe(11);
  });

  it("never counts a committee report's signatures as Aye or Nay", async () => {
    const reportId = (
      await db.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold, record_kind, result,
                                  reported_counts, counts_match, source_key, last_run_id)
         values ($1, $2, '2027-02-20', 'Committee report', 'committee', 'majority_committee', 'committee_report', null,
                 '{}', null, $3, $4) returning id`,
        [sessionId, core.lower, `k726-${t}-report`, runId],
      )
    ).rows[0]!.id;
    try {
      await db.query(
        `insert into core.vote_casts (vote_id, name_raw, position, party_at_vote, district_at_vote) values
         ($1, 'Moreno', 'aye', 'Democratic', '15'), ($1, 'Park', 'nay', 'Republican', '9')`,
        [reportId],
      );
      const { result } = await build(voteFactsBuilder as never, reportId, subject("vote", reportId));
      expect(result!.text).toBe(
        [
          "Committee report, House of Representatives, Feb 20, 2027",
          "- Roll call: Committee report, Feb 20, 2027, House of Representatives",
          "- Record kind: committee report, not a roll call; no Aye or Nay counts",
        ].join("\n"),
      );
      expect(result!.text).not.toMatch(/^- (Democrats|Republicans): Aye/m);
      expect(result!.facts.some((f) => f.kind === "party" || f.kind === "split")).toBe(false);
    } finally {
      await db.query("delete from core.votes where id = $1", [reportId]);
    }
  });

  it("caps the broke, changed-side, and split lists at ten", async () => {
    const people = Array.from({ length: 25 }, () => randomUUID());
    const votes: string[] = [];
    try {
      await db.query(
        `insert into core.people (id, full_name, sort_name, last_run_id)
         select x, 'Cap Member ' || row_number() over (), 'Cap Member ' || row_number() over (), $2
           from unnest($1::uuid[]) x`,
        [people, runId],
      );
      await db.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date, voting)
         select x, $2, 'Democratic', '2023-01-10', true from unnest($1::uuid[]) x`,
        [people, core.upper],
      );
      const makeVote = async (key: string, billId: string | null) =>
        (
          await db.query<{ id: string }>(
            `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                      direction, record_kind, result, reported_counts, counts_match, source_key, last_run_id)
             values ($1, $2, $3, '2027-02-20', 'Cap vote', 'passage', 'majority_elected', 1, 'roll_call',
                     'pass', '{}', null, $4, $5) returning id`,
            [sessionId, core.upper, billId, key, runId],
          )
        ).rows[0]!.id;
      const first = await makeVote(`k726-${t}-cap-a`, core.bills[0]!.id);
      const second = await makeVote(`k726-${t}-cap-b`, core.bills[0]!.id);
      const third = await makeVote(`k726-${t}-cap-c`, core.bills[0]!.id);
      votes.push(first, second, third);
      await db.query(
        `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
         select $1, x, 'Cap Member', 'aye', 'Democratic', (row_number() over ())::text from unnest($2::uuid[]) x`,
        [first, people],
      );
      await db.query(
        `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
         select $1, x, 'Cap Member', 'nay', 'Democratic', (row_number() over ())::text from unnest($2::uuid[]) x`,
        [second, people],
      );
      // Thirteen aye and twelve nay: the majority is aye, so twelve are against their party. Two
      // casts share district 13, an aye and a nay, for one split district.
      await db.query(
        `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
         select $1, x, 'Cap Member',
                case when row_number() over () <= 13 then 'aye' else 'nay' end,
                'Democratic',
                case when row_number() over () = 14 then '13' else (row_number() over ())::text end
           from unnest($2::uuid[]) x`,
        [third, people],
      );

      const broke = await build(voteFactsBuilder as never, third, subject("vote", third));
      expect(broke.result!.text).toContain("- Members against their party majority: 12");
      expect(broke.result!.facts.filter((f) => f.text.startsWith("Against party:")).length).toBe(10);
      expect(broke.result!.facts.filter((f) => f.text.startsWith("Changed sides:")).length).toBe(10);
      expect(broke.result!.facts.filter((f) => f.text.startsWith("District ")).length).toBe(1);

      // Twelve split districts: twenty-four unnamed casts, aye and nay in each district.
      const splitVote = (
        await db.query<{ id: string }>(
          `insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold,
                                    direction, record_kind, result, reported_counts, counts_match, source_key, last_run_id)
           values ($1, $2, '2027-02-20', 'Split vote', 'passage', 'majority_elected', 1, 'roll_call',
                   'pass', '{}', null, $3, $4) returning id`,
          [sessionId, core.upper, `k726-${t}-cap-split`, runId],
        )
      ).rows[0]!.id;
      votes.push(splitVote);
      await db.query(
        `insert into core.vote_casts (vote_id, name_raw, position, district_at_vote)
         select $1, 'Split ' || n || case when side = 1 then ' A' else ' B' end,
                case when side = 1 then 'aye' else 'nay' end, n::text
           from generate_series(1, 12) n cross join generate_series(1, 2) side`,
        [splitVote],
      );
      const split = await build(voteFactsBuilder as never, splitVote, subject("vote", splitVote));
      expect(split.result!.text).toContain("- Split districts: 12");
      expect(split.result!.facts.filter((f) => f.text.startsWith("District ")).length).toBe(10);
    } finally {
      await db.query("delete from core.votes where id = any($1::uuid[])", [votes]);
      await db.query("delete from core.person_roles where person_id = any($1::uuid[])", [people]);
      await db.query("delete from core.people where id = any($1::uuid[])", [people]);
    }
  });

  it("is null for a missing vote", async () => {
    const { result } = await build(voteFactsBuilder as never, randomUUID(), subject("vote", randomUUID()));
    expect(result).toBeNull();
  });
});

describe("the dashboard builder", () => {
  it("writes the exact facts, links, as-of time, and statements", async () => {
    const { result, statements } = await build(dashboardFacts as never, ABBR, subject("dashboard", ABBR));
    expect(result).not.toBeNull();
    const built = result!;
    expect(built.label).toBe(`Test ${t} Legislature dashboard`);
    expect(built.asOf).toBe(PANEL_AT);
    expect(built.text).toBe(
      [
        `Test ${t} Legislature dashboard`,
        "- This session - Bills introduced: 3",
        "- Control of House of Representatives: Democratic",
        "- Chamber makeup, House of Representatives - All members: 3",
        "- Chamber makeup, House of Representatives - Democrats: 2",
        "- Chamber makeup, House of Representatives - Republicans: 1",
        "- Chamber makeup, Senate - All members: 1",
        "- Chamber makeup, Senate - Democrats: 1",
        "- Chamber makeup, Senate - Republicans: 0",
      ].join("\n"),
    );
    expect(built.facts).toEqual([
      {
        kind: "figure",
        text: "This session - Bills introduced: 3",
        href: `/dashboards/figures/${figureIds.summary}`,
      },
      {
        kind: "control",
        text: "Control of House of Representatives: Democratic",
        href: `/dashboards/${ABBR}#panel-makeup`,
      },
      {
        kind: "figure",
        text: "Chamber makeup, House of Representatives - All members: 3",
        href: `/dashboards/figures/${figureIds.seatsAll}`,
      },
      {
        kind: "figure",
        text: "Chamber makeup, House of Representatives - Democrats: 2",
        href: `/dashboards/figures/${figureIds.seatsDem}`,
      },
      {
        kind: "figure",
        text: "Chamber makeup, House of Representatives - Republicans: 1",
        href: `/dashboards/figures/${figureIds.seatsRep}`,
      },
      {
        kind: "figure",
        text: "Chamber makeup, Senate - All members: 1",
        href: `/dashboards/figures/${figureIds.seatsUpperAll}`,
      },
      {
        kind: "figure",
        text: "Chamber makeup, Senate - Democrats: 1",
        href: `/dashboards/figures/${figureIds.seatsUpperDem}`,
      },
      {
        kind: "figure",
        text: "Chamber makeup, Senate - Republicans: 0",
        href: `/dashboards/figures/${figureIds.seatsUpperRep}`,
      },
    ]);
    expect(built.facts.filter((f) => f.kind === "figure").length).toBe(7);
    expect(statements).toBe(5);
  });

  it("keeps a panel to eight figures", async () => {
    await db.query(
      `insert into ml.dashboard_figures (id, scope, panel, chamber_id, grp, label, measure, value, person_ids, ord)
       select gen_random_uuid(), $1, 'makeup', null, 'Extra ' || n, 'Extra ' || n, 'seats', 1, array[$2]::uuid[], n
         from generate_series(10, 19) n`,
      [ABBR, p1],
    );
    const { result } = await build(dashboardFacts as never, ABBR, subject("dashboard", ABBR));
    expect(result!.facts.filter((f) => f.text.startsWith("Chamber makeup")).length).toBe(8);
  });

  it("narrows to one panel and refuses a panel the dashboard has not written", async () => {
    const one = await build(dashboardFacts as never, `${ABBR}/summary`, {
      ...subject("dashboard", `${ABBR}/summary`),
      base: ABBR,
      part: "summary",
    });
    expect(one.result!.text).toBe(
      [`Test ${t} Legislature dashboard, This session`, "- This session - Bills introduced: 3"].join("\n"),
    );
    expect(one.result!.text).not.toContain("Chamber makeup");
    const missing = await build(dashboardFacts as never, `${ABBR}/unity`, {
      ...subject("dashboard", `${ABBR}/unity`),
      base: ABBR,
      part: "unity",
    });
    expect(missing.result).toBeNull();
  });

  it("writes the empty-source facts for a legislature with no panels", async () => {
    const { result } = await build(dashboardFacts as never, EMPTY_ABBR, subject("dashboard", EMPTY_ABBR));
    expect(result!.label).toBe(`Empty ${t} Legislature dashboard`);
    expect(result!.asOf).toBeNull();
    expect(result!.text).toBe(
      [`Empty ${t} Legislature dashboard`, "- No dashboard panels are recorded for this legislature yet."].join("\n"),
    );
  });

  it("writes national facts from the one stored row", async () => {
    const payload: National = {
      rows: [
        {
          abbr: ABBR,
          name: `Test ${t}`,
          title: `Test ${t} Legislature`,
          kind: "state",
          sessionName: "2027-28 session",
          computedAt: PANEL_AT,
          sources: [{ adapter: "k726-test", asOf: RUN_AT }],
          timeZone: "America/Los_Angeles",
          facts: { billCounts: { "|introduced": 3 } },
        },
      ],
      figures: [
        {
          scope: ABBR,
          id: figureIds.summary,
          chamberId: null,
          grp: "*",
          label: "Bills introduced",
          measure: "introduced",
          value: 3,
          kind: "bills",
          ord: 1,
        },
      ],
      chambers: [{ abbr: ABBR, id: core.lower, name: "House of Representatives" }],
      makeup: [
        {
          scope: ABBR,
          control: { [core.lower]: { name: "House of Representatives", majority: "Democratic" } },
          computedAt: PANEL_AT,
          sources: [{ adapter: "k726-test", asOf: RUN_AT }],
        },
      ],
      seats: [],
      senators: [],
    };
    await db.query("begin");
    try {
      await db.query(
        `insert into ml.dashboard_national (payload, computed_at) values ($1::jsonb, $2)
         on conflict (id) do update set payload = excluded.payload, computed_at = excluded.computed_at`,
        [JSON.stringify(payload), PANEL_AT],
      );
      const c = counted(db);
      const result = await dashboardFacts(c.client, "national", {
        ref: subject("dashboard", "national"),
        workspace: null,
      });
      expect(result!.label).toBe("National dashboard");
      expect(result!.asOf).toBe(PANEL_AT);
      expect(result!.text).toBe(
        ["National dashboard", "- Legislatures: 1", `- Test ${t} - Bills introduced: 3`].join("\n"),
      );
      expect(result!.facts).toEqual([
        { kind: "legislatures", text: "Legislatures: 1", href: "/dashboards" },
        {
          kind: "figure",
          text: `Test ${t} - Bills introduced: 3`,
          href: `/dashboards/figures/${figureIds.summary}`,
        },
      ]);
      expect(c.count()).toBe(1);
    } finally {
      await db.query("rollback");
    }
  });

  it("writes the empty national facts when no legislature is listed", async () => {
    const payload: National = {
      rows: [],
      figures: [],
      chambers: [],
      makeup: [],
      seats: [],
      senators: [],
    };
    await db.query("begin");
    try {
      await db.query(
        `insert into ml.dashboard_national (payload, computed_at) values ($1::jsonb, $2)
         on conflict (id) do update set payload = excluded.payload, computed_at = excluded.computed_at`,
        [JSON.stringify(payload), PANEL_AT],
      );
      const c = counted(db);
      const result = await dashboardFacts(c.client, "national", {
        ref: subject("dashboard", "national"),
        workspace: null,
      });
      expect(result!.text).toBe(
        ["National dashboard", "- Legislatures: 0", "- No legislatures are recorded yet."].join("\n"),
      );
      expect(c.count()).toBe(1);
    } finally {
      await db.query("rollback");
    }
  });

  it("is null for a missing legislature", async () => {
    const { result } = await build(dashboardFacts as never, "zz", subject("dashboard", "zz"));
    expect(result).toBeNull();
  });
});

describe("the trend builder", () => {
  it("writes the exact facts, links, as-of time, and statements", async () => {
    const id = `${ABBR}@2026-11-02..2026-11-16`;
    const { result, statements } = await build(trendFacts as never, id, subject("trend", id));
    expect(result).not.toBeNull();
    const built = result!;
    const range = (measure: string, from: string, to: string) =>
      `/dashboards/range/${ABBR}?measure=${measure}&from=${from}&to=${to}`;
    expect(built.label).toBe(`Test ${t}, all bills, Nov 2, 2026 to Nov 16, 2026`);
    expect(built.asOf).toBe(WEEK_AT);
    expect(built.text).toBe(
      [
        `Test ${t}, all bills, Nov 2, 2026 to Nov 16, 2026`,
        "- Weeks: Nov 2, 2026 to Nov 16, 2026, 3 recorded",
        "- Bills introduced: 7",
        "- Bills enacted: 3",
        "- Bills introduced that were enacted by the count: 3",
        "- Most bills acted on in one week: 3",
        "- Actions recorded: 10",
        "- Week of Nov 9, 2026: bills introduced +3 from 1 to 4",
        "- Week of Nov 9, 2026: actions +3 from 2 to 5",
        "- Week of Nov 9, 2026: bills acted on +2 from 1 to 3",
        "- Week of Nov 16, 2026: bills introduced -2 from 4 to 2",
        "- Week of Nov 16, 2026: actions -2 from 5 to 3",
      ].join("\n"),
    );
    expect(built.facts).toEqual([
      {
        kind: "weeks",
        text: "Weeks: Nov 2, 2026 to Nov 16, 2026, 3 recorded",
        href: range("introduced", "2026-11-02", "2026-11-16"),
      },
      { kind: "totals", text: "Bills introduced: 7", href: range("introduced", "2026-11-02", "2026-11-16") },
      { kind: "totals", text: "Bills enacted: 3", href: range("enacted", "2026-11-02", "2026-11-16") },
      {
        kind: "totals",
        text: "Bills introduced that were enacted by the count: 3",
        href: range("introduced", "2026-11-02", "2026-11-16"),
      },
      {
        kind: "totals",
        text: "Most bills acted on in one week: 3",
        href: range("acted", "2026-11-09", "2026-11-09"),
      },
      { kind: "totals", text: "Actions recorded: 10", href: `/dashboards/${ABBR}` },
      {
        kind: "move",
        text: "Week of Nov 9, 2026: bills introduced +3 from 1 to 4",
        href: range("introduced", "2026-11-09", "2026-11-09"),
      },
      { kind: "move", text: "Week of Nov 9, 2026: actions +3 from 2 to 5", href: `/dashboards/${ABBR}` },
      {
        kind: "move",
        text: "Week of Nov 9, 2026: bills acted on +2 from 1 to 3",
        href: range("acted", "2026-11-09", "2026-11-09"),
      },
      {
        kind: "move",
        text: "Week of Nov 16, 2026: bills introduced -2 from 4 to 2",
        href: range("introduced", "2026-11-16", "2026-11-16"),
      },
      { kind: "move", text: "Week of Nov 16, 2026: actions -2 from 5 to 3", href: `/dashboards/${ABBR}` },
    ]);
    expect(built.facts.filter((f) => f.kind === "move").length).toBeLessThanOrEqual(5);
    expect(statements).toBe(2);
  });

  it("writes the empty-source facts for a range with no recorded week", async () => {
    const empty = `${ABBR}@2025-01-06..2025-01-20`;
    const { result } = await build(trendFacts as never, empty, subject("trend", empty));
    expect(result!.text).toBe(
      [`Test ${t}, all bills, Jan 6, 2025 to Jan 20, 2025`, "- No weeks are recorded for this legislature in this range."].join(
        "\n",
      ),
    );
    expect(result!.asOf).toBeNull();
  });

  it("is null for an unknown legislature or a range that does not start and end on a Monday", async () => {
    const unknown = `zz@2026-11-02..2026-11-16`;
    expect((await build(trendFacts as never, unknown, subject("trend", unknown))).result).toBeNull();
    const tuesday = `${ABBR}@2026-11-03..2026-11-16`;
    expect((await build(trendFacts as never, tuesday, subject("trend", tuesday))).result).toBeNull();
    const tooLong = `${ABBR}@2024-01-01..2026-01-05`;
    expect((await build(trendFacts as never, tooLong, subject("trend", tooLong))).result).toBeNull();
  });

  it("reads the scope and the weeks on an index", async () => {
    const scope = await indexPlan(SCOPE_SQL, [ABBR]);
    expect(scope).toMatch(/Index (Only )?Scan using jurisdictions_abbr/);
    expect(scope).toMatch(/Index Cond: .*abbr = \$1/);
    const weeks = await indexPlan(WEEKS_SQL, [ABBR, "all", "2026-11-02", "2026-11-16"]);
    expect(weeks).toMatch(/Index (Only )?Scan using dashboard_weeks_pkey/);
    expect(weeks).toMatch(/Index Cond: .*scope = \$1/);
  });
});

describe("the district map builder", () => {
  it("writes a whole map as one list up to twice the top size, then the two ends", async () => {
    const { result, statements } = await build(districtMapFacts as never, mapKey, subject("district_map", mapKey));
    expect(result).not.toBeNull();
    const built = result!;
    const mapHref = `/dashboards/districts/${mapKey}`;
    // Twelve districts is within twice the top ten, so every district is named once, not twice.
    const all =
      "District 12 12; District 11 11; District 10 10; District 9 9; District 8 8; District 7 7; District 6 6; District 5 5; District 4 4; District 3 3; District 2 2; District 1 1";
    expect(built.label).toBe(`Test ${t} House districts district map`);
    expect(built.asOf).toBe(MAP_AT);
    expect(built.text).toBe(
      [
        `Test ${t} House districts district map`,
        `- Map: Test ${t} House districts`,
        `- Bills sponsored, highest first: ${all}`,
        "- Bills enacted, highest first: District 6 3",
        "- Party unity, highest first: District 6 88%",
      ].join("\n"),
    );
    expect(built.facts).toEqual([
      { kind: "map", text: `Map: Test ${t} House districts`, href: mapHref },
      { kind: "figure", text: `Bills sponsored, highest first: ${all}`, href: mapHref },
      { kind: "figure", text: "Bills enacted, highest first: District 6 3", href: mapHref },
      { kind: "figure", text: "Party unity, highest first: District 6 88%", href: mapHref },
    ]);
    expect(all.split("; ")).toHaveLength(12);
    expect(statements).toBe(2);
  });

  it("writes one district with its members and figures", async () => {
    const id = `${mapKey}/${districtIds[5]!}`;
    const { result, statements } = await build(districtMapFacts as never, id, {
      ...subject("district_map", id),
      base: mapKey,
      part: districtIds[5]!,
    });
    expect(result).not.toBeNull();
    const built = result!;
    expect(built.label).toBe(`Test ${t} House districts, District 6`);
    expect(built.asOf).toBe(MAP_AT);
    expect(built.text).toBe(
      [
        `Test ${t} House districts, District 6`,
        "- District: District 6",
        "- Member: Ana Ruiz (Democratic), Position 1",
        "- Bills sponsored: 6; 6 bills behind",
        "- Bills enacted: 3; 6 bills behind",
        "- Party unity: 88%",
      ].join("\n"),
    );
    expect(built.facts).toEqual([
      { kind: "district", text: "District: District 6", href: `/dashboards/districts/${mapKey}` },
      { kind: "members", text: "Member: Ana Ruiz (Democratic), Position 1", href: `/people/${p1}` },
      {
        kind: "figure",
        text: "Bills sponsored: 6; 6 bills behind",
        href: `/dashboards/figures/${figureIds.sponsored0}`,
      },
      {
        kind: "figure",
        text: "Bills enacted: 3; 6 bills behind",
        href: `/dashboards/figures/${figureIds.enacted0}`,
      },
      { kind: "figure", text: "Party unity: 88%", href: `/dashboards/figures/${figureIds.unity0}` },
    ]);
    expect(statements).toBe(2);
  });

  it("writes the empty-source facts for a map with no districts", async () => {
    const { result } = await build(
      districtMapFacts as never,
      EMPTY_MAP_KEY,
      subject("district_map", EMPTY_MAP_KEY),
    );
    expect(result!.text).toBe(
      [`Empty ${t} Senate districts district map`, `- Map: Empty ${t} Senate districts`, "- No districts are recorded for this map."].join(
        "\n",
      ),
    );
    expect(result!.asOf).toBe(MAP_AT);
  });

  it("is null for a missing map or district", async () => {
    expect((await build(districtMapFacts as never, "zz-lower", subject("district_map", "zz-lower"))).result).toBeNull();
    const id = `${mapKey}/${randomUUID()}`;
    expect(
      (await build(districtMapFacts as never, id, { ...subject("district_map", id), base: mapKey, part: randomUUID() }))
        .result,
    ).toBeNull();
  });

  it("dates the facts by the map panel's count, not the outline rebuild", async () => {
    // The page shows the district_map panel's time; the map row's own time is only when its
    // outlines were last rebuilt. A fresh answer must not look stale against its own page.
    await db.query(
      `insert into ml.dashboard_panels (scope, panel, jurisdiction_id, session_id, computed_at, sources, facts)
       values ($1, 'district_map', $2, $3, $4, '[]', '{}')`,
      [mapKey, core.jurisdictionId, sessionId, PANEL_AT],
    );
    try {
      const { result } = await build(districtMapFacts as never, mapKey, subject("district_map", mapKey));
      expect(result!.asOf).toBe(PANEL_AT);
    } finally {
      await db.query("delete from ml.dashboard_panels where scope = $1 and panel = 'district_map'", [mapKey]);
    }
  });

  it("reads each map statement on an index", async () => {
    const map = await indexPlan(MAP_SQL, [mapKey]);
    expect(map).toMatch(/Index (Only )?Scan using district_maps_pkey/);
    expect(map).toMatch(/Index Cond: .*map_key = \$1/);
    // The join to the map's panel reads on the panel's primary key too (decision 0687).
    expect(map).toMatch(/dashboard_panels_pkey/);
    const shapes = await indexPlan(SHAPES_SQL, [mapKey]);
    expect(shapes).toMatch(/Index (Only )?Scan using district_shapes_pkey/);
    expect(shapes).toMatch(/Index Cond: .*map_key = \$1/);
    const district = await indexPlan(DISTRICT_SQL, [mapKey, districtIds[5]!]);
    expect(district).toMatch(/Index (Only )?Scan using district_shapes_pkey/);
    expect(district).toMatch(/Index Cond: .*map_key = \$1/);
  });
});

describe("the K-725 routes with the real builders", () => {
  const preset = (task: string) => ({
    task,
    audience: "public",
    length: "one_sentence",
    format: "paragraph",
    language: "en",
  });

  async function generate(subjectId: string, task: string): Promise<{ status: number; done?: Record<string, unknown>; raw: string }> {
    const res = await generatePost(
      new Request("http://localhost/api/ai/generate", {
        method: "POST",
        headers: { "content-type": "application/json", "x-ai-key": "sk-test-k726" },
        body: JSON.stringify({ subject: subjectId, ...preset(task), provider: "anthropic", model: "claude-haiku-5-5" }),
      }),
    );
    const raw = await res.text();
    const done = raw.includes("event: done")
      ? (JSON.parse(/event: done\ndata: (.*)/.exec(raw)?.[1] ?? "{}") as Record<string, unknown>)
      : undefined;
    return { status: res.status, done, raw };
  }

  it("answers for every public kind with the stubbed provider", async () => {
    vi.stubGlobal("fetch", fakeFetch({ file: "anthropic-stream.sse" }));
    session.userId = userId;
    const cases = [
      [`person:${p1}`, "person_profile"],
      [`committee:${committeeId}`, "committee_profile"],
      [`vote:${core.voteId}`, "vote_explain"],
      [`dashboard:${ABBR}`, "dashboard_overview"],
      [`trend:${ABBR}@2026-11-02..2026-11-16`, "trend_moved"],
      [`district_map:${mapKey}`, "map_read"],
    ] as const;
    for (const [id, task] of cases) {
      const r = await generate(id, task);
      expect(r.status, `${id}: ${r.raw.slice(0, 300)}`).toBe(200);
      const done = r.done!.output as Record<string, unknown>;
      expect(done, id).toMatchObject({ subjectId: id.slice(id.indexOf(":") + 1), task, visibility: "public" });
      expect(done.factsAsOf).toBeTruthy();
    }
  });
});
