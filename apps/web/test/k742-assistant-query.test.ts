// K-742 Done when: the assistant's structured `query` tool. The tests cover every view; every filter
// operation; allowed and refused joins; grouping; every aggregate; order and limit; exact results;
// unknown keys, views, and fields refused; values stay parameters; the cost ceiling refuses before
// the statement runs; SQLSTATE 57014 becomes a narrow-the-filters error; the daily budget for a free
// and a paid user, with a cost-refused query counting and a validation failure not counting; the
// committee-chairs fixture with its definition; and no `app` table is reachable.
import { randomBytes, randomUUID } from "node:crypto";
import type { Client, ClientBase } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  blockedInCommittee,
  compileQuery,
  queryKey,
  QUERY_COST_CEILING,
  QUERY_DAILY_CAP,
  QUERY_DEFINITIONS,
  runQuery,
  validateQuery,
  VIEW_NAMES,
  VIEWS,
  type QueryContext,
} from "@/lib/assistant/query";
import { memoryKV, type KV } from "@/lib/mcp/kv";
import type { SharedRead } from "@/lib/mcp/tools";
import type { Tier } from "@/lib/mcp/tiers";
import { admin, cleanup, makeCore, makeUser, tag, webClient, type Core } from "./fixtures";

const t = tag();
const ORIGIN = "https://kestrel.test";
const NOW = Date.parse("2027-03-02T12:00:00Z");
const DAY = "2027-03-02";
const NO_SHARED = undefined as unknown as SharedRead;
let core: Core;
let client: Client;
let abbr: string;
let sessionId: string;
let priorSessionId: string;
let futureSessionId: string;
let futureBillId: string;
let removedBillId: string;
let appointmentBillId: string;
let otherJurisdictionId: string;
let otherAbbr: string;
let housingId: string;
let environmentId: string;
let personIds: string[] = [];
let orgId: string;
let registrantId: bigint;
let clientId: bigint;
let free: { id: string; email: string };
let paid: { id: string; email: string };

function context(over: Partial<QueryContext> = {}): QueryContext {
  return {
    userId: paid.id,
    tier: "advocate",
    origin: ORIGIN,
    shared: NO_SHARED,
    kv: memoryKV(() => NOW),
    tx: { client },
    cached: null,
    ...over,
  } as QueryContext;
}

const run = (input: unknown, over: Partial<QueryContext> = {}, definition?: string) =>
  runQuery(context(over), input, definition ? { definition, now: () => NOW } : { now: () => NOW });

const isExplain = (text: string) => /^explain\b/i.test(text);

type QueryConfig = { text: string; values?: unknown[]; name?: string };

/** A client wrapper for the tests that must see the statements without changing them. */
function spyClient(options: { explainCost?: number; throwOnExecute?: boolean } = {}) {
  const calls: { text: string; params?: unknown[]; name?: string }[] = [];
  const wrapper = {
    query: async (query: string | QueryConfig, params?: unknown[]) => {
      const text = typeof query === "string" ? query : query.text;
      const values = typeof query === "string" ? params : query.values;
      const name = typeof query === "string" ? undefined : query.name;
      calls.push({ text, params: values, name });
      const trimmed = text.trim();
      if (isExplain(trimmed) && options.explainCost !== undefined) {
        return {
          rows: [{ "QUERY PLAN": [{ Plan: { "Total Cost": options.explainCost } }] }],
          fields: [],
        };
      }
      const isRun = trimmed.startsWith("select") && (values?.length ?? 0) > 0;
      if (isRun && options.throwOnExecute) {
        throw Object.assign(new Error("canceling statement due to statement timeout"), { code: "57014" });
      }
      return (client.query as (q: string | QueryConfig, v?: unknown[]) => Promise<unknown>)(query, params);
    },
  } as unknown as ClientBase;
  return { client: wrapper, calls };
}

function statementKinds(calls: { text: string }[]): string[] {
  return calls.map((call) => call.text.trim().split(/\s+/, 1)[0]!.toLowerCase());
}

async function createPeople(c: Client): Promise<string[]> {
  const ids: string[] = [];
  for (const [full, sort] of [
    ["Ada Chair", "Chair, Ada"],
    ["Eve Chair", "Chair, Eve"],
    ["Mia Member", "Member, Mia"],
    ["Sam Sponsor", "Sponsor, Sam"],
  ] as const) {
    const r = await c.query<{ id: string }>(
      "insert into core.people (full_name, sort_name) values ($1, $2) returning id",
      [full, sort],
    );
    ids.push(r.rows[0]!.id);
  }
  return ids;
}

beforeAll(async () => {
  core = await makeCore(t);
  abbr = core.abbr;
  client = await webClient();
  free = await makeUser(t, "Fran");
  paid = await makeUser(t, "Pat");
  const c = await admin();
  try {
    // A two-letter legislature code for the tool's state filter; makeCore's tag is longer.
    // Two lower-case letters for the tool's state filter and the cutoffs helper. The tests also
    // scope by session id, so an abbr shared with a crashed run's leftover cannot mix rows in.
    // The second legislature below takes the same letter after q. Both codes must be free, and
    // neither one that another file inserts as it stands (K-986).
    const fixed = ["zq", "zx", "zy", "zz", "qh", "qj", "qk", "qm", "qu", "qv", "qw", "qy"];
    abbr = "";
    const offset = Number.parseInt(t.slice(0, 2), 16) % 26;
    for (let i = 0; i < 26 && !abbr; i++) {
      const letter = String.fromCharCode(97 + ((offset + i) % 26));
      const pair = [`z${letter}`, `q${letter}`];
      if (pair.some((code) => fixed.includes(code))) continue;
      if ((await c.query("select 1 from core.jurisdictions where abbr = any($1::text[])", [pair])).rowCount) continue;
      abbr = pair[0]!;
    }
    if (!abbr) throw new Error("No free two-letter test legislature code.");
    await c.query("update core.jurisdictions set abbr = $2 where id = $1", [core.jurisdictionId, abbr]);
    const session = await c.query<{ id: string }>(
      "select id from core.sessions where jurisdiction_id = $1 order by start_date desc limit 1",
      [core.jurisdictionId],
    );
    sessionId = session.rows[0]!.id;
    personIds = await createPeople(c);

    const housing = await c.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name, short_name, kind, classification)
       values ($1, $2, 'Housing', 'Housing', 'policy', 'committee') returning id`,
      [core.jurisdictionId, core.lower],
    );
    housingId = housing.rows[0]!.id;
    const environment = await c.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name, short_name, kind, classification)
       values ($1, $2, 'Environment', 'Environment', 'policy', 'committee') returning id`,
      [core.jurisdictionId, core.lower],
    );
    environmentId = environment.rows[0]!.id;

    await c.query(
      `insert into core.committee_members (committee_id, person_id, session_id, role) values
       ($1, $2, $4, 'chair'), ($3, $5, $4, 'chair'), ($1, $6, $4, 'member')`,
      [housingId, personIds[0], environmentId, sessionId, personIds[1], personIds[2]],
    );

    await c.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on) values
       ($1, $2, 'Sam Sponsor', 'primary', 1, '2027-01-12'),
       ($3, $4, 'Mia Member', 'cosponsor', 1, '2027-01-12')`,
      [core.bills[0]!.id, personIds[3], core.bills[1]!.id, personIds[2]],
    );

    const referral = async (billId: string, committeeId: string, ordinal: number, on: string, words: string) => {
      await c.query(
        `insert into core.bill_actions
           (bill_id, ordinal, acted_on, chamber_id, actor, committee_id, description, classification, action_hash)
         values ($1, $2, $3, $4, 'chamber', $5, $6, array['referral-committee'], $7)`,
        [billId, ordinal, on, core.lower, committeeId, words, randomBytes(32)],
      );
    };
    await referral(core.bills[0]!.id, housingId, 5, "2026-06-01", "Referred to Housing.");
    await referral(core.bills[0]!.id, environmentId, 6, "2026-06-02", "Referred to Environment.");
    await referral(core.bills[1]!.id, housingId, 1, "2026-06-01", "Referred to Housing.");
    await referral(core.bills[2]!.id, housingId, 1, "2026-06-01", "Referred to Housing.");

    const hearing = await c.query<{ id: string }>(
      `insert into core.hearings
         (jurisdiction_id, session_id, chamber_id, committee_id, kind, starts_at, location, status, agenda_url,
          source_key, content_hash)
       values ($1, $2, $3, $4, 'committee', '2026-06-10T10:00:00-08:00', 'Room 1', 'held',
               'https://example.test/agenda', $5, $6) returning id`,
      [core.jurisdictionId, sessionId, core.lower, housingId, `k742-hearing-${t}`, randomBytes(32)],
    );
    await c.query(
      `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind, description)
       values ($1, 1, $2, 'public_hearing', 'HB 1')`,
      [hearing.rows[0]!.id, core.bills[0]!.id],
    );

    await c.query(
      `insert into core.session_cutoffs (session_id, kind, chamber_id, cutoff_on, label, source_url)
       values ($1, 'policy_committee_origin', $2, '2026-06-15', 'Policy committee cutoff', 'https://example.test/cutoffs')`,
      [sessionId, core.lower],
    );

    // A prior session's Housing chair must never join this session's referrals (finding 6).
    const prior = await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13') returning id`,
      [core.jurisdictionId],
    );
    priorSessionId = prior.rows[0]!.id;
    const oldChair = await c.query<{ id: string }>(
      "insert into core.people (full_name, sort_name) values ('Old Chair', 'Chair, Old') returning id",
    );
    personIds.push(oldChair.rows[0]!.id);
    await c.query(
      "insert into core.committee_members (committee_id, person_id, session_id, role) values ($1, $2, $3, 'chair')",
      [housingId, oldChair.rows[0]!.id, priorSessionId],
    );

    // A state with no stored cutoffs and no recorded chairs, for the coverage notes.
    otherJurisdictionId = `ocd-jurisdiction/test:k09-${t}-other/government`;
    otherAbbr = "q" + abbr[1]!;
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Other Legislature')`,
      [otherJurisdictionId, `Other ${t}`, otherAbbr],
    );
    await c.query(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2027-2028', '2027-28 session', 'biennium', true, '2027-01-11')`,
      [otherJurisdictionId],
    );

    // A cutoff still in the future decides nothing: heard_before_cutoff must be null (finding 5).
    const future = await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2099-2100', '2099-2100 session', 'biennium', true, '2099-01-12') returning id`,
      [core.jurisdictionId],
    );
    futureSessionId = future.rows[0]!.id;
    const futureBill = await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                               identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, $3, 'HB', 9001, 'HB 9001', 'A future bill', 'in_committee', '2099-01-12',
               '2099-01-12', '\\x00', now()) returning id`,
      [core.jurisdictionId, futureSessionId, core.lower],
    );
    futureBillId = futureBill.rows[0]!.id;
    await c.query(
      `insert into core.bill_actions
         (bill_id, ordinal, acted_on, chamber_id, actor, committee_id, description, classification, action_hash)
       values ($1, 1, '2099-01-20', $2, 'chamber', $3, 'Referred to Housing.', array['referral-committee'], $4)`,
      [futureBillId, core.lower, housingId, randomBytes(32)],
    );
    await c.query(
      `insert into core.session_cutoffs (session_id, kind, chamber_id, cutoff_on, label, source_url)
       values ($1, 'policy_committee_origin', $2, '2099-02-15', 'Future cutoff', 'https://example.test/cutoffs')`,
      [futureSessionId, core.lower],
    );

    // A removed bill and an appointment bill, each with a sponsor, an action, and a vote. No public
    // view may return them (finding 7).
    const hiddenBill = async (identifier: string, base: number, classification: string | null, removed: boolean) => {
      const r = await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, classification,
                                 removed_at, content_hash, changed_at)
         values ($1, $2, $3, 'HB', $4, $5, $6, 'in_committee', '2027-01-12', '2027-01-12',
                 $7::text[], $8, '\\x00', now()) returning id`,
        [
          core.jurisdictionId,
          sessionId,
          core.lower,
          base,
          identifier,
          `${identifier} title`,
          classification ? [classification] : [],
          removed ? new Date() : null,
        ],
      );
      return r.rows[0]!.id;
    };
    removedBillId = await hiddenBill("HB 91", 91, null, true);
    appointmentBillId = await hiddenBill("HB 92", 92, "appointment", false);
    for (const [billId, ordinal] of [
      [removedBillId, 41],
      [appointmentBillId, 42],
    ] as const) {
      await c.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)
         values ($1, $2, 'Sam Sponsor', 'primary', 1, '2027-01-12')`,
        [billId, personIds[3]],
      );
      await c.query(
        `insert into core.bill_actions
           (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
         values ($1, $2, '2027-01-12', $3, 'chamber', 'First reading.', $4)`,
        [billId, ordinal, core.lower, randomBytes(32)],
      );
      const vote = await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                 record_kind, result, reported_counts, counts_match, source_key)
         values ($1, $2, $3, '2027-02-20', 'Final passage', 'passage', 'majority_elected', 'roll_call',
                 'pass', '{"aye": 1, "nay": 0}', true, $4) returning id`,
        [sessionId, core.lower, billId, `k742-hidden-vote-${billId}`],
      );
      await c.query(
        "insert into core.vote_casts (vote_id, name_raw, position) values ($1, 'Moreno', 'aye')",
        [vote.rows[0]!.id],
      );
    }

    orgId = randomUUID();
    await c.query("insert into core.orgs (id, name, normalized_name) values ($1, 'Tenants Union', $2)", [
      orgId,
      `tenants union ${t}`,
    ]);
    await c.query(
      `insert into core.lobby_reports
         (jurisdiction_id, org_id, client_name_raw, lobbyist_name, period_start, period_end, compensation, expenses,
          subjects, issues, source_key, source_url, changed_at)
       values ($1, $2, $3, 'Ada Lobbyist', '2027-01-01', '2027-01-31', 1200.50, 30.25,
               array['housing'], array['Housing'], $4, 'https://example.test/pdc', '2027-02-01T00:00:00Z')
       returning id`,
      [core.jurisdictionId, orgId, `Tenants Union ${t}`, `k742-pdc-${t}`],
    );
    await c.query(
      `insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)
       values ($1, $2, '2027-01-01', 'report', $3::jsonb)`,
      [orgId, core.bills[0]!.id, JSON.stringify({ reports: [{ source_key: `k742-pdc-${t}` }] })],
    );

    registrantId = BigInt(`0x${t}`) * 1000n + 1n;
    clientId = registrantId + 1n;
    await c.query("insert into core.lda_registrants (id, name, content_hash) values ($1, 'Federal Firm', $2)", [
      registrantId.toString(),
      randomBytes(32),
    ]);
    await c.query(
      "insert into core.lda_clients (id, registrant_id, name, content_hash) values ($1, $2, 'Water District', $3)",
      [clientId.toString(), registrantId.toString(), randomBytes(32)],
    );
    const lda = await c.query<{ id: string }>(
      `insert into core.lobby_reports
         (jurisdiction_id, client_name_raw, lobbyist_name, period_start, period_end, subjects, issues, source_key,
          changed_at)
       values ($1, $2, 'Federal Firm', '2027-02-01', '2027-02-28', '{}', '{}', $3, '2027-03-02T00:00:00Z')
       returning id`,
      [core.jurisdictionId, `Water District ${t}`, `k742-lda-${t}`],
    );
    await c.query(
      `insert into core.lda_filings
         (filing_uuid, filing_type, kind, amendment, no_activity, filing_year, filing_period, period_start,
          period_end, registrant_id, client_id, income, posted_at, document_url, report_id, content_hash)
       values ($1, 'Q1', 'report', false, false, 2027, 'first_quarter', '2027-02-01', '2027-02-28',
               $2, $3, 5000, '2027-03-01T12:00:00Z', 'https://example.test/lda', $4, $5)`,
      [randomUUID(), registrantId.toString(), clientId.toString(), lda.rows[0]!.id, randomBytes(32)],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await client?.end();
  const c = await admin();
  try {
    await c.query(
      "delete from core.lobby_bill_links where bill_id in (select id from core.bills where jurisdiction_id = $1)",
      [core.jurisdictionId],
    );
    await c.query(
      "delete from core.lda_filings where report_id in (select id from core.lobby_reports where jurisdiction_id = $1)",
      [core.jurisdictionId],
    );
    await c.query("delete from core.lobby_reports where jurisdiction_id = $1", [core.jurisdictionId]);
    if (clientId !== undefined) await c.query("delete from core.lda_clients where id = $1", [clientId.toString()]);
    if (registrantId !== undefined) {
      await c.query("delete from core.lda_registrants where id = $1", [registrantId.toString()]);
    }
    if (orgId) await c.query("delete from core.orgs where id = $1", [orgId]);
    await c.query(
      "delete from core.session_cutoffs where session_id in (select id from core.sessions where jurisdiction_id = $1)",
      [core.jurisdictionId],
    );
    await c.query("delete from core.hearings where jurisdiction_id = $1", [core.jurisdictionId]);
    await c.query(
      "delete from core.committee_members where committee_id in (select id from core.committees where jurisdiction_id = $1)",
      [core.jurisdictionId],
    );
    await c.query(
      "delete from core.bill_actions where bill_id in (select id from core.bills where jurisdiction_id = $1)",
      [core.jurisdictionId],
    );
    await c.query(
      "delete from core.bill_sponsors where bill_id in (select id from core.bills where jurisdiction_id = $1)",
      [core.jurisdictionId],
    );
    await c.query("delete from core.committees where jurisdiction_id = $1", [core.jurisdictionId]);
    if (personIds.length > 0) await c.query("delete from core.people where id = any($1::uuid[])", [personIds]);
    if (otherJurisdictionId) {
      await c.query("delete from core.sessions where jurisdiction_id = $1", [otherJurisdictionId]);
      await c.query("delete from core.jurisdictions where id = $1", [otherJurisdictionId]);
    }
  } finally {
    await c.end();
  }
  await cleanup(t);
});

describe("views", () => {
  it("bills: filters by state, orders by number, and reports the newest changed_at", async () => {
    const result = await run({
      from: "bills",
      where: [
        { field: "bills.state", op: "eq", value: abbr },
        { field: "bills.session_id", op: "eq", value: sessionId },
      ],
      order_by: [{ field: "bills.base_number", dir: "asc" }],
      limit: 10,
    });
    expect(result.columns).toContain("bills.identifier");
    expect(result.rows.map((row) => row["bills.identifier"])).toEqual(["HB 1", "HB 2", "HB 3"]);
    expect(result.row_count).toBe(3);
    expect(result.capped).toBe(false);
    expect(result.as_of).toMatch(/^\d{4}-\d{2}-\d{2}T/);
    // Dates stay dates, never a JS Date shifted by a time zone.
    expect(result.rows[0]!["bills.introduced_on"]).toBe("2027-01-12");
  });

  it("bills: no row has no as_of", async () => {
    const result = await run({
      from: "bills",
      where: [
        { field: "bills.identifier", op: "eq", value: "HB 999" },
        { field: "bills.session_id", op: "eq", value: sessionId },
      ],
    });
    expect(result.rows).toEqual([]);
    expect(result.row_count).toBe(0);
    expect(result.as_of).toBeNull();
  });

  it("sponsors: one primary sponsor, with the person's name", async () => {
    const result = await run({
      from: "sponsors",
      where: [
        { field: "sponsors.bill_id", op: "in", value: [core.bills[0]!.id] },
        { field: "sponsors.kind", op: "eq", value: "primary" },
      ],
    });
    expect(result.row_count).toBe(1);
    expect(result.rows[0]!["sponsors.sponsor_name"]).toBe("Sam Sponsor");
    expect(result.rows[0]!["sponsors.bill_id"]).toBe(core.bills[0]!.id);
  });

  it("referrals: a heard referral and an unheard one", async () => {
    const result = await run({
      from: "referrals",
      where: [{ field: "referrals.bill_id", op: "eq", value: core.bills[0]!.id }],
      order_by: [{ field: "referrals.acted_on", dir: "asc" }],
    });
    expect(result.row_count).toBe(2);
    const housing = result.rows.find((row) => row["referrals.committee"] === "Housing")!;
    const environment = result.rows.find((row) => row["referrals.committee"] === "Environment")!;
    expect(housing["referrals.heard_before_cutoff"]).toBe(true);
    expect(environment["referrals.heard_before_cutoff"]).toBe(false);
    expect(housing["referrals.committee_cutoff_on"]).toBe("2026-06-15");
  });

  it("referrals: a future cutoff has not blocked anything, so the answer is null", async () => {
    const result = await run({
      from: "referrals",
      where: [{ field: "referrals.bill_id", op: "eq", value: futureBillId }],
    });
    expect(result.row_count).toBe(1);
    expect(result.rows[0]!["referrals.committee_cutoff_on"]).toBe("2099-02-15");
    expect(result.rows[0]!["referrals.heard_before_cutoff"]).toBeNull();
  });

  it("committee_members: a chair from a prior session does not join this session's referral", async () => {
    const result = await run({
      from: "referrals",
      join: ["committee_members"],
      where: [
        { field: "referrals.bill_id", op: "eq", value: core.bills[1]!.id },
        { field: "committee_members.role", op: "eq", value: "chair" },
      ],
    });
    expect(result.rows.map((row) => row["committee_members.person_name"])).toEqual(["Ada Chair"]);
  });

  it("sponsors, actions, roll_calls, and positions leave out a removed bill and an appointment", async () => {
    const hidden = [removedBillId, appointmentBillId];
    const sponsors = await run({
      from: "sponsors",
      where: [{ field: "sponsors.bill_id", op: "in", value: hidden }],
    });
    expect(sponsors.row_count).toBe(0);
    const actions = await run({
      from: "actions",
      where: [{ field: "actions.bill_id", op: "in", value: hidden }],
    });
    expect(actions.row_count).toBe(0);
    const rollCalls = await run({
      from: "roll_calls",
      where: [{ field: "roll_calls.bill_id", op: "in", value: hidden }],
    });
    expect(rollCalls.row_count).toBe(0);
    const positions = await run({
      from: "positions",
      where: [{ field: "positions.bill_id", op: "in", value: hidden }],
    });
    expect(positions.row_count).toBe(0);
  });

  it("notes a queried state with no stored cutoffs and no recorded chairs", async () => {
    const cutoff = await run({
      from: "cutoffs",
      where: [{ field: "cutoffs.state", op: "eq", value: otherAbbr }],
    });
    expect(cutoff.rows).toEqual([]);
    expect(cutoff.notes?.join(" ")).toMatch(/No committee cutoffs are stored/);

    const chairs = await run({
      from: "committee_members",
      where: [
        { field: "committee_members.state", op: "eq", value: otherAbbr },
        { field: "committee_members.role", op: "eq", value: "chair" },
      ],
    });
    expect(chairs.rows).toEqual([]);
    expect(chairs.notes?.join(" ")).toMatch(/No chair or vice chair is recorded/);

    const covered = await run({
      from: "cutoffs",
      where: [
        { field: "cutoffs.state", op: "eq", value: abbr },
        { field: "cutoffs.session_id", op: "eq", value: sessionId },
      ],
    });
    expect(covered.row_count).toBe(1);
    expect(covered.notes).toBeUndefined();
  });

  it("actions: every action on a bill, including referrals", async () => {
    const result = await run({
      from: "actions",
      where: [{ field: "actions.bill_id", op: "eq", value: core.bills[0]!.id }],
    });
    expect(result.row_count).toBe(6);
    expect(result.rows.some((row) => row["actions.committee"] === "Housing")).toBe(true);
  });

  it("hearings: the hearing, its committee, and its time", async () => {
    const result = await run({
      from: "hearings",
      where: [
        { field: "hearings.state", op: "eq", value: abbr },
        { field: "hearings.session_id", op: "eq", value: sessionId },
      ],
    });
    expect(result.row_count).toBe(1);
    expect(result.rows[0]!["hearings.committee"]).toBe("Housing");
    expect(result.rows[0]!["hearings.starts_at"]).toBe("2026-06-10T18:00:00.000Z");
    expect(result.rows[0]!["hearings.status"]).toBe("held");
  });

  it("roll_calls: the vote and its reported counts", async () => {
    const result = await run({
      from: "roll_calls",
      where: [{ field: "roll_calls.bill_id", op: "eq", value: core.bills[0]!.id }],
    });
    expect(result.row_count).toBe(1);
    expect(result.rows[0]!["roll_calls.motion"]).toBe("Final passage");
    expect(result.rows[0]!["roll_calls.reported_counts"]).toEqual({ aye: 3, nay: 2 });
  });

  it("positions: Aye and Nay as stored, with excused kept apart", async () => {
    const result = await run({
      from: "positions",
      where: [{ field: "positions.bill_id", op: "eq", value: core.bills[0]!.id }],
      order_by: [{ field: "positions.position", dir: "asc" }],
    });
    expect(result.row_count).toBe(6);
    expect(result.rows.map((row) => row["positions.position"])).toEqual([
      "aye",
      "aye",
      "aye",
      "excused",
      "nay",
      "nay",
    ]);
  });

  it("committees: the two committees with their chamber", async () => {
    const result = await run({
      from: "committees",
      where: [{ field: "committees.id", op: "in", value: [housingId, environmentId] }],
      order_by: [{ field: "committees.name", dir: "asc" }],
    });
    expect(result.rows.map((row) => row["committees.name"])).toEqual(["Environment", "Housing"]);
    expect(result.rows[0]!["committees.chamber"]).toBe("House of Representatives");
  });

  it("committee_members: a chair can be found by role", async () => {
    const result = await run({
      from: "committee_members",
      where: [
        { field: "committee_members.committee_id", op: "eq", value: housingId },
        { field: "committee_members.session_id", op: "eq", value: sessionId },
        { field: "committee_members.role", op: "eq", value: "chair" },
      ],
    });
    expect(result.row_count).toBe(1);
    expect(result.rows[0]!["committee_members.person_name"]).toBe("Ada Chair");
  });

  it("cutoffs: the session's policy committee cutoff", async () => {
    const result = await run({
      from: "cutoffs",
      where: [
        { field: "cutoffs.state", op: "eq", value: abbr },
        { field: "cutoffs.session_id", op: "eq", value: sessionId },
      ],
    });
    expect(result.row_count).toBe(1);
    expect(result.rows[0]!["cutoffs.kind"]).toBe("policy_committee_origin");
    expect(result.rows[0]!["cutoffs.cutoff_on"]).toBe("2026-06-15");
  });

  it("lobbying: PDC and LD-2 reports, their amounts and official links", async () => {
    const result = await run({
      from: "lobbying",
      where: [
        { field: "lobbying.state", op: "eq", value: abbr },
        { field: "lobbying.client", op: "contains", value: t },
      ],
      order_by: [{ field: "lobbying.period_start", dir: "desc" }],
    });
    expect(result.rows.map((row) => row["lobbying.client"])).toEqual([
      `Water District ${t}`,
      `Tenants Union ${t}`,
    ]);
    expect(result.rows[0]!["lobbying.income"]).toBe(5000);
    expect(result.rows[0]!["lobbying.document_url"]).toBe("https://example.test/lda");
    expect(result.rows[1]!["lobbying.compensation"]).toBe(1200.5);
    expect(result.rows[1]!["lobbying.income"]).toBeNull();
    expect(result.as_of).not.toBeNull();
  });
});

describe("filters", () => {
  it("runs every operation, and each value stays a parameter", async () => {
    const cases: { name: string; filter: Record<string, unknown>; rows: number }[] = [
      { name: "eq", filter: { field: "bills.base_number", op: "eq", value: 2 }, rows: 1 },
      { name: "ne", filter: { field: "bills.stage", op: "ne", value: "dead" }, rows: 3 },
      { name: "in", filter: { field: "bills.identifier", op: "in", value: ["HB 1", "HB 2"] }, rows: 2 },
      { name: "gte", filter: { field: "bills.base_number", op: "gte", value: 2 }, rows: 2 },
      { name: "lte", filter: { field: "bills.base_number", op: "lte", value: 2 }, rows: 2 },
      { name: "between", filter: { field: "bills.base_number", op: "between", value: [1, 2] }, rows: 2 },
      { name: "contains", filter: { field: "bills.title", op: "contains", value: "tenant" }, rows: 1 },
      { name: "is_null", filter: { field: "bills.short_title", op: "is_null" }, rows: 3 },
      { name: "not_null", filter: { field: "bills.identifier", op: "not_null" }, rows: 3 },
      { name: "date", filter: { field: "bills.introduced_on", op: "gte", value: "2027-01-12" }, rows: 3 },
      {
        name: "timestamp",
        filter: { field: "bills.changed_at", op: "gte", value: "2020-01-01T00:00:00-08:00" },
        rows: 3,
      },
    ];
    for (const item of cases) {
      const result = await run({
        from: "bills",
        where: [
          { field: "bills.state", op: "eq", value: abbr },
          { field: "bills.session_id", op: "eq", value: sessionId },
          item.filter,
        ],
      });
      expect(result.row_count, item.name).toBe(item.rows);
    }
  });

  it("refuses an operation a field's type cannot use", async () => {
    await expect(
      run({ from: "bills", where: [{ field: "bills.subjects", op: "gte", value: "x" }] }),
    ).rejects.toMatchObject({ kind: "validation" });
    await expect(
      run({ from: "bills", where: [{ field: "bills.stage", op: "contains", value: 4 }] }),
    ).rejects.toMatchObject({ kind: "validation" });
  });
});

describe("grouping and aggregates", () => {
  it("counts, sums, and finds min and max in one row", async () => {
    const result = await run({
      from: "bills",
      where: [
        { field: "bills.state", op: "eq", value: abbr },
        { field: "bills.session_id", op: "eq", value: sessionId },
      ],
      aggregates: [
        { fn: "count", field: "bills.id", as: "n" },
        { fn: "count_distinct", field: "bills.bill_type", as: "types" },
        { fn: "sum", field: "bills.base_number", as: "total" },
        { fn: "min", field: "bills.base_number", as: "low" },
        { fn: "max", field: "bills.base_number", as: "high" },
      ],
    });
    expect(result.rows).toEqual([{ n: 3, types: 1, total: 6, low: 1, high: 3 }]);
    expect(result.as_of).toBeNull();
  });

  it("groups by a field and orders by the aggregate", async () => {
    const result = await run({
      from: "positions",
      where: [{ field: "positions.bill_id", op: "eq", value: core.bills[0]!.id }],
      group_by: ["positions.position"],
      aggregates: [{ fn: "count", field: "positions.name", as: "n" }],
      order_by: [{ field: "n", dir: "desc" }],
    });
    expect(result.rows).toEqual([
      { "positions.position": "aye", n: 3 },
      { "positions.position": "nay", n: 2 },
      { "positions.position": "excused", n: 1 },
    ]);
  });
});

describe("joins", () => {
  it("joins a bill to its primary sponsor", async () => {
    const result = await run({
      from: "bills",
      join: ["sponsors"],
      where: [
        { field: "bills.identifier", op: "eq", value: "HB 1" },
        { field: "bills.session_id", op: "eq", value: sessionId },
        { field: "sponsors.kind", op: "eq", value: "primary" },
      ],
    });
    expect(result.row_count).toBe(1);
    expect(result.rows[0]!["bills.identifier"]).toBe("HB 1");
    expect(result.rows[0]!["sponsors.sponsor_name"]).toBe("Sam Sponsor");
  });

  it("joins a bill to its hearing through the agenda", async () => {
    const result = await run({
      from: "bills",
      join: ["hearings"],
      where: [
        { field: "bills.identifier", op: "eq", value: "HB 1" },
        { field: "bills.session_id", op: "eq", value: sessionId },
      ],
    });
    expect(result.row_count).toBe(1);
    expect(result.rows[0]!["hearings.committee"]).toBe("Housing");
  });

  it("joins a bill to a lobbying report through its links", async () => {
    const result = await run({
      from: "bills",
      join: ["lobbying"],
      where: [
        { field: "bills.identifier", op: "eq", value: "HB 1" },
        { field: "bills.session_id", op: "eq", value: sessionId },
      ],
    });
    expect(result.row_count).toBe(1);
    expect(result.rows[0]!["lobbying.client"]).toBe(`Tenants Union ${t}`);
  });

  it("joins only the report the link names, not another of the same organization and month (K-978)", async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name, period_start, period_end,
           compensation_low, compensation_high, source_key, filer_key)
         values ($1, $2, 'Tenants Union elsewhere', 'Range Firm', '2027-01-01', '2027-12-31', 10000, 24999.99, $3, 'tx-1')`,
        [core.jurisdictionId, orgId, `k742-other-${t}`],
      );
      const where = [
        { field: "bills.identifier", op: "eq", value: "HB 1" },
        { field: "bills.session_id", op: "eq", value: sessionId },
      ];
      const bill = await run({ from: "bills", join: ["lobbying"], where });
      expect(bill.rows.map((r) => r["lobbying.client"])).toEqual([`Tenants Union ${t}`]);
      const report = await run({ from: "lobbying", join: ["bills"], where: [{ field: "lobbying.org_id", op: "eq", value: orgId }] });
      expect(report.rows.map((r) => r["lobbying.client"])).toEqual([`Tenants Union ${t}`]);
    } finally {
      await c.query("delete from core.lobby_reports where source_key = $1", [`k742-other-${t}`]);
      await c.end();
    }
  });

  it("refuses a join path the registry does not have", async () => {
    await expect(run({ from: "bills", join: ["committee_members"] })).rejects.toMatchObject({
      kind: "validation",
    });
    await expect(run({ from: "committees", join: ["sponsors", "positions"] })).rejects.toMatchObject({
      kind: "validation",
    });
  });

  it("refuses a fourth join", async () => {
    await expect(
      run({ from: "bills", join: ["sponsors", "referrals", "actions", "roll_calls"] }),
    ).rejects.toMatchObject({ kind: "validation" });
  });

  it("compiles every join path the registry allows", () => {
    for (const from of VIEW_NAMES) {
      for (const edge of VIEWS[from]!.joins) {
        const compiled = compileQuery(validateQuery({ from, join: [edge.to], limit: 1 }));
        expect(compiled.sql, `${from} -> ${edge.to}`).toContain("join (select");
      }
    }
  });
});

describe("order and limit", () => {
  it("orders newest number first, caps at the limit, and says so", async () => {
    const result = await run({
      from: "bills",
      where: [
        { field: "bills.state", op: "eq", value: abbr },
        { field: "bills.session_id", op: "eq", value: sessionId },
      ],
      order_by: [{ field: "bills.base_number", dir: "desc" }],
      limit: 2,
    });
    expect(result.rows.map((row) => row["bills.identifier"])).toEqual(["HB 3", "HB 2"]);
    expect(result.row_count).toBe(2);
    expect(result.capped).toBe(true);
  });

  it("refuses a limit outside 1 to 10,000", async () => {
    await expect(run({ from: "bills", limit: 0 })).rejects.toMatchObject({ kind: "validation" });
    await expect(run({ from: "bills", limit: 10_001 })).rejects.toMatchObject({ kind: "validation" });
  });
});

describe("strictness", () => {
  it("refuses unknown keys, views, fields, and operations", async () => {
    await expect(run({ from: "bills", select: ["id"] })).rejects.toMatchObject({ kind: "validation" });
    await expect(run({ from: "app.users" })).rejects.toMatchObject({ kind: "validation" });
    await expect(run({ from: "workspaces" })).rejects.toMatchObject({ kind: "validation" });
    await expect(
      run({ from: "bills", where: [{ field: "bills.nope", op: "eq", value: 1 }] }),
    ).rejects.toMatchObject({ kind: "validation" });
    await expect(
      run({ from: "bills", where: [{ field: "bills.stage", op: "like", value: "x" }] }),
    ).rejects.toMatchObject({ kind: "validation" });
    await expect(
      run({ from: "bills", where: [{ field: "bills.stage", op: "eq", value: "x", extra: 1 }] }),
    ).rejects.toMatchObject({ kind: "validation" });
  });

  it("refuses names inherited from Object.prototype", async () => {
    for (const name of ["constructor", "__proto__", "toString", "hasOwnProperty"]) {
      await expect(run({ from: name })).rejects.toMatchObject({ kind: "validation" });
      await expect(run({ from: "bills", join: [name] })).rejects.toMatchObject({ kind: "validation" });
      await expect(
        run({ from: "bills", where: [{ field: `bills.${name}`, op: "eq", value: "x" }] }),
      ).rejects.toMatchObject({ kind: "validation" });
    }
  });

  it("refuses more than four group_by fields and a field that is not grouped", async () => {
    await expect(
      run({
        from: "bills",
        group_by: ["bills.identifier", "bills.title", "bills.stage", "bills.state", "bills.bill_type"],
      }),
    ).rejects.toMatchObject({ kind: "validation" });
    await expect(
      run({
        from: "bills",
        group_by: ["bills.stage"],
        order_by: [{ field: "bills.identifier", dir: "asc" }],
      }),
    ).rejects.toMatchObject({ kind: "validation" });
  });

  it("never lets a value into the SQL text; an injection attempt stays a parameter", async () => {
    const spy = spyClient();
    const injection = "x'; drop table core.bills; --";
    const result = await run(
      { from: "bills", where: [{ field: "bills.title", op: "contains", value: injection }] },
      { tx: { client: spy.client } },
    );
    expect(result.row_count).toBe(0);
    const planned = spy.calls.find((call) => isExplain(call.text.trim()))!;
    const ran = spy.calls.find((call) => call.text.trim().startsWith("select") && (call.params?.length ?? 0) > 0)!;
    expect(planned.text).not.toContain(injection);
    expect(planned.params).toBeUndefined();
    expect(ran.text).not.toContain(injection);
    expect(ran.params).toContain(injection);
    const still = await client.query<{ ok: boolean }>("select to_regclass('core.bills') is not null as ok");
    expect(still.rows[0]!.ok).toBe(true);
  });

  it("reachable SQL never names an app table", () => {
    for (const view of VIEW_NAMES) {
      const compiled = compileQuery(validateQuery({ from: view, limit: 1 }));
      expect(compiled.sql, view).not.toMatch(/\bapp\./);
      expect(compiled.sql, view).toContain(`from (select`);
    }
  });
});

describe("guards", () => {
  it("refuses a query over the cost ceiling before it runs, and still counts it", async () => {
    const kv: KV = memoryKV(() => NOW);
    const spy = spyClient({ explainCost: QUERY_COST_CEILING + 1 });
    await expect(
      run(
        { from: "bills", limit: 3 },
        { userId: paid.id, tier: "advocate", kv, tx: { client: spy.client } },
      ),
    ).rejects.toMatchObject({ kind: "cost" });
    expect(spy.calls.some((call) => call.text.trim().startsWith("select") && (call.params?.length ?? 0) > 0)).toBe(false);
    expect(statementKinds(spy.calls)).not.toContain("prepare");
    expect(statementKinds(spy.calls)).not.toContain("deallocate");
    const planned = spy.calls.find((call) => isExplain(call.text.trim()))!;
    expect(planned.text).toMatch(/^explain \(generic_plan, format json\) select/i);
    expect(planned.params).toBeUndefined();
    expect(await kv.get(queryKey(DAY, paid.id))).toBe("1");
  });

  it("leaves no prepared statement after an out-of-range integer is refused", async () => {
    const kv = memoryKV(() => NOW);
    const spy = spyClient();
    await expect(
      run(
        { from: "bills", where: [{ field: "bills.base_number", op: "eq", value: 10_000_000_000 }] },
        { userId: paid.id, kv, tx: { client: spy.client } },
      ),
    ).rejects.toMatchObject({ kind: "validation" });
    expect(spy.calls.some((call) => /^(prepare|deallocate)\b/i.test(call.text.trim()))).toBe(false);
    const prepared = await client.query<{ n: number }>("select count(*)::int as n from pg_prepared_statements");
    expect(prepared.rows[0]!.n).toBe(0);
    expect(await kv.get(queryKey(DAY, paid.id))).toBeNull();
  });

  it("reads a free plan through the shared cache, counts it, and still refuses over cost", async () => {
    const kv = memoryKV(() => NOW);
    const ctx = context({ userId: free.id, tier: "public" as Tier, kv, shared: NO_SHARED, tx: { client } });
    ctx.shared = async <T,>(_key: readonly unknown[], read: (c: ClientBase) => Promise<T>) => read(client);
    const result = await runQuery(
      ctx,
      {
        from: "bills",
        where: [
          { field: "bills.state", op: "eq", value: abbr },
          { field: "bills.session_id", op: "eq", value: sessionId },
        ],
        limit: 2,
      },
      { now: () => NOW },
    );
    expect(result.row_count).toBe(2);
    expect(ctx.cached).toBe(false);
    expect(await kv.get(queryKey(DAY, free.id))).toBe("1");

    const costKv = memoryKV(() => NOW);
    const spy = spyClient({ explainCost: QUERY_COST_CEILING + 1 });
    const costCtx = context({ userId: free.id, tier: "public" as Tier, kv: costKv, shared: NO_SHARED });
    costCtx.shared = async <T,>(_key: readonly unknown[], read: (c: ClientBase) => Promise<T>) => read(spy.client);
    await expect(
      runQuery(costCtx, { from: "bills", limit: 3 }, { now: () => NOW }),
    ).rejects.toMatchObject({ kind: "cost" });
    expect(await costKv.get(queryKey(DAY, free.id))).toBe("1");
  });

  it("turns SQLSTATE 57014 into a narrow-the-filters error", async () => {
    const kv: KV = memoryKV(() => NOW);
    const spy = spyClient({ throwOnExecute: true });
    await expect(
      run({ from: "bills", limit: 3 }, { userId: paid.id, kv, tx: { client: spy.client } }),
    ).rejects.toMatchObject({ kind: "timeout" });
    await expect(
      run({ from: "bills", limit: 3 }, { userId: paid.id, kv: memoryKV(() => NOW), tx: { client: spy.client } }),
    ).rejects.toThrow(/narrow the filters/i);
    expect(await kv.get(queryKey(DAY, paid.id))).toBe("1");
  });

  it("refuses a free user's 51st query and a paid user's 201st", async () => {
    const freeKv: KV = memoryKV(() => NOW);
    await freeKv.put(queryKey(DAY, free.id), String(QUERY_DAILY_CAP.public));
    await expect(
      run(
        { from: "bills", limit: 1 },
        { userId: free.id, tier: "public" as Tier, kv: freeKv, shared: NO_SHARED, tx: { client } },
      ),
    ).rejects.toMatchObject({ kind: "budget" });

    const paidKv: KV = memoryKV(() => NOW);
    await paidKv.put(queryKey(DAY, paid.id), String(QUERY_DAILY_CAP.advocate));
    await expect(
      run({ from: "bills", limit: 1 }, { userId: paid.id, tier: "advocate", kv: paidKv, tx: { client } }),
    ).rejects.toMatchObject({ kind: "budget" });
  });

  it("counts one query and refuses the next when the budget is one short", async () => {
    const kv: KV = memoryKV(() => NOW);
    await kv.put(queryKey(DAY, free.id), String(QUERY_DAILY_CAP.public - 1));
    const first = await run(
      {
        from: "bills",
        where: [
          { field: "bills.state", op: "eq", value: abbr },
          { field: "bills.session_id", op: "eq", value: sessionId },
        ],
        limit: 1,
      },
      { userId: free.id, tier: "public" as Tier, kv, shared: NO_SHARED, tx: { client } },
    );
    expect(first.row_count).toBe(1);
    expect(await kv.get(queryKey(DAY, free.id))).toBe(String(QUERY_DAILY_CAP.public));
    await expect(
      run(
        { from: "bills", limit: 1 },
        { userId: free.id, tier: "public" as Tier, kv, shared: NO_SHARED, tx: { client } },
      ),
    ).rejects.toMatchObject({ kind: "budget" });
  });

  it("does not count a validation failure", async () => {
    const kv: KV = memoryKV(() => NOW);
    await expect(
      run({ from: "not_a_view" }, { userId: paid.id, kv, tx: { client } }),
    ).rejects.toMatchObject({ kind: "validation" });
    expect(await kv.get(queryKey(DAY, paid.id))).toBeNull();
  });
});

describe("the committee-chairs question", () => {
  it("ranks blocked referrals by committee and chair and returns the definition", async () => {
    const question = blockedInCommittee({ state: abbr, sessionId, limit: 10 });
    const result = await run(question.query, {}, question.definition);
    expect(result.columns).toEqual([
      "referrals.committee_id",
      "committees.name",
      "committee_members.person_name",
      "blocked_bills",
    ]);
    expect(result.rows).toEqual([
      {
        "referrals.committee_id": housingId,
        "committees.name": "Housing",
        "committee_members.person_name": "Ada Chair",
        blocked_bills: 2,
      },
      {
        "referrals.committee_id": environmentId,
        "committees.name": "Environment",
        "committee_members.person_name": "Eve Chair",
        blocked_bills: 1,
      },
    ]);
    expect(result.row_count).toBe(2);
    expect(result.capped).toBe(false);
    expect(result.definition).toContain(QUERY_DEFINITIONS.blocked_in_committee);
    expect(result.definition).toContain(QUERY_DEFINITIONS.committee_chair);
    expect(result.definition).toMatch(/referred to the committee and given no hearing before the session's committee cutoff/);
  });
});

describe("definitions from the fields a query uses", () => {
  it("adds the definition for heard_before_cutoff, position, and role without a caller's definition", async () => {
    const blocked = await run({
      from: "referrals",
      where: [
        { field: "referrals.bill_id", op: "eq", value: core.bills[0]!.id },
        { field: "referrals.heard_before_cutoff", op: "not_null" },
      ],
    });
    expect(blocked.definition).toBe(QUERY_DEFINITIONS.blocked_in_committee);

    const positions = await run({
      from: "positions",
      where: [
        { field: "positions.bill_id", op: "eq", value: core.bills[0]!.id },
        { field: "positions.position", op: "not_null" },
      ],
    });
    expect(positions.definition).toContain(QUERY_DEFINITIONS.positions);

    const chairs = await run({
      from: "committee_members",
      where: [{ field: "committee_members.role", op: "eq", value: "chair" }],
    });
    expect(chairs.definition).toContain(QUERY_DEFINITIONS.committee_chair);

    const both = await run(
      {
        from: "referrals",
        where: [
          { field: "referrals.bill_id", op: "eq", value: core.bills[0]!.id },
          { field: "referrals.heard_before_cutoff", op: "not_null" },
        ],
      },
      {},
      QUERY_DEFINITIONS.as_of,
    );
    expect(both.definition?.startsWith(QUERY_DEFINITIONS.as_of)).toBe(true);
    expect(both.definition).toContain(QUERY_DEFINITIONS.blocked_in_committee);
  });
});

describe("definitions and views registry", () => {
  it("exports a plain-language definition for every derived measure it names", () => {
    expect(QUERY_DEFINITIONS.blocked_in_committee).toBeTruthy();
    expect(QUERY_DEFINITIONS.committee_chair).toBeTruthy();
    expect(QUERY_DEFINITIONS.positions).toMatch(/aye and nay/);
    expect(QUERY_DEFINITIONS.as_of).toMatch(/newest source time/);
  });

  it("names every allowlisted view and no app table", () => {
    expect([...VIEW_NAMES].sort()).toEqual(
      [
        "actions",
        "bills",
        "committee_members",
        "committees",
        "cutoffs",
        "hearings",
        "lobbying",
        "positions",
        "referrals",
        "roll_calls",
        "sponsors",
      ].sort(),
    );
    for (const view of VIEW_NAMES) expect(VIEWS[view]!.columns.id).toBeTruthy();
  });
});
