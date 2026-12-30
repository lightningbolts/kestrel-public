// K-734 Done when: the four precise lookup tools. Each filter and grouping returns the exact
// expected rows and counts, the keyset cursor is stable when a row is added above it, compare_votes
// agrees with its listed roll calls, and lobbying never names a person from testimony. The new
// tools are free and appended to tools/list; every tool main had stays byte-identical.
import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { sharedRead } from "@/lib/cache";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { callTool, handleMessage, userTier, type McpDeps } from "@/lib/mcp/server";
import { ALL_TOOLS, BILL_TOOLS, LOOKUP_TOOLS, RULE_TOOLS, type Tier } from "@/lib/mcp/tiers";
import { kvUsage } from "@/lib/mcp/usage";
import { countBillTotal, findBills, LOOKUP_TOTAL_CAP, type BillLookupFilters } from "@/lib/data/lookups";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";
import mainToolsList from "./fixtures/k734-main-tools-list.json";

const t = tag();
const ORIGIN = "https://kestrel.test";
let core: Core;
type U = { id: string; email: string };
let free: U;
let advocate: U;
let team: U;
let firm: U;
let db: Client;
let abbrA: string;
let abbrB: string;
let abbrC: string;
let abbrD: string;
let sessionA: string;
let sessionB: string;
let sessionD: string;
let lowerA: string;
let lowerB: string;
let lowerC: string;
let lowerD: string;
let stateD: string;
const people = {} as Record<"p1" | "p2" | "p3" | "p4" | "p5" | "d2" | "d3" | "r2" | "pD1" | "pD2", string>;
const bills = {} as Record<"b1" | "b2" | "b3" | "b4" | "b5" | "b6" | "c1" | "c2" | "c3" | "d1", string>;
const votes = {} as Record<"v1" | "v2" | "v3" | "v4" | "v5" | "v6" | "v7" | "v8" | "v9", string>;
let committee1: string;
let committee2: string;
let org1: string;
let org2: string;
let report1: string;
let report2: string;
let report3: string;
const ldaId = Number.parseInt(t.slice(0, 6), 16) + 100_000;
const ldaClientId = ldaId + 1;
const ldaFiling = randomUUID();

function deps(userId: string, over: Partial<McpDeps> = {}): McpDeps {
  return {
    userId,
    origin: ORIGIN,
    limiter: memoryMcpLimiter(),
    usage: kvUsage(memoryKV()),
    dbBusy: async () => false,
    shared: sharedRead,
    tierOf: (id) => userTier(id),
    ...over,
  };
}

type Result = { isError: boolean; content: { text: string }[]; structuredContent?: Record<string, unknown> };
const call = (d: McpDeps, name: string, args: Record<string, unknown> = {}) => callTool(d, name, args) as Promise<Result>;

type ToolEntry = {
  name: string;
  title: string;
  description: string;
  inputSchema: Record<string, unknown>;
  annotations: Record<string, unknown>;
};
const MAIN = mainToolsList as Record<Tier, ToolEntry[]>;

async function toolEntries(d: McpDeps): Promise<ToolEntry[]> {
  const res = await handleMessage(d, { jsonrpc: "2.0", id: 1, method: "tools/list" });
  return (((await res!.json()) as { result: { tools: ToolEntry[] } }).result.tools ?? []);
}

async function toolNames(d: McpDeps): Promise<string[]> {
  return (await toolEntries(d)).map((x) => x.name);
}

async function setPlan(slug: string, plan: Tier) {
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = $1 where slug = $2", [plan, slug]);
  } finally {
    await c.end();
  }
}

/**
 * An unused two-letter test code that names no real legislature. The q prefix is this file's alone:
 * other files draw x and z codes, and two files running at once could pick the same one.
 *
 * A few files seed fixed q codes; a code this file picked before such a file inserts its row would
 * name two legislatures at once (K-759), so those codes are never drawn.
 */
const FIXED_Q = ["qh", "qj", "qk", "qm", "qu", "qv", "qw", "qy"];
async function freeAbbr(taken: string[]): Promise<string> {
  const offset = Number.parseInt(t.slice(0, 2), 16) % 26;
  for (let i = 0; i < 26; i++) {
    const candidate = `q${String.fromCharCode(97 + ((offset + i) % 26))}`;
    if (taken.includes(candidate) || FIXED_Q.includes(candidate)) continue;
    const c = await admin();
    try {
      const used = (await c.query("select 1 from core.jurisdictions where abbr = $1", [candidate])).rowCount;
      if (!used) return candidate;
    } finally {
      await c.end();
    }
  }
  throw new Error("No free two-letter test legislature code.");
}

async function state(abbr: string, suffix: string, name: string): Promise<{ id: string; lower: string; session: string }> {
  const id = `ocd-jurisdiction/test:k734${suffix}-${t}/government`;
  const lower = `k734${suffix}-${t}-lower`;
  const upper = `k734${suffix}-${t}-upper`;
  await db.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'state', $2, $3, 'America/Los_Angeles', $2)`,
    [id, name, abbr],
  );
  await db.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
     values ($1, $3, 'lower', 'House of Representatives', 'Representative', 98),
            ($2, $3, 'upper', 'Senate', 'Senator', 49)`,
    [lower, upper, id],
  );
  const session = (
    await db.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2027-2028', '2027-28 session', 'biennium', true, '2027-01-11') returning id`,
      [id],
    )
  ).rows[0]!.id;
  return { id, lower, session };
}

async function person(name: string, party: string, chamber: string): Promise<string> {
  const id = (
    await db.query<{ id: string }>(
      "insert into core.people (full_name, sort_name) values ($1, $2) returning id",
      [`${name} ${t}`, `${name} ${t}`],
    )
  ).rows[0]!.id;
  await db.query(
    `insert into core.person_roles (person_id, chamber_id, party, start_date)
     values ($1, $2, $3, '2020-01-01')`,
    [id, chamber, party],
  );
  return id;
}

async function bill(input: {
  jurisdiction: string;
  session: string;
  chamber: string;
  type: string;
  number: number;
  title: string;
  stage: string;
  classification: string[];
  introduced: string;
  lastAction: string;
}): Promise<string> {
  return (
    await db.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
         identifier, title, stage, classification, introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, $3, $4, $5, $6, $7, $8, $9::text[], $10, $11, $12, now()) returning id`,
      [
        input.jurisdiction,
        input.session,
        input.chamber,
        input.type,
        input.number,
        `${input.type} ${input.number}`,
        input.title,
        input.stage,
        input.classification,
        input.introduced,
        input.lastAction,
        Buffer.from([0]),
      ],
    )
  ).rows[0]!.id;
}

async function action(billId: string, on: string, chamber: string, committee: string | null, description: string) {
  await db.query(
    `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, committee_id, description, action_hash)
     values ($1, 1, $2, $3, $4, $5, $6, decode(md5($7), 'hex'))`,
    [billId, on, chamber, committee ? "committee" : "chamber", committee, description, `${billId}-${on}-${description}`],
  );
}

async function sponsor(billId: string, personId: string, name: string) {
  await sponsorOrdinal(billId, personId, name, 1);
}

async function sponsorOrdinal(billId: string, personId: string, name: string, ordinal: number, committee: string | null = null) {
  await db.query(
    `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, committee_id)
     values ($1, $2, $3, 'primary', $4, $5)`,
    [billId, personId, name, ordinal, committee],
  );
}

async function vote(input: {
  bill: string;
  on: string;
  motion: string;
  recordKind: "roll_call" | "committee_report";
  key: string;
  session?: string;
  chamber?: string;
  committee?: string | null;
  casts: { person: string; name: string; position: string; party: string; district: string }[];
}): Promise<string> {
  const id = (
    await db.query<{ id: string }>(
      `insert into core.votes (session_id, chamber_id, bill_id, committee_id, voted_on, motion, motion_kind, threshold,
         record_kind, result, reported_counts, counts_match, direction, source_key)
       values ($1, $2, $3, $11, $4, $5, $6, $7, $8, $9, '{}', true, 1, $10) returning id`,
      [
        input.session ?? sessionA,
        input.chamber ?? lowerA,
        input.bill,
        input.on,
        input.motion,
        input.recordKind === "roll_call" ? "passage" : "committee",
        input.recordKind === "roll_call" ? "majority_elected" : "majority_committee",
        input.recordKind,
        input.recordKind === "roll_call" ? "pass" : null,
        input.key,
        input.committee ?? null,
      ],
    )
  ).rows[0]!.id;
  for (const c of input.casts) {
    await db.query(
      `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
       values ($1, $2, $3, $4, $5, $6)`,
      [id, c.person, c.name, c.position, c.party, c.district],
    );
  }
  return id;
}

beforeAll(async () => {
  core = await makeCore(t);
  db = await admin();
  abbrA = await freeAbbr([]);
  abbrB = await freeAbbr([abbrA]);
  abbrC = await freeAbbr([abbrA, abbrB]);
  abbrD = await freeAbbr([abbrA, abbrB, abbrC]);
  // Keep makeCore's three bills out of the lookup dataset; its infrastructure is reused.
  await db.query("update core.bills set removed_at = now() where jurisdiction_id = $1", [core.jurisdictionId]);
  await db.query("update core.jurisdictions set kind = 'state', abbr = $1, name = $2 where id = $3", [
    abbrA,
    `Test A ${t}`,
    core.jurisdictionId,
  ]);
  lowerA = core.lower;
  sessionA = (
    await db.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId])
  ).rows[0]!.id;
  const b = await state(abbrB, "b", `Test B ${t}`);
  const c = await state(abbrC, "c", `Test C ${t}`);
  const d = await state(abbrD, "d", `Test D ${t}`);
  lowerB = b.lower;
  lowerC = c.lower;
  lowerD = d.lower;
  stateD = d.id;
  sessionB = b.session;
  sessionD = d.session;

  [free, advocate, team, firm] = (await Promise.all(
    ["Fay", "Abe", "Tam", "Flo"].map((n) => makeUser(t, n)),
  )) as [U, U, U, U];
  await makeWorkspace(free.id, `fay-${t}`, "Fay free");
  await makeWorkspace(advocate.id, `abe-${t}`, "Abe personal");
  await makeWorkspace(team.id, `tam-${t}`, "Tam team");
  await makeWorkspace(firm.id, `flo-${t}`, "Flo firm");
  await setPlan(`abe-${t}`, "advocate");
  await setPlan(`tam-${t}`, "team");
  await setPlan(`flo-${t}`, "firm");

  people.p1 = await person("Ada", "Democratic", lowerA);
  people.p2 = await person("Lee", "Republican", lowerA);
  people.p3 = await person("Park", "Independent", lowerA);
  people.p4 = await person("Diaz", "Democratic", lowerB);
  people.p5 = await person("Nolan", "Independent", lowerA);
  people.d2 = await person("Fox", "Democratic", lowerA);
  people.d3 = await person("Reyes", "Democratic", lowerA);
  people.r2 = await person("Kim", "Republican", lowerA);
  people.pD1 = await person("Lopez", "Democratic", lowerD);
  people.pD2 = await person("Hart", "Republican", lowerD);
  // The second sponsor's role starts later; the first-listed sponsor (ordinal 1) must still win.
  await db.query("update core.person_roles set start_date = '2025-01-01' where person_id = $1", [people.pD2]);
  // The edge-case votes sit in legislature B; give the compared members a role there too so the
  // tool can name their party in that session.
  await db.query(
    `insert into core.person_roles (person_id, chamber_id, party, start_date) values
       ($1, $3, 'Democratic', '2020-01-01'), ($2, $3, 'Independent', '2020-01-01')`,
    [people.p1, people.p3, lowerB],
  );

  committee1 = (
    await db.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name, short_name, kind, classification, active)
       values ($1, $2, $3, 'Housing', 'policy', 'committee', true) returning id`,
      [core.jurisdictionId, lowerA, `Housing ${t}`],
    )
  ).rows[0]!.id;
  committee2 = (
    await db.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name, short_name, kind, classification, active)
       values ($1, $2, $3, 'Ways', 'fiscal', 'committee', true) returning id`,
      [core.jurisdictionId, lowerA, `Ways ${t}`],
    )
  ).rows[0]!.id;

  bills.b1 = await bill({
    jurisdiction: core.jurisdictionId,
    session: sessionA,
    chamber: lowerA,
    type: "HB",
    number: 101,
    title: "Concerning tenant protections",
    stage: "introduced",
    classification: ["bill"],
    introduced: "2027-01-05",
    lastAction: "2027-01-05",
  });
  bills.b2 = await bill({
    jurisdiction: core.jurisdictionId,
    session: sessionA,
    chamber: lowerA,
    type: "HB",
    number: 102,
    title: "Concerning water rights",
    stage: "in_committee",
    classification: ["bill"],
    introduced: "2027-01-20",
    lastAction: "2027-02-01",
  });
  bills.b3 = await bill({
    jurisdiction: core.jurisdictionId,
    session: sessionA,
    chamber: lowerA,
    type: "SB",
    number: 101,
    title: "Concerning school levies",
    stage: "passed_origin",
    classification: ["bill"],
    introduced: "2027-02-10",
    lastAction: "2027-03-01",
  });
  bills.b4 = await bill({
    jurisdiction: core.jurisdictionId,
    session: sessionA,
    chamber: lowerA,
    type: "HB",
    number: 103,
    title: "Concerning utility rates",
    stage: "dead",
    classification: ["bill"],
    introduced: "2027-02-15",
    lastAction: "2027-04-01",
  });
  bills.b5 = await bill({
    jurisdiction: core.jurisdictionId,
    session: sessionA,
    chamber: lowerA,
    type: "HJR",
    number: 101,
    title: "Concerning the budget",
    stage: "passed_both",
    classification: ["joint resolution"],
    introduced: "2027-03-01",
    lastAction: "2027-04-15",
  });
  bills.b6 = await bill({
    jurisdiction: b.id,
    session: sessionB,
    chamber: lowerB,
    type: "HB",
    number: 201,
    title: "Concerning ferries",
    stage: "enacted",
    classification: ["bill"],
    introduced: "2027-01-10",
    lastAction: "2027-05-01",
  });
  bills.c1 = await bill({
    jurisdiction: c.id,
    session: c.session,
    chamber: lowerC,
    type: "HB",
    number: 301,
    title: "Cursor first",
    stage: "introduced",
    classification: ["bill"],
    introduced: "2027-01-01",
    lastAction: "2027-01-10",
  });
  bills.c2 = await bill({
    jurisdiction: c.id,
    session: c.session,
    chamber: lowerC,
    type: "HB",
    number: 302,
    title: "Cursor second",
    stage: "introduced",
    classification: ["bill"],
    introduced: "2027-01-02",
    lastAction: "2027-02-10",
  });
  bills.c3 = await bill({
    jurisdiction: c.id,
    session: c.session,
    chamber: lowerC,
    type: "HB",
    number: 303,
    title: "Cursor third",
    stage: "introduced",
    classification: ["bill"],
    introduced: "2027-01-03",
    lastAction: "2027-03-10",
  });
  bills.d1 = await bill({
    jurisdiction: d.id,
    session: d.session,
    chamber: lowerD,
    type: "HB",
    number: 401,
    title: "Concerning the governor's desk",
    stage: "to_executive",
    classification: ["bill"],
    introduced: "2027-01-10",
    lastAction: "2027-06-01",
  });

  await sponsor(bills.b1, people.p1, `Ada ${t}`);
  await sponsor(bills.b2, people.p1, `Ada ${t}`);
  await sponsor(bills.b3, people.p2, `Lee ${t}`);
  await sponsor(bills.b4, people.p2, `Lee ${t}`);
  await sponsor(bills.b5, people.p3, `Park ${t}`);
  await sponsor(bills.b6, people.p4, `Diaz ${t}`);
  // Two primary sponsors from different parties: the first-listed one (ordinal 1) is the bill's
  // party, never whoever's role started latest (K-734 review).
  await sponsorOrdinal(bills.d1, people.pD1, `Lopez ${t}`, 1);
  await sponsorOrdinal(bills.d1, people.pD2, `Hart ${t}`, 2);

  await action(bills.b1, "2027-01-05", lowerA, committee1, "Referred to Housing.");
  await action(bills.b2, "2027-02-01", lowerA, committee1, "Heard in Housing.");
  await action(bills.b3, "2027-03-01", lowerA, committee2, "Heard in Ways.");
  await action(bills.b4, "2027-04-01", lowerA, committee2, "Died in Ways.");
  await action(bills.b5, "2027-04-15", lowerA, null, "Third reading.");

  const casts = (
    v1: [string, string],
    v2: [string, string],
    v3: [string, string],
    v4: [string, string],
  ) => [
    { person: people.p1, name: `Ada ${t}`, position: v1[0], party: "Democratic", district: "1" },
    { person: people.p2, name: `Lee ${t}`, position: v2[0], party: "Republican", district: "2" },
    { person: people.d2, name: `Fox ${t}`, position: v3[0], party: "Democratic", district: "3" },
    { person: people.d3, name: `Reyes ${t}`, position: "aye", party: "Democratic", district: "5" },
    { person: people.r2, name: `Kim ${t}`, position: v4[0], party: "Republican", district: "4" },
  ];
  votes.v1 = await vote({
    bill: bills.b1,
    on: "2027-02-20",
    motion: "Final passage",
    recordKind: "roll_call",
    key: `k734-${t}-v1`,
    casts: casts(["aye", "x"], ["aye", "x"], ["aye", "x"], ["aye", "x"]),
  });
  votes.v2 = await vote({
    bill: bills.b2,
    on: "2027-03-01",
    motion: "Final passage",
    recordKind: "roll_call",
    key: `k734-${t}-v2`,
    casts: casts(["aye", "x"], ["nay", "x"], ["aye", "x"], ["nay", "x"]),
  });
  votes.v3 = await vote({
    bill: bills.b3,
    on: "2027-03-15",
    motion: "Final passage",
    recordKind: "roll_call",
    key: `k734-${t}-v3`,
    casts: casts(["nay", "x"], ["nay", "x"], ["aye", "x"], ["nay", "x"]),
  });
  votes.v4 = await vote({
    bill: bills.b4,
    on: "2027-04-01",
    motion: "Final passage",
    recordKind: "roll_call",
    key: `k734-${t}-v4`,
    casts: casts(["aye", "x"], ["excused", "x"], ["aye", "x"], ["aye", "x"]),
  });
  votes.v5 = await vote({
    bill: bills.b5,
    on: "2027-04-15",
    motion: "Final passage",
    recordKind: "roll_call",
    key: `k734-${t}-v5`,
    casts: casts(["excused", "x"], ["aye", "x"], ["aye", "x"], ["aye", "x"]),
  });
  votes.v6 = await vote({
    bill: bills.b1,
    on: "2027-01-30",
    motion: "Committee report",
    recordKind: "committee_report",
    key: `k734-${t}-v6`,
    casts: [
      { person: people.p1, name: `Ada ${t}`, position: "do_pass", party: "Democratic", district: "1" },
      { person: people.p2, name: `Lee ${t}`, position: "do_pass", party: "Republican", district: "2" },
    ],
  });

  // A second session for the party-majority edge cases: a vote where each party ties (so there is
  // no majority), an independent's casts, and two disagreements with room to cap the list.
  const tied = (...positions: [string, string, string, string, string, string]) => [
    { person: people.p1, name: `Ada ${t}`, position: positions[0], party: "Democratic", district: "1" },
    { person: people.d2, name: `Fox ${t}`, position: positions[1], party: "Democratic", district: "3" },
    { person: people.p2, name: `Lee ${t}`, position: positions[2], party: "Republican", district: "2" },
    { person: people.r2, name: `Kim ${t}`, position: positions[3], party: "Republican", district: "4" },
    { person: people.p3, name: `Park ${t}`, position: positions[4], party: "Independent", district: "6" },
    { person: people.p5, name: `Nolan ${t}`, position: positions[5], party: "Independent", district: "7" },
  ];
  const edge = async (on: string, key: string, positions: [string, string, string, string, string, string]) =>
    vote({
      bill: bills.b6,
      on,
      motion: "Final passage",
      recordKind: "roll_call",
      key: `k734-${t}-${key}`,
      session: sessionB,
      chamber: lowerB,
      casts: tied(...positions),
    });
  votes.v7 = await edge("2027-02-10", "v7", ["aye", "nay", "aye", "nay", "aye", "nay"]);
  votes.v8 = await edge("2027-02-11", "v8", ["aye", "aye", "nay", "nay", "aye", "aye"]);
  votes.v9 = await edge("2027-02-12", "v9", ["nay", "nay", "aye", "aye", "nay", "nay"]);

  org1 = (
    await db.query<{ id: string }>(
      "insert into core.orgs (name, normalized_name) values ($1, $2) returning id",
      [`Tenants Union ${t}`, `tenants-union-${t}`],
    )
  ).rows[0]!.id;
  org2 = (
    await db.query<{ id: string }>(
      "insert into core.orgs (name, normalized_name) values ($1, $2) returning id",
      [`Water Works ${t}`, `water-works-${t}`],
    )
  ).rows[0]!.id;

  async function report(input: {
    jurisdiction: string;
    org: string;
    client: string;
    filer: string;
    start: string;
    end: string;
    compensation: number;
    expenses: number;
    subjects: string[];
    key: string;
    sourceUrl: string | null;
    reportId: number;
  }): Promise<string> {
    return (
      await db.query<{ id: string }>(
        `insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name,
           period_start, period_end, compensation, expenses, subjects, issues, source_key, source_url,
           filer_pdc_id, report_id, changed_at)
         values ($1, $2, $3, $4, $5, $6, $7, $8, $9::text[], $9::text[], $10, $11, $12, $13, now())
         returning id`,
        [
          input.jurisdiction,
          input.org,
          input.client,
          input.filer,
          input.start,
          input.end,
          input.compensation,
          input.expenses,
          input.subjects,
          input.key,
          input.sourceUrl,
          `F-${t}-${input.reportId}`,
          input.reportId,
        ],
      )
    ).rows[0]!.id;
  }
  report1 = await report({
    jurisdiction: core.jurisdictionId,
    org: org1,
    client: `Tenants Union ${t}`,
    filer: `Cascade Strategies ${t}`,
    start: "2027-01-01",
    end: "2027-01-31",
    compensation: 1000,
    expenses: 50,
    subjects: ["Housing"],
    key: `k734-${t}-pdc-1`,
    sourceUrl: `https://pdc.test/${t}/1`,
    reportId: 1101,
  });
  report2 = await report({
    jurisdiction: core.jurisdictionId,
    org: org2,
    client: `Water Works ${t}`,
    filer: `Rainier Lobby ${t}`,
    start: "2027-02-01",
    end: "2027-02-28",
    compensation: 2000,
    expenses: 0,
    subjects: ["Water"],
    key: `k734-${t}-pdc-2`,
    sourceUrl: `https://pdc.test/${t}/2`,
    reportId: 1102,
  });
  report3 = await report({
    jurisdiction: b.id,
    org: org1,
    client: `Tenants Union ${t}`,
    filer: `Federal Firm ${t}`,
    start: "2027-01-01",
    end: "2027-03-31",
    compensation: 5000,
    expenses: 0,
    subjects: ["HOU"],
    key: `k734-${t}-lda-1`,
    sourceUrl: null,
    reportId: 1103,
  });

  await db.query(
    `insert into core.lda_registrants (id, name, content_hash) values ($1, $2, $3)`,
    [ldaId, `Federal Firm ${t}`, Buffer.from([0])],
  );
  await db.query(
    `insert into core.lda_clients (id, registrant_id, name, org_id, content_hash) values ($1, $2, $3, $4, $5)`,
    [ldaClientId, ldaId, `Tenants Union ${t}`, org1, Buffer.from([0])],
  );
  await db.query(
    `insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity, filing_year,
       filing_period, period_start, period_end, registrant_id, client_id, income, expenses, posted_at,
       document_url, report_id, content_hash)
     values ($1, 'Q1', 'report', false, false, 2027, 'first_quarter', '2027-01-01', '2027-03-31',
             $2, $3, 5000, 0, now(), $4, $5, $6)`,
    [ldaFiling, ldaId, ldaClientId, `https://lda.test/${t}/filing`, report3, Buffer.from([0])],
  );
  await db.query(
    `insert into core.lda_activities (filing_uuid, ordinal, issue_code, description)
     values ($1, 1, 'HOU', 'Housing')`,
    [ldaFiling],
  );
  await db.query(
    `insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type, base_number, mention, bill_id)
     values ($1, 1, 2027, 'HB', 101, 'H.R.101', $2)`,
    [ldaFiling, bills.b1],
  );

  await db.query(
    `insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence) values
       ($1, $2, '2027-01-01', 'report', $4::jsonb),
       ($1, $3, '2027-01-01', 'report', $4::jsonb),
       ($1, $2, '2027-01-01', 'testimony', $5::jsonb)`,
    [
      org1,
      bills.b1,
      bills.b2,
      JSON.stringify({ reports: [{ source_key: `k734-${t}-pdc-1` }] }),
      JSON.stringify({ testimony_id: "testimony-1", person: "Jane Doe" }),
    ],
  );
});

afterAll(async () => {
  if (db) {
    try {
      await db.query("delete from core.lobby_bill_links where org_id = any($1::uuid[])", [[org1, org2]]);
      await db.query("delete from core.lda_bill_mentions where filing_uuid = $1", [ldaFiling]);
      await db.query("delete from core.lda_activities where filing_uuid = $1", [ldaFiling]);
      await db.query("delete from core.lda_filings where filing_uuid = $1", [ldaFiling]);
      await db.query("delete from core.lda_clients where id = $1", [ldaClientId]);
      await db.query("delete from core.lda_registrants where id = $1", [ldaId]);
      await db.query("delete from core.lobby_reports where source_key like $1", [`k734-${t}-%`]);
      await db.query("delete from core.orgs where id = any($1::uuid[])", [[org1, org2]]);
      const allPeople = Object.values(people);
      const jurisdictions = [core.jurisdictionId];
      for (const abbr of [abbrB, abbrC, abbrD]) {
        const id = (
          await db.query<{ id: string }>("select id from core.jurisdictions where abbr = $1 and kind = 'state'", [abbr])
        ).rows[0]?.id;
        if (id) jurisdictions.push(id);
      }
      await db.query(
        `delete from core.votes where bill_id in (select id from core.bills where jurisdiction_id = any($1::text[]))
            or session_id in (select id from core.sessions where jurisdiction_id = any($1::text[]))`,
        [jurisdictions],
      );
      for (const table of ["bill_actions", "bill_sponsors", "event_keys"]) {
        await db.query(
          `delete from core.${table} where bill_id in (select id from core.bills where jurisdiction_id = any($1::text[]))`,
          [jurisdictions],
        );
      }
      await db.query("delete from core.bill_sponsors where person_id = any($1::uuid[])", [allPeople]);
      await db.query("delete from core.bills where jurisdiction_id = any($1::text[])", [jurisdictions]);
      await db.query(
        "delete from core.committee_members where committee_id in (select id from core.committees where jurisdiction_id = any($1::text[]))",
        [jurisdictions],
      );
      await db.query("delete from core.committees where jurisdiction_id = any($1::text[])", [jurisdictions]);
      await db.query("delete from core.person_roles where person_id = any($1::uuid[])", [allPeople]);
      await db.query("delete from core.people where id = any($1::uuid[])", [allPeople]);
      for (const id of jurisdictions.slice(1)) {
        await db.query("delete from core.sessions where jurisdiction_id = $1", [id]);
        await db.query("delete from core.chambers where jurisdiction_id = $1", [id]);
        await db.query("delete from core.jurisdictions where id = $1", [id]);
      }
    } finally {
      await db.end();
    }
  }
  await cleanup(t);
});

describe("this file's q codes", () => {
  // A file that seeds a fixed q code missing from FIXED_Q shares it with a legislature drawn here,
  // and both files then count each other's bills (K-926).
  it("never include one another file seeds", () => {
    const dir = fileURLToPath(new URL(".", import.meta.url));
    const seeded = readdirSync(dir)
      .filter((f) => /\.test\.tsx?$/.test(f))
      .flatMap((f) => [...readFileSync(`${dir}/${f}`, "utf8").matchAll(/^(?:export )?const \w+ = ["'](q[a-z])["']/gm)].map((m) => m[1]!));
    expect(seeded.filter((code) => !FIXED_Q.includes(code))).toEqual([]);
  });
});

describe("the tool list", () => {
  it("gives the four new tools to free users, after every existing free tool", async () => {
    const names = await toolNames(deps(free.id));
    expect(names).toEqual([...BILL_TOOLS]);
    expect(names.slice(-(LOOKUP_TOOLS.length + RULE_TOOLS.length))).toEqual([...LOOKUP_TOOLS, ...RULE_TOOLS]);
  });

  it("gives every paid tier the four new tools, after every existing paid tool", async () => {
    for (const u of [advocate, team, firm]) expect(await toolNames(deps(u.id))).toEqual([...ALL_TOOLS]);
  });

  // The fixture was recorded from main's tools/list reply at 6ed7832f (before this branch), one
  // tier at a time, and stored as JSON preserving key order. `toEqual` compares values; the
  // JSON.stringify comparison also pins key order, which is the "byte-identical" claim.
  it("keeps every tool main had byte-identical, with the four appended at the end", async () => {
    const users: Record<Tier, U> = { public: free, advocate: advocate, team: team, firm: firm };
    for (const tier of ["public", "advocate", "team", "firm"] as Tier[]) {
      const entries = await toolEntries(deps(users[tier].id));
      const main = MAIN[tier];
      expect(entries.slice(0, main.length), tier).toEqual(main);
      expect(JSON.stringify(entries.slice(0, main.length)), tier).toBe(JSON.stringify(main));
      expect(entries.slice(main.length).map((x) => x.name), tier).toEqual([...LOOKUP_TOOLS, ...RULE_TOOLS]);
    }
  });

  it("refuses an argument its schema does not name", async () => {
    const cases: [string, Record<string, unknown>][] = [
      ["find_bills", { session: "2027-2028" }],
      ["count_bills", { group_by: "stage", session: "2027-2028" }],
      ["compare_votes", { person_id: people.p1, session: sessionA, session_id: sessionA }],
      ["find_lobbying", { state: "wa" }],
    ];
    for (const [name, args] of cases) {
      const r = await call(deps(free.id), name, args);
      expect(r.isError, name).toBe(true);
      expect(r.content[0]!.text, name).toMatch(/Unknown argument/);
    }
  });

  it("describes each new tool as free and read-only", async () => {
    const byName = new Map((await toolEntries(deps(free.id))).map((x) => [x.name, x]));
    for (const name of LOOKUP_TOOLS) {
      const tool = byName.get(name)!;
      expect(tool.description).toContain("Free.");
      expect(tool.annotations.readOnlyHint).toBe(true);
      expect(tool.inputSchema.additionalProperties).toBe(false);
    }
  });
});

describe("find_bills", () => {
  const find = async (args: Record<string, unknown>) => {
    const r = await call(deps(free.id), "find_bills", args);
    expect(r.isError, r.content[0]?.text).toBe(false);
    return r.structuredContent!;
  };
  const ids = (body: Record<string, unknown>) => (body.bills as { bill_id: string }[]).map((b) => b.bill_id);

  it("filters by sponsor, stage, committee, dates, type, states, and words", async () => {
    expect(ids(await find({ sponsor: people.p1, states: [abbrA] }))).toEqual([bills.b2, bills.b1]);
    expect(ids(await find({ stage: "introduced", states: [abbrA] }))).toEqual([bills.b1]);
    expect(ids(await find({ stage: "in_committee", states: [abbrA] }))).toEqual([bills.b2]);
    expect(ids(await find({ stage: "passed_one_chamber", states: [abbrA] }))).toEqual([bills.b3]);
    expect(ids(await find({ committee: committee1, states: [abbrA] }))).toEqual([bills.b2, bills.b1]);
    expect(ids(await find({ committee: committee2, states: [abbrA] }))).toEqual([bills.b4, bills.b3]);
    expect(ids(await find({ introduced_from: "2027-02-01", states: [abbrA] }))).toEqual([
      bills.b5,
      bills.b4,
      bills.b3,
    ]);
    expect(ids(await find({ last_action_to: "2027-03-01", states: [abbrA] }))).toEqual([
      bills.b3,
      bills.b2,
      bills.b1,
    ]);
    expect(ids(await find({ type: "bills", states: [abbrA] }))).toEqual([
      bills.b4,
      bills.b3,
      bills.b2,
      bills.b1,
    ]);
    expect(ids(await find({ type: "HJR", states: [abbrA] }))).toEqual([bills.b5]);
    expect(ids(await find({ states: [abbrA, abbrB] }))).toEqual([
      bills.b6,
      bills.b5,
      bills.b4,
      bills.b3,
      bills.b2,
      bills.b1,
    ]);
    expect(ids(await find({ query: "water", states: [abbrA] }))).toEqual([bills.b2]);
    const total = await find({ states: [abbrA] });
    expect(total.total).toBe(5);
    expect(total.total_capped).toBe(false);
    expect(total.cap).toBe(50);
    expect(typeof total.source).toBe("string");
    expect(total.source).not.toBe("mock");
    expect((total.bills as { as_of: string }[])[0]!.as_of).toEqual(expect.any(String));
  });

  it("pages with a stable keyset cursor when a row is added above it", async () => {
    const first = await find({ states: [abbrC], limit: 2 });
    expect(ids(first)).toEqual([bills.c3, bills.c2]);
    expect(first.cursor).toEqual(expect.any(String));
    const inserted = await bill({
      jurisdiction: (
        await db.query<{ id: string }>("select id from core.jurisdictions where abbr = $1 and kind = 'state'", [abbrC])
      ).rows[0]!.id,
      session: (
        await db.query<{ id: string }>("select id from core.sessions where jurisdiction_id = (select id from core.jurisdictions where abbr = $1 and kind = 'state')", [abbrC])
      ).rows[0]!.id,
      chamber: lowerC,
      type: "HB",
      number: 304,
      title: "Cursor inserted above",
      stage: "introduced",
      classification: ["bill"],
      introduced: "2027-01-04",
      lastAction: "2027-05-01",
    });
    try {
      const second = await find({ states: [abbrC], limit: 2, cursor: first.cursor });
      expect(ids(second)).toEqual([bills.c1]);
      expect(ids(first).concat(ids(second))).not.toContain(inserted);
      expect(ids(second)).not.toContain(bills.c3);
    } finally {
      await db.query("delete from core.bills where id = $1", [inserted]);
    }
  });

  it("links /bills only with the filters that page reads", async () => {
    const plain = await find({ sponsor: people.p1, states: [abbrA], type: "bills", query: "water" });
    const url = new URL(plain.source as string);
    expect(url.pathname).toBe("/bills");
    expect(url.searchParams.get("state")).toBe(abbrA);
    expect(url.searchParams.get("role")).toBe("any");
    expect(url.searchParams.get("type")).toBe("bill");
    expect(url.searchParams.get("q")).toBe("water");
    expect(url.searchParams.has("committee")).toBe(false);
    expect(plain.source_note).toBeNull();

    const ranged = await find({ states: [abbrA], last_action_from: "2027-02-01", stage: "passed_one_chamber" });
    const rangedUrl = new URL(ranged.source as string);
    expect(rangedUrl.searchParams.get("from")).toBe("2027-02-01");
    expect(rangedUrl.searchParams.get("stage")).toBe("passed_origin,in_second_chamber");

    const omitted = await find({ committee: committee1, introduced_from: "2027-01-01", states: [abbrA] });
    expect((omitted.source_note as string)).toMatch(/committee/);
    expect((omitted.source_note as string)).toMatch(/introduced date/);
    const omittedUrl = new URL(omitted.source as string);
    expect(omittedUrl.searchParams.has("committee")).toBe(false);
    expect(omittedUrl.searchParams.has("introduced_from")).toBe(false);
  });

  it("pages bills that share a last-action date without skipping or repeating one", async () => {
    const abbr = await freeAbbr([abbrA, abbrB, abbrC, abbrD]);
    const temp = await state(abbr, "same", `Same date ${t}`);
    try {
      const common = {
        jurisdiction: temp.id,
        session: temp.session,
        chamber: temp.lower,
        type: "HB",
        stage: "introduced",
        classification: ["bill"],
        introduced: "2027-01-05",
        lastAction: "2027-04-01",
      };
      const a = await bill({ ...common, number: 1, title: "Same date one" });
      const b = await bill({ ...common, number: 2, title: "Same date two" });
      const c = await bill({ ...common, number: 3, title: "Same date three" });
      try {
        const first = await find({ states: [abbr], limit: 2 });
        expect(ids(first)).toEqual([a, b]);
        const second = await find({ states: [abbr], limit: 2, cursor: first.cursor });
        expect(ids(second)).toEqual([c]);
        expect(new Set(ids(first).concat(ids(second))).size).toBe(3);
      } finally {
        await db.query("delete from core.bills where jurisdiction_id = $1", [temp.id]);
      }
    } finally {
      await db.query("delete from core.sessions where jurisdiction_id = $1", [temp.id]);
      await db.query("delete from core.chambers where jurisdiction_id = $1", [temp.id]);
      await db.query("delete from core.jurisdictions where id = $1", [temp.id]);
    }
  });

  it("accepts ten legislatures and every stage alias", async () => {
    const ten = ["wa", "or", "ca", "nv", "az", "id", "mt", "ut", "wy", "co"];
    expect((await call(deps(free.id), "find_bills", { states: ten })).isError).toBe(false);
    const cases: [string, string, string[]][] = [
      ["introduced", abbrA, [bills.b1]],
      ["in_committee", abbrA, [bills.b2]],
      ["passed_committee", abbrA, []],
      ["passed_one_chamber", abbrA, [bills.b3]],
      ["passed_1_chamber", abbrA, [bills.b3]],
      ["passed_origin", abbrA, [bills.b3]],
      ["in_second_chamber", abbrA, []],
      ["passed_both", abbrA, [bills.b5]],
      ["passed_both", abbrD, [bills.d1]],
      ["to_executive", abbrD, [bills.d1]],
      ["enacted", abbrB, [bills.b6]],
      ["vetoed", abbrA, []],
      ["dead", abbrA, [bills.b4]],
    ];
    for (const [stage, abbr, expected] of cases) {
      expect(ids(await find({ stage, states: [abbr] })), stage).toEqual(expected);
    }
  });

  it("matches a committee through a vote alone or a sponsorship alone", async () => {
    const committees = await db.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name, short_name, kind, classification, active)
       values ($1, $2, $3, 'Vote', 'policy', 'committee', true),
              ($1, $2, $4, 'Sponsor', 'policy', 'committee', true)
       returning id`,
      [stateD, lowerD, `Vote only ${t}`, `Sponsor only ${t}`],
    );
    const [voteCommittee, sponsorCommittee] = committees.rows.map((r) => r.id);
    const viaVote = await bill({
      jurisdiction: stateD,
      session: sessionD,
      chamber: lowerD,
      type: "HB",
      number: 501,
      title: "Only a vote names this committee",
      stage: "introduced",
      classification: ["bill"],
      introduced: "2027-01-01",
      lastAction: "2027-01-02",
    });
    const viaSponsor = await bill({
      jurisdiction: stateD,
      session: sessionD,
      chamber: lowerD,
      type: "HB",
      number: 502,
      title: "Only a sponsor names this committee",
      stage: "introduced",
      classification: ["bill"],
      introduced: "2027-01-01",
      lastAction: "2027-01-02",
    });
    try {
      await vote({
        bill: viaVote,
        on: "2027-01-02",
        motion: "Committee report",
        recordKind: "committee_report",
        key: `k734-${t}-votefilter`,
        session: sessionD,
        chamber: lowerD,
        committee: voteCommittee ?? null,
        casts: [{ person: people.pD1, name: `Lopez ${t}`, position: "do_pass", party: "Democratic", district: "1" }],
      });
      await sponsorOrdinal(viaSponsor, people.pD1, `Lopez ${t}`, 1, sponsorCommittee ?? null);
      expect(ids(await find({ committee: voteCommittee, states: [abbrD] }))).toEqual([viaVote]);
      expect(ids(await find({ committee: sponsorCommittee, states: [abbrD] }))).toEqual([viaSponsor]);
    } finally {
      await db.query("delete from core.votes where bill_id = any($1::uuid[])", [[viaVote, viaSponsor]]);
      await db.query("delete from core.bill_sponsors where bill_id = any($1::uuid[])", [[viaVote, viaSponsor]]);
      await db.query("delete from core.bills where id = any($1::uuid[])", [[viaVote, viaSponsor]]);
      await db.query("delete from core.committees where id = any($1::uuid[])", [[voteCommittee, sponsorCommittee]]);
    }
  });

  it("caps the total at 10,000 and says so", async () => {
    // The 10,001 bills stay inside one rolled-back transaction: other test files run against this
    // database at the same time, and a committed burst of bills skews their row-count plan checks
    // (k317's "reads no bill of the counted legislature" read 13,068 rows in CI).
    const abbr = await freeAbbr([abbrA, abbrB, abbrC, abbrD]);
    await db.query("begin");
    try {
      const temp = await state(abbr, "cap", `Cap total ${t}`);
      await db.query(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
           identifier, title, stage, classification, introduced_on, last_action_on, content_hash, changed_at)
         select $1, $2, $3, 'HB', n, 'HB ' || n, 'Cap bill ' || n, 'introduced', array['bill'],
                '2027-01-01', '2027-01-01', $4, now()
           from generate_series(1, 10001) n`,
        [temp.id, temp.session, temp.lower, Buffer.from([0])],
      );
      const filters: BillLookupFilters = {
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
      };
      expect(await countBillTotal(db, filters)).toEqual({ total: LOOKUP_TOTAL_CAP, capped: true });
      expect(LOOKUP_TOTAL_CAP).toBe(10_000);
      expect((await findBills(db, filters, null, 1)).length).toBe(1);
    } finally {
      await db.query("rollback");
    }
    // The tool reports the cap it applies.
    const body = await find({ states: [abbrA], limit: 1 });
    expect(body.total_cap).toBe(10_000);
    expect(body.total_capped).toBe(false);
  }, 60_000);

  it("refuses a bad stage, a bad state list, a bad date range, and a bad cursor", async () => {
    const bad: Record<string, unknown>[] = [
      { stage: "passed everything" },
      { states: ["waz"] },
      { states: ["wa", "or", "ca", "nv", "az", "id", "mt", "ut", "wy", "co", "nm"] },
      { introduced_from: "2027-02-10", introduced_to: "2027-02-01" },
      { cursor: "not-a-cursor" },
      { sponsor: "not-an-id" },
    ];
    for (const args of bad) {
      const r = await call(deps(free.id), "find_bills", args);
      expect(r.isError, JSON.stringify(args)).toBe(true);
    }
  });
});

describe("count_bills", () => {
  const count = async (args: Record<string, unknown>) => {
    const r = await call(deps(free.id), "count_bills", args);
    expect(r.isError, r.content[0]?.text).toBe(false);
    return r.structuredContent!;
  };
  const groups = (body: Record<string, unknown>) =>
    (body.groups as { key: string; label: string; count: number; committee_id: string | null }[]).reduce<
      Record<string, number>
    >((acc, g) => ({ ...acc, [g.key]: g.count }), {});

  it("counts exactly by stage, state, committee, sponsor party, and month", async () => {
    const stage = await count({ group_by: "stage", states: [abbrA] });
    expect(stage.total_bills).toBe(5);
    expect(groups(stage)).toEqual({
      introduced: 1,
      in_committee: 1,
      passed_origin: 1,
      passed_both: 1,
      dead: 1,
    });
    expect(stage.group_by).toBe("stage");
    expect(stage.cap).toBe(200);

    const state = await count({ group_by: "state", states: [abbrA, abbrB] });
    expect(state.total_bills).toBe(6);
    expect(groups(state)).toEqual({ [abbrA]: 5, [abbrB]: 1 });

    const committee = await count({ group_by: "committee", states: [abbrA] });
    expect(committee.total_bills).toBe(5);
    expect(groups(committee)[committee1]).toBe(2);
    expect(groups(committee)[committee2]).toBe(2);
    expect(groups(committee)["No committee"]).toBe(1);

    const party = await count({ group_by: "sponsor_party", states: [abbrA] });
    expect(groups(party)).toEqual({ Democratic: 2, Republican: 2, Independent: 1 });

    const month = await count({ group_by: "month", states: [abbrA] });
    expect(groups(month)).toEqual({ "2027-01": 2, "2027-02": 2, "2027-03": 1 });
  });

  it("uses the find_bills filters, and returns exact counts for them", async () => {
    const passed = await count({ group_by: "stage", stage: "passed_one_chamber", type: "bills", states: [abbrA] });
    expect(passed.total_bills).toBe(1);
    expect(groups(passed)).toEqual({ passed_origin: 1 });
    const sponsored = await count({ group_by: "stage", sponsor: people.p2, states: [abbrA] });
    expect(sponsored.total_bills).toBe(2);
    expect(groups(sponsored)).toEqual({ passed_origin: 1, dead: 1 });
    const water = await count({ group_by: "state", query: "water", states: [abbrA, abbrB] });
    expect(water.total_bills).toBe(1);
    expect(groups(water)).toEqual({ [abbrA]: 1 });
  });

  it("uses the first-listed primary sponsor's party, not the latest role", async () => {
    const party = await count({ group_by: "sponsor_party", states: [abbrD] });
    expect(groups(party)).toEqual({ Democratic: 1 });
  });

  it("requires a bounding filter for committee and sponsor-party counts", async () => {
    for (const groupBy of ["committee", "sponsor_party"]) {
      const r = await call(deps(free.id), "count_bills", { group_by: groupBy });
      expect(r.isError, groupBy).toBe(true);
      expect(r.content[0]!.text).toMatch(/bounding filter/);
    }
    // Stage and state groupings are served from the stored facet counts, so no bound is needed.
    const stage = await call(deps(free.id), "count_bills", { group_by: "stage" });
    expect(stage.isError).toBe(false);
  });

  it("caps the groups at 200 and says so", async () => {
    const committees = await db.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name, short_name, kind, classification, active)
       select $1, $2, 'Cap committee ' || n || ' ' || $3, 'Cap', 'policy', 'committee', true
         from generate_series(1, 201) n
       returning id`,
      [stateD, lowerD, t],
    );
    const committeeIds = committees.rows.map((r) => r.id);
    try {
      await db.query(
        `with cs as (
           select id, row_number() over (order by name) as n
             from core.committees where id = any($1::uuid[])
         )
         insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, committee_id, description, action_hash)
         select $2, cs.n::int, '2027-06-01', $3, 'committee', cs.id, 'Cap action ' || cs.n,
                decode(md5($4 || cs.n), 'hex')
           from cs`,
        [committeeIds, bills.d1, lowerD, `cap-${t}`],
      );
      const body = await count({ group_by: "committee", states: [abbrD] });
      expect(body.total_bills).toBe(1);
      expect(body.groups_capped).toBe(true);
      expect((body.groups as unknown[]).length).toBe(200);
    } finally {
      await db.query("delete from core.bill_actions where committee_id = any($1::uuid[])", [committeeIds]);
      await db.query("delete from core.committees where id = any($1::uuid[])", [committeeIds]);
    }
  });
});

describe("compare_votes", () => {
  const compare = async (args: Record<string, unknown>) => {
    const r = await call(deps(free.id), "compare_votes", args);
    expect(r.isError, r.content[0]?.text).toBe(false);
    return r.structuredContent!;
  };

  it("compares two legislators, counting Aye and Nay only", async () => {
    const body = await compare({ person_id: people.p1, compare_with: people.p2, session: sessionA });
    const summary = body.summary as Record<string, number>;
    expect(summary.shared).toBe(5);
    expect(summary.compared).toBe(3);
    expect(summary.agreed).toBe(2);
    expect(summary.disagreed).toBe(1);
    const listed = body.roll_calls as { vote_id: string; position: string; other_position: string }[];
    expect(listed).toHaveLength(summary.disagreed!);
    expect(listed[0]!.vote_id).toBe(votes.v2);
    expect(listed[0]!.position).toBe("Aye");
    expect(listed[0]!.other_position).toBe("Nay");
    const other = body.other_positions as { person_id: string; position: string; count: number }[];
    expect(other).toContainEqual({ person_id: people.p1, position: "Excused", count: 1 });
    expect(other).toContainEqual({ person_id: people.p2, position: "Excused", count: 1 });
    const signatures = body.signatures as { person_id: string; count: number }[];
    expect(signatures).toContainEqual({ person_id: people.p1, count: 1 });
    expect(signatures).toContainEqual({ person_id: people.p2, count: 1 });
    for (const row of listed) expect(row.vote_id).not.toBe(votes.v6);
  });

  it("compares one legislator with their party majority, counting breaks apart", async () => {
    const body = await compare({ person_id: people.p1, session: sessionA });
    const summary = body.summary as Record<string, number>;
    expect(summary.eligible).toBe(4);
    expect(summary.withParty).toBe(3);
    expect(summary.broke).toBe(1);
    expect(summary.compared).toBe(4);
    const listed = body.roll_calls as { vote_id: string; position: string; party_majority: string }[];
    expect(listed).toHaveLength(summary.broke!);
    expect(listed[0]!.vote_id).toBe(votes.v3);
    expect(listed[0]!.position).toBe("Nay");
    expect(listed[0]!.party_majority).toBe("Aye");
    const other = body.other_positions as { person_id: string; position: string; count: number }[];
    expect(other).toContainEqual({ person_id: people.p1, position: "Excused", count: 1 });
    const signatures = body.signatures as { person_id: string; count: number }[];
    expect(signatures).toContainEqual({ person_id: people.p1, count: 1 });
  });

  it("accounts for a tied party and an independent, and returns the member's party", async () => {
    const tie = await compare({ person_id: people.p1, session: sessionB });
    const summary = tie.summary as Record<string, number>;
    expect(summary.shared).toBe(3);
    expect(summary.eligible).toBe(2);
    expect(summary.no_party_majority).toBe(1);
    expect(summary.withParty).toBe(2);
    expect(summary.broke).toBe(0);
    expect(tie.party).toBe("Democratic");

    const independent = await compare({ person_id: people.p3, session: sessionB });
    const iSummary = independent.summary as Record<string, number>;
    expect(iSummary.shared).toBe(3);
    expect(iSummary.eligible).toBe(0);
    expect(iSummary.no_party_majority).toBe(3);
    expect(independent.party).toBe("Independent");
  });

  it("counts an absent member as no shared votes and still names their party", async () => {
    const body = await compare({ person_id: people.p3, session: sessionA });
    const summary = body.summary as Record<string, number>;
    expect(summary.shared).toBe(0);
    expect(summary.eligible).toBe(0);
    expect(summary.no_party_majority).toBe(0);
    expect(body.party).toBe("Independent");
    expect(body.roll_calls).toEqual([]);
  });

  it("keeps the counts full when the listed breaks are capped", async () => {
    const body = await compare({ person_id: people.p1, compare_with: people.p2, session: sessionB, limit: 1 });
    const summary = body.summary as Record<string, number>;
    expect(summary.shared).toBe(3);
    expect(summary.compared).toBe(3);
    expect(summary.agreed).toBe(1);
    expect(summary.disagreed).toBe(2);
    expect((body.roll_calls as unknown[]).length).toBe(1);
  });

  it("names a missing session or person", async () => {
    const missing = "00000000-0000-4000-8000-000000000000";
    expect((await call(deps(free.id), "compare_votes", { person_id: missing, session: sessionA })).content[0]!.text).toBe(
      "No person has that id.",
    );
    expect(
      (await call(deps(free.id), "compare_votes", { person_id: people.p1, session: missing })).content[0]!.text,
    ).toBe("No session has that id.");
  });
});

describe("find_lobbying", () => {
  const find = async (args: Record<string, unknown>) => {
    const r = await call(deps(free.id), "find_lobbying", args);
    expect(r.isError, r.content[0]?.text).toBe(false);
    return r.structuredContent!;
  };
  const filings = (body: Record<string, unknown>) =>
    (body.filings as { filing_id: string; client: string; filer: string; amounts: Record<string, number | null> }[]);

  it("filters by client, filer, bill, issue code, and period", async () => {
    const client = await find({ client: `Tenants Union ${t}` });
    expect(filings(client).map((f) => f.filing_id).sort()).toEqual([report1, report3].sort());

    const filer = await find({ filer: `Strategies ${t}` });
    expect(filings(filer).map((f) => f.filing_id)).toEqual([report1]);

    // Only the report whose own source_key the link's evidence names: the testimony link and the
    // org's other filing that period do not match (K-734 review).
    const byBill = await find({ bill_id: bills.b1 });
    expect(filings(byBill).map((f) => f.filing_id)).toEqual([report1]);

    const issue = await find({ issue: "hou", client: `Tenants Union ${t}` });
    expect(filings(issue).map((f) => f.filing_id)).toEqual([report3]);

    const period = await find({
      period_from: "2027-02-01",
      period_to: "2027-02-28",
      client: `Tenants Union ${t}`,
    });
    expect(filings(period).map((f) => f.filing_id)).toEqual([report3]);
  });

  it("scopes an exact period with a client and keeps the rows it names", async () => {
    const org = await find({ client: org2, period_from: "2027-02-01", period_to: "2027-02-28" });
    expect(filings(org).map((f) => f.filing_id)).toEqual([report2]);
  });

  it("returns amounts as filed and the official source link", async () => {
    const body = await find({ filer: `Strategies ${t}` });
    const [pdc] = filings(body);
    expect(pdc!.amounts.compensation).toBe(1000);
    expect(pdc!.amounts.expenses).toBe(50);
    expect((body.filings as { source: string }[])[0]!.source).toBe(`https://pdc.test/${t}/1`);
    expect(body.source).toBe(`https://pdc.test/${t}/1`);

    const lda = await find({ issue: "HOU", client: `Tenants Union ${t}` });
    const [filing] = filings(lda);
    expect(filing!.amounts.compensation).toBe(5000);
    expect(filing!.amounts.income).toBe(5000);
    expect((lda.filings as { source: string }[])[0]!.source).toBe(`https://lda.test/${t}/filing`);
    expect((lda.filings as { lda_filing_id: string }[])[0]!.lda_filing_id).toBe(ldaFiling);
  });

  it("never returns a name from a testimony record", async () => {
    const body = await find({ bill_id: bills.b1 });
    expect(JSON.stringify(body)).not.toContain("Jane Doe");
  });

  it("caps the page and says it truncated", async () => {
    const one = await find({ client: `Tenants Union ${t}`, limit: 1 });
    expect(one.truncated).toBe(true);
    expect((one.filings as unknown[]).length).toBe(1);
    expect(one.cap).toBe(50);
  });

  it("refuses a bad date range, a bad issue code, and a name too short for the trigram index", async () => {
    expect((await call(deps(free.id), "find_lobbying", { period_from: "2027-03-01", period_to: "2027-02-01" })).isError).toBe(
      true,
    );
    expect((await call(deps(free.id), "find_lobbying", { issue: "not a code" })).isError).toBe(true);
    expect((await call(deps(free.id), "find_lobbying", { client: "Te" })).isError).toBe(true);
    expect((await call(deps(free.id), "find_lobbying", { filer: "Ca" })).isError).toBe(true);
  });
});
