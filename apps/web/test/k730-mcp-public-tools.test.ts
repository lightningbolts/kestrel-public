// K-730 Done when: the MCP tools for people, committees, hearings, dashboards, trends, districts,
// and saved AI answers. Every new tool is free, keeps its cap, returns `source` and `as_of` (never
// source "mock"), and reads free through the shared cache and paid as the user. The seven tools
// from K-160 keep their exact tools/list entries. Votes say Aye and Nay. Unknown ids and bad
// arguments are tool errors. AI answers are public and done only, even for the row's own owner.
import { createHash } from "node:crypto";
import type { ClientBase, Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser } from "@/lib/db";
import { decode, encode, sharedRead } from "@/lib/cache";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { callTool, handleMessage, userTier, type McpDeps } from "@/lib/mcp/server";
import { ALL_TOOLS, BILL_TOOLS, PUBLIC_TOOLS, type Tier } from "@/lib/mcp/tiers";
import { TOOLS, type SharedRead } from "@/lib/mcp/tools";
import { legislatures } from "@/lib/data/directory";
import { kvUsage } from "@/lib/mcp/usage";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
// The member's name carries the tag in letters. search_people sends a query with a digit to the
// directory, which reads an all-digit word such as "12345678" as a district number, so about one
// run in 25 found nobody; and only a query with no digit reaches the name index this file checks
// (K-807). Letters keep the name unique and the search on the name index (K-823).
const nameTag = t.replace(/\d/g, (d) => "ghijklmnop"[Number(d)]!);
const ORIGIN = "https://kestrel.test";
const DAY = 86_400_000;
let core: Core;
type U = { id: string; email: string };
let free: U; // no paid workspace
let paid: U; // an Advocate workspace, and the private answer's owner
let abbr: string;
let sessionId: string;
let personId: string;
let committeeId: string;
let vote2: string;
let hearingFuture: string;
let hearingPast: string;
let mapKey: string;
let districtId: string;
let capVersionId: string;
let weekNow: string;
let weekPrev: string;

/** A shared read that keeps every value in memory and counts the database reads. */
function countingShared(): SharedRead & { reads: number } {
  const store = new Map<string, string>();
  const fn = (async <T>(key: readonly unknown[], read: (c: ClientBase) => Promise<T>) => {
    const k = JSON.stringify(key);
    const hit = store.get(k);
    if (hit !== undefined) return decode<T>(hit);
    fn.reads += 1;
    const value = await asUser(null, (_db, c) => read(c), { readOnly: true });
    store.set(k, encode(value));
    return decode<T>(store.get(k)!);
  }) as SharedRead & { reads: number };
  fn.reads = 0;
  return fn;
}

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

async function setPlan(slug: string, plan: Tier) {
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = $1 where slug = $2", [plan, slug]);
  } finally {
    await c.end();
  }
}

async function toolNames(d: McpDeps): Promise<string[]> {
  const res = await handleMessage(d, { jsonrpc: "2.0", id: 1, method: "tools/list" });
  return ((await res!.json()) as { result: { tools: { name: string }[] } }).result.tools.map((x) => x.name);
}

const hash = (label: string) => createHash("sha256").update(`${label}-${t}`).digest("hex");
const ymd = (at: Date) => at.toISOString().slice(0, 10);

/** The Monday of this week, `offset` weeks away. */
function monday(offset = 0): string {
  const d = new Date();
  d.setUTCHours(0, 0, 0, 0);
  const dow = (d.getUTCDay() + 6) % 7;
  d.setUTCDate(d.getUTCDate() - dow + offset * 7);
  return ymd(d);
}

async function insertAnswer(c: Client, input: {
  cacheKey: string;
  billId: string;
  versionId: string;
  model: string;
  body: string;
  status: "done" | "pending";
  visibility: "public" | "private";
  owner: string | null;
  provider?: string;
  mode?: string;
  createdAt?: string;
}) {
  const privateRow = input.visibility === "private";
  await c.query(
    `insert into app.ai_outputs (cache_key, bill_id, version_id, task, audience, length, format, language,
       preset_version, provider, mode, model, params, prompt_template, text_sha256, input_chars, text_chars,
       checks, body, status, claimed_at, visibility, owner_user_id, created_at)
     values ($1, $2, $3, 'summary', 'public', 'words_100', 'paragraph', 'en', 'v1', $4, $5, $6, '{}', 'prompt',
             $7, 10, 10, '{}', $8, $9, case when $9 = 'pending' then now() else null end, $10, $11,
             coalesce($12::timestamptz, now()))`,
    [
      input.cacheKey,
      input.billId,
      input.versionId,
      input.provider ?? (privateRow ? "on_device" : "anthropic"),
      input.mode ?? (privateRow ? "on_device" : "byok"),
      input.model,
      hash("text"),
      input.body,
      input.status,
      input.visibility,
      input.owner,
      input.createdAt ?? null,
    ],
  );
}

beforeAll(async () => {
  core = await makeCore(t);
  [free, paid] = (await Promise.all([makeUser(t, "Free"), makeUser(t, "Paid")])) as [U, U];
  await makeWorkspace(paid.id, `paid-${t}`, "Paid firm");
  await setPlan(`paid-${t}`, "advocate");
  // The directory lists members of a state, so the fixture's city becomes a state. Its abbreviation
  // starts with x and never names a real legislature. Pick one no other row holds instead of
  // deleting rows the test did not create.
  const c = await admin();
  try {
    abbr = "";
    // Codes other files insert as they stand (k328, k335, k364, k647): taking one first would break
    // their insert (K-986).
    const fixed = ["xa", "xb", "xc", "xf", "xh", "xo", "xq"];
    const offset = Number.parseInt(t.slice(0, 2), 16) % 26;
    for (let i = 0; i < 26 && !abbr; i++) {
      const candidate = `x${String.fromCharCode(97 + ((offset + i) % 26))}`;
      if (fixed.includes(candidate)) continue;
      if ((await c.query("select 1 from core.jurisdictions where abbr = $1", [candidate])).rowCount) continue;
      try {
        await c.query("update core.jurisdictions set kind = 'state', abbr = $1, name = $2 where id = $3", [
          candidate,
          `Test ${t}`,
          core.jurisdictionId,
        ]);
        abbr = candidate;
      } catch (error) {
        // Another file took the code between the check and the update: try the next one.
        if ((error as { code?: string }).code !== "23505") throw error;
      }
    }
    if (!abbr) throw new Error("No free two-letter test legislature code.");
    sessionId = (
      await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId])
    ).rows[0]!.id;
    personId = (
      await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $2) returning id", [
        `Ada Lovelace ${nameTag}`,
        `Lovelace ${nameTag}`,
      ])
    ).rows[0]!.id;
    await c.query(
      "insert into core.person_roles (person_id, chamber_id, party, start_date, voting) values ($1, $2, 'Democratic', '2020-01-01', true)",
      [personId, core.lower],
    );
    committeeId = (
      await c.query<{ id: string }>(
        `insert into core.committees (jurisdiction_id, chamber_id, name, short_name, kind, classification, active)
         values ($1, $2, $3, 'Housing', 'policy', 'committee', true) returning id`,
        [core.jurisdictionId, core.lower, `Housing ${t}`],
      )
    ).rows[0]!.id;
    await c.query(
      "insert into core.committee_members (committee_id, person_id, session_id, role) values ($1, $2, $3, 'member')",
      [committeeId, personId, sessionId],
    );
    await c.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
       values ($1, $2, $3, 'primary', 1), ($4, $2, $3, 'primary', 1)`,
      [core.bills[0]!.id, personId, `Lovelace ${t}`, core.bills[1]!.id],
    );
    // The fixture's vote is an Aye for this member; a second vote is a Nay, so both pager pages
    // and both labels are covered.
    await c.query("update core.vote_casts set person_id = $1 where vote_id = $2 and name_raw = 'Moreno'", [
      personId,
      core.voteId,
    ]);
    vote2 = (
      await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
           record_kind, result, reported_counts, counts_match, source_key)
         values ($1, $2, $3, '2027-02-21', 'Second passage', 'passage', 'majority_elected', 'roll_call',
                 'pass', '{"aye": 1, "nay": 1}', true, $4) returning id`,
        [sessionId, core.lower, core.bills[1]!.id, `k730-${t}-vote2`],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
       values ($1, $2, 'Ada Lovelace', 'nay', 'Democratic', '1')`,
      [vote2, personId],
    );
    const future = new Date(Date.now() + 7 * DAY);
    const past = new Date(Date.now() - 7 * DAY);
    const hearings = await c.query<{ id: string }>(
      `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, kind, starts_at,
         location, status, source_key, content_hash)
       values ($1, $2, $3, $4, 'committee', $5, 'Room 1', 'scheduled', $6, $7),
              ($1, $2, $3, $4, 'committee', $8, 'Room 2', 'held', $9, $7)
       returning id`,
      [
        core.jurisdictionId,
        sessionId,
        core.lower,
        committeeId,
        future,
        `k730-${t}-hearing-future`,
        Buffer.from([0]),
        past,
        `k730-${t}-hearing-past`,
      ],
    );
    hearingFuture = hearings.rows[0]!.id;
    hearingPast = hearings.rows[1]!.id;
    await c.query(
      `insert into ml.dashboard_panels (scope, panel, jurisdiction_id, session_id, computed_at, sources, facts)
       values ($1, 'summary', $2, $3, now(), '[]', '{"loaded": true}')`,
      [abbr, core.jurisdictionId, sessionId],
    );
    await c.query(
      `insert into ml.dashboard_figures (id, scope, panel, chamber_id, grp, label, measure, value, bill_ids, person_ids, ord)
       values (uuid_v7(), $1, 'summary', $2, 'all', 'Bills introduced', 'introduced', 3, array[]::uuid[], null, 1)`,
      [abbr, core.lower],
    );
    weekNow = monday(0);
    weekPrev = monday(-1);
    await c.query(
      `insert into ml.dashboard_weeks (scope, bill_type, week, introduced, enacted, acted, actions,
         introduced_count, enacted_count, acted_count, introduced_enacted, computed_at)
       values ($1, 'all', $2::date, array[]::uuid[], array[]::uuid[], array[]::uuid[], 5, 0, 0, 0, 0, now()),
              ($1, 'all', $3::date, array[]::uuid[], array[]::uuid[], array[]::uuid[], 3, 0, 0, 0, 0, now())`,
      [abbr, weekPrev, weekNow],
    );
    districtId = (
      await c.query<{ id: string }>(
        `insert into core.districts (chamber_id, plan_year, valid_from, code, name, seats, geom, centroid)
         values ($1, 2022, '2022-01-01', '1', $2, 1,
                 st_setsrid(st_geomfromtext('MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))'), 4326)::geography,
                 st_setsrid(st_makepoint(0.5, 0.5), 4326)::geography)
         returning id`,
        [core.lower, `District 1 ${t}`],
      )
    ).rows[0]!.id;
    mapKey = `${abbr}-lower`;
    await c.query(
      `insert into ml.district_maps (map_key, jurisdiction_id, chamber_id, name, computed_at, bbox)
       values ($1, $2, $3, $4, now(), array[-1, -1, 1, 1])`,
      [mapKey, core.jurisdictionId, core.lower, `Test House ${t}`],
    );
    await c.query(
      `insert into ml.district_shapes (map_key, district_id, code, name, seats, members, bbox, figures)
       values ($1, $2, '1', $3, 1, '[]', array[-1, -1, 1, 1],
               '{"seats": {"id": "seats-1", "value": 1, "bills": 0}}')`,
      [mapKey, districtId, `District 1 ${t}`],
    );
    await insertAnswer(c, {
      cacheKey: hash("public-done"),
      billId: core.bills[0]!.id,
      versionId: core.versionId,
      model: "claude-test",
      body: "public answer",
      status: "done",
      visibility: "public",
      owner: null,
    });
    await insertAnswer(c, {
      cacheKey: hash("public-pending"),
      billId: core.bills[0]!.id,
      versionId: core.versionId,
      model: "pending-test",
      body: "",
      status: "pending",
      visibility: "public",
      owner: null,
    });
    await insertAnswer(c, {
      cacheKey: hash("private-device"),
      billId: core.bills[0]!.id,
      versionId: core.versionId,
      model: "device-test",
      body: "private answer",
      status: "done",
      visibility: "private",
      owner: paid.id,
    });
    // A second version carries twelve public answers, so the cap shows.
    capVersionId = (
      await c.query<{ id: string }>(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
         values ($1, $2, 'Cap', 2, 'https://example.test/cap') returning id`,
        [core.bills[1]!.id, `k730-${t}-cap`],
      )
    ).rows[0]!.id;
    for (let i = 0; i < 12; i++) {
      await insertAnswer(c, {
        cacheKey: hash(`cap-${i}`),
        billId: core.bills[1]!.id,
        versionId: capVersionId,
        model: `model-${i}`,
        body: `answer ${i}`,
        status: "done",
        visibility: "public",
        owner: null,
        createdAt: new Date(Date.now() - i * 60_000).toISOString(),
      });
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    if (core) {
      await c.query("delete from app.ai_outputs where version_id = any($1::uuid[])", [
        [core.versionId, capVersionId].filter(Boolean),
      ]);
      if (capVersionId) await c.query("delete from core.bill_versions where id = $1", [capVersionId]);
      await c.query("update core.vote_casts set person_id = null where person_id = $1", [personId]);
      await c.query("delete from core.bill_sponsors where person_id = $1", [personId]);
      await c.query("delete from core.committee_members where person_id = $1", [personId]);
      await c.query("delete from core.person_roles where person_id = $1", [personId]);
      await c.query("delete from core.hearings where jurisdiction_id = $1", [core.jurisdictionId]);
      await c.query("delete from core.votes where session_id = $1", [sessionId]);
      await c.query("delete from core.committees where jurisdiction_id = $1", [core.jurisdictionId]);
      await c.query("delete from core.people where id = $1", [personId]);
      await c.query("delete from ml.dashboard_weeks where scope = $1", [abbr]);
      await c.query("delete from ml.dashboard_figures where scope = $1", [abbr]);
      await c.query("delete from ml.dashboard_panels where scope = $1", [abbr]);
      await c.query("delete from ml.district_shapes where map_key = $1", [mapKey]);
      await c.query("delete from ml.district_maps where map_key = $1", [mapKey]);
      await c.query("delete from core.districts where id = $1", [districtId]);
    }
  } finally {
    await c.end();
  }
  if (core) await cleanup(t);
});

describe("tiers and the tool list", () => {
  it("lists the nine new tools for free users, in TOOLS order, and every tool for paid users", async () => {
    expect(await toolNames(deps(free.id))).toEqual([...BILL_TOOLS]);
    expect(BILL_TOOLS.slice(0, 4)).toEqual(["search_bills", "get_bill", "get_bill_text", "get_vote"]);
    expect(await toolNames(deps(paid.id))).toEqual([...ALL_TOOLS]);
    const names = await toolNames(deps(free.id));
    for (const name of PUBLIC_TOOLS) expect(names).toContain(name);
  });

  it("gives every new tool its cap, additionalProperties false, and Free in its description", () => {
    const byName = new Map(TOOLS.map((tool) => [tool.name, tool]));
    const caps: Record<string, string | RegExp> = {
      search_people: "25",
      get_person: /25 bills[\s\S]*20 votes/,
      get_person_votes: "100",
      get_committee: "25",
      get_hearings: "50",
      get_dashboard: "One legislature",
      get_trends: "104",
      get_district: "One district",
      get_ai_answers: "10",
    };
    for (const name of PUBLIC_TOOLS) {
      const tool = byName.get(name)!;
      expect(tool.inputSchema.additionalProperties).toBe(false);
      expect(tool.annotations.readOnlyHint).toBe(true);
      expect(tool.description).toContain("Free.");
      expect(tool.description).toMatch(caps[name]!);
    }
  });

  it("keeps the seven existing tools exactly as main has them", () => {
    const SEVEN = [
      {
        name: "search_bills",
        title: "Search bills",
        description:
          'Find state and federal bills by words or a bill number (such as "HB 1234"), newest action first. Returns up to 25 bills with their jurisdiction, session, title, stage, and last action, and a bill_id for the other tools. Kestrel\'s paid plans add list_workspaces, get_list, and recent_events, which read the user\'s own lists and the events on their bills.',
        inputSchema: {
          type: "object",
          properties: {
            query: { type: "string", description: "Words or a bill number." },
            state: { type: "string", description: "Two-letter code of one legislature, such as wa. Optional." },
            limit: { type: "integer", minimum: 1, maximum: 25, description: "How many bills, up to 25. Default 10." },
          },
          required: ["query"],
          additionalProperties: false,
        },
        annotations: { readOnlyHint: true, openWorldHint: false, idempotentHint: true },
      },
      {
        name: "get_bill",
        title: "Get a bill",
        description:
          "One bill: status, sponsors, the latest 50 actions, its versions, and its roll calls with Aye and Nay counts, with the official source link.",
        inputSchema: {
          type: "object",
          properties: { bill_id: { type: "string", description: "A bill_id from search_bills." } },
          required: ["bill_id"],
          additionalProperties: false,
        },
        annotations: { readOnlyHint: true, openWorldHint: false, idempotentHint: true },
      },
      {
        name: "get_bill_text",
        title: "Read a bill's text",
        description:
          "The text of one version of a bill (the newest with text unless version_id is given), from character `start`. Returns up to 20,000 characters a call on a paid plan and 5,000 on the free plan; next_start continues. A start inside a stretch no section holds moves to the next section, and the result's start says where the page begins.",
        inputSchema: {
          type: "object",
          properties: {
            bill_id: { type: "string", description: "A bill_id from search_bills." },
            version_id: { type: "string", description: "A version_id from get_bill. Optional." },
            start: { type: "integer", minimum: 0, description: "Character to start at. Default 0." },
            max_chars: { type: "integer", minimum: 1, maximum: 20000, description: "Characters to return, up to the plan's cap." },
          },
          required: ["bill_id"],
          additionalProperties: false,
        },
        annotations: { readOnlyHint: true, openWorldHint: false, idempotentHint: true },
      },
      {
        name: "get_vote",
        title: "Get a roll call",
        description: "One roll call, member by member, with party, district, and position (Aye, Nay, Excused, and so on).",
        inputSchema: {
          type: "object",
          properties: { vote_id: { type: "string", description: "A vote_id from get_bill." } },
          required: ["vote_id"],
          additionalProperties: false,
        },
        annotations: { readOnlyHint: true, openWorldHint: false, idempotentHint: true },
      },
      {
        name: "list_workspaces",
        title: "List my workspaces",
        description:
          "The user's Kestrel workspaces on the Advocate, Team, or Firm plan, and the lists in each with their bill counts. Advocate and up.",
        inputSchema: { type: "object", properties: {}, additionalProperties: false },
        annotations: { readOnlyHint: true, openWorldHint: false, idempotentHint: true },
      },
      {
        name: "get_list",
        title: "Get a list",
        description: "The bills on one list, up to 200, with each bill's stage and last action. Advocate and up.",
        inputSchema: {
          type: "object",
          properties: {
            workspace: { type: "string", description: "A workspace name (its web address) from list_workspaces." },
            list_id: { type: "string", description: "A list_id from list_workspaces." },
          },
          required: ["workspace", "list_id"],
          additionalProperties: false,
        },
        annotations: { readOnlyHint: true, openWorldHint: false, idempotentHint: true },
      },
      {
        name: "recent_events",
        title: "Recent events on my bills",
        description:
          "What happened to the bills on a workspace's lists (new actions, votes, versions, hearings) since a date, newest first. Up to 100 events and 30 days back. Advocate and up.",
        inputSchema: {
          type: "object",
          properties: {
            workspace: { type: "string", description: "A workspace name (its web address) from list_workspaces." },
            list_id: { type: "string", description: "Only this list's bills. Optional." },
            since: { type: "string", description: "A date such as 2027-02-01. Default 7 days ago; at most 30 days back." },
            limit: { type: "integer", minimum: 1, maximum: 100, description: "Up to 100. Default 100." },
          },
          required: ["workspace"],
          additionalProperties: false,
        },
        annotations: { readOnlyHint: true, openWorldHint: false, idempotentHint: true },
      },
    ];
    const byName = new Map<string, (typeof TOOLS)[number]>(TOOLS.map((tool) => [tool.name, tool]));
    const actual = SEVEN.map((s) => {
      const tool = byName.get(s.name)!;
      return {
        name: tool.name,
        title: tool.title,
        description: tool.description,
        inputSchema: tool.inputSchema,
        annotations: tool.annotations,
      };
    });
    expect(actual).toEqual(SEVEN);
  });
});

describe("free through the shared cache, paid as the user", () => {
  it("reads once for three identical free calls and counts the cache hits", async () => {
    const s = countingShared();
    const usage = kvUsage(memoryKV());
    for (let i = 0; i < 3; i++) {
      const r = await call(deps(free.id, { shared: s, usage }), "get_person", { person_id: personId });
      expect(r.isError, r.content[0]?.text).toBe(false);
    }
    expect(s.reads).toBe(1);
    expect((await usage.today()).freeFromCache).toBe(2);
  });

  it("never reads a paid call through the shared cache", async () => {
    const s = countingShared();
    const r = await call(deps(paid.id, { shared: s }), "get_person", { person_id: personId });
    expect(r.isError, r.content[0]?.text).toBe(false);
    expect(s.reads).toBe(0);
  });

  it("reads every free public tool once for two identical calls", async () => {
    // The directory's legislatures are a shared read of their own (the people page's key), so warm
    // that entry first and count each tool's own read.
    const cases: [string, Record<string, unknown>][] = [
      ["search_people", { query: "Ada", state: abbr }],
      ["get_person", { person_id: personId }],
      ["get_person_votes", { person_id: personId }],
      ["get_committee", { committee_id: committeeId }],
      ["get_hearings", { state: abbr }],
      ["get_dashboard", { scope: abbr }],
      ["get_trends", { scope: abbr, weeks: 2 }],
      ["get_district", { map: mapKey, district: "1" }],
      ["get_ai_answers", { subject: `bill_version:${core.versionId}` }],
    ];
    for (const [name, args] of cases) {
      const s = countingShared();
      await s(["directory-legislatures"], (client) => legislatures(client));
      s.reads = 0;
      for (let i = 0; i < 2; i++) {
        const r = await call(deps(free.id, { shared: s }), name, args);
        expect(r.isError, `${name}: ${r.content[0]?.text}`).toBe(false);
      }
      expect(s.reads, name).toBe(1);
    }
  });

  it("keys get_trends by scope, so two legislatures are two cache entries", async () => {
    const scope2 = `${String.fromCharCode(97 + (Number.parseInt(t.slice(0, 2), 16) % 26))}q`;
    const c = await admin();
    try {
      await c.query("delete from ml.dashboard_weeks where scope = $1", [scope2]);
      await c.query(
        `insert into ml.dashboard_weeks (scope, bill_type, week, introduced, enacted, acted, actions,
           introduced_count, enacted_count, acted_count, introduced_enacted, computed_at)
         values ($1, 'all', $2::date, array[]::uuid[], array[]::uuid[], array[]::uuid[], 9, 0, 0, 0, 0, now())`,
        [scope2, weekNow],
      );
    } finally {
      await c.end();
    }
    try {
      const s = countingShared();
      const d = deps(free.id, { shared: s });
      const first = await call(d, "get_trends", { scope: abbr, weeks: 2 });
      const second = await call(d, "get_trends", { scope: scope2, weeks: 2 });
      expect(first.isError, first.content[0]?.text).toBe(false);
      expect(second.isError, second.content[0]?.text).toBe(false);
      const two = second.structuredContent!.series as { week: string; actions: number }[];
      expect(two[1]!.week).toBe(weekNow);
      expect(two[1]!.actions).toBe(9);
      expect((first.structuredContent!.series as { actions: number }[])[1]!.actions).toBe(3);
      expect(s.reads).toBe(2);
    } finally {
      const cleanupClient = await admin();
      try {
        await cleanupClient.query("delete from ml.dashboard_weeks where scope = $1", [scope2]);
      } finally {
        await cleanupClient.end();
      }
    }
  });
});

describe("every new tool", () => {
  const ok = (r: Result) => {
    expect(r.isError, r.content[0]?.text).toBe(false);
    const body = r.structuredContent!;
    expect(typeof body.source).toBe("string");
    expect(body.source).not.toBe("mock");
    expect(typeof body.as_of).toBe("string");
    expect(body.cap).toBeDefined();
    expect(JSON.stringify(body)).not.toMatch(/"source":"mock"/);
    return body;
  };

  it("returns source and as_of, and keeps each cap", async () => {
    const d = deps(paid.id);
    const people = ok(await call(d, "search_people", { query: "Ada", state: abbr, limit: 500 }));
    expect(people.cap).toBe(25);
    expect((people.people as { person_id: string }[]).map((p) => p.person_id)).toContain(personId);
    expect((people.people as unknown[]).length).toBeLessThanOrEqual(25);

    // K-807: a name with no state reads the name index, same shape, sitting members first.
    const anywhere = ok(await call(d, "search_people", { query: `Ada Lovelace ${nameTag}` }));
    expect(anywhere.cap).toBe(25);
    expect((anywhere.people as { person_id: string; current: boolean }[])[0]).toMatchObject({ person_id: personId, current: true });

    const person = ok(await call(d, "get_person", { person_id: personId }));
    expect(person.bills_cap).toBe(25);
    expect(person.votes_cap).toBe(20);
    expect((person.bills as unknown[]).length).toBeLessThanOrEqual(25);
    expect((person.votes as unknown[]).length).toBeLessThanOrEqual(20);

    const votes = ok(await call(d, "get_person_votes", { person_id: personId, limit: 500 }));
    expect(votes.cap).toBe(100);
    expect((votes.votes as unknown[]).length).toBeLessThanOrEqual(100);

    const committee = ok(await call(d, "get_committee", { committee_id: committeeId }));
    expect(committee.hearings_cap).toBe(25);
    expect((committee.upcoming as unknown[]).length).toBeLessThanOrEqual(25);
    expect((committee.past as unknown[]).length).toBeLessThanOrEqual(25);

    const hearings = ok(await call(d, "get_hearings", { state: abbr, limit: 500 }));
    expect(hearings.cap).toBe(50);
    expect((hearings.hearings as unknown[]).length).toBeLessThanOrEqual(50);

    const dashboard = ok(await call(d, "get_dashboard", { scope: abbr }));
    expect((dashboard.panels as { name: string }[]).some((p) => p.name === "summary")).toBe(true);

    const trends = ok(await call(d, "get_trends", { scope: abbr, weeks: 500 }));
    expect(trends.cap).toBe(104);
    expect((trends.series as unknown[]).length).toBe(104);

    const district = ok(await call(d, "get_district", { map: mapKey, district: "1" }));
    expect(district.cap).toBe(1);
    expect((district.district as { code: string }).code).toBe("1");

    const answers = ok(await call(d, "get_ai_answers", { subject: `bill_version:${core.versionId}` }));
    expect(answers.cap).toBe(10);
    expect((answers.answers as unknown[]).length).toBeLessThanOrEqual(10);
  });

  it("prints positions as Aye and Nay, never Yes, No, or Yea", async () => {
    const d = deps(paid.id);
    const person = (await call(d, "get_person", { person_id: personId })).structuredContent!;
    const votes = (await call(d, "get_person_votes", { person_id: personId })).structuredContent!;
    for (const body of [person, votes]) {
      const text = JSON.stringify(body);
      expect(text).toContain('"Aye"');
      expect(text).toContain('"Nay"');
      expect(text).not.toMatch(/"Yes"|"No"|"Yea"/);
    }
  });

  it("pages the voting record with the cursor and never repeats a vote", async () => {
    const d = deps(paid.id);
    const first = (await call(d, "get_person_votes", { person_id: personId, limit: 1 })).structuredContent!;
    const firstVotes = first.votes as { vote_id: string; position: string }[];
    expect(firstVotes).toHaveLength(1);
    expect(first.cursor).toEqual(expect.any(String));
    expect(firstVotes[0]!.position).toBe("Nay");
    const second = (
      await call(d, "get_person_votes", { person_id: personId, limit: 1, cursor: first.cursor as string })
    ).structuredContent!;
    const secondVotes = second.votes as { vote_id: string; position: string }[];
    expect(secondVotes).toHaveLength(1);
    expect(secondVotes[0]!.vote_id).not.toBe(firstVotes[0]!.vote_id);
    expect(secondVotes[0]!.position).toBe("Aye");
  });

  it("lists upcoming and past hearings, and a committee's own", async () => {
    const d = deps(paid.id);
    const upcoming = (await call(d, "get_hearings", { state: abbr })).structuredContent!;
    expect((upcoming.hearings as { hearing_id: string }[]).map((h) => h.hearing_id)).toContain(hearingFuture);
    const yesterday = ymd(new Date(Date.now() - DAY));
    const tenDaysAgo = ymd(new Date(Date.now() - 10 * DAY));
    const past = (
      await call(d, "get_hearings", { state: abbr, from: tenDaysAgo, to: yesterday })
    ).structuredContent!;
    expect((past.hearings as { hearing_id: string }[]).map((h) => h.hearing_id)).toContain(hearingPast);
    const committee = (await call(d, "get_committee", { committee_id: committeeId })).structuredContent!;
    expect((committee.upcoming as { hearing_id: string }[]).map((h) => h.hearing_id)).toContain(hearingFuture);
    expect((committee.past as { hearing_id: string }[]).map((h) => h.hearing_id)).toContain(hearingPast);
  });

  it("reads a dashboard, its trends, and one district", async () => {
    const d = deps(paid.id);
    const dashboard = (await call(d, "get_dashboard", { scope: abbr, panel: "summary" })).structuredContent!;
    const panels = dashboard.panels as { name: string; panel: { figures: { measure: string }[] } | null }[];
    expect(panels).toHaveLength(1);
    expect(panels[0]!.name).toBe("summary");
    expect(panels[0]!.panel!.figures.map((f) => f.measure)).toContain("introduced");
    const trends = (await call(d, "get_trends", { scope: abbr, weeks: 2 })).structuredContent!;
    const series = trends.series as { week: string; actions: number }[];
    expect(series).toHaveLength(2);
    expect(series[1]!.week).toBe(weekNow);
    expect(series[1]!.actions).toBe(3);
    const district = (await call(d, "get_district", { map: mapKey, district: "1" })).structuredContent!;
    expect((district.district as { seats: number }).seats).toBe(1);
    expect((district.district as { figures: Record<string, { value: number }> }).figures.seats!.value).toBe(1);
  });
});

describe("saved AI answers", () => {
  it("returns only public done answers, for a free reader and for the private row's owner", async () => {
    for (const d of [deps(free.id), deps(paid.id)]) {
      const r = await call(d, "get_ai_answers", { subject: `bill_version:${core.versionId}` });
      expect(r.isError, r.content[0]?.text).toBe(false);
      expect(r.structuredContent!.source).toBe("https://example.test/hb1.pdf");
      expect(r.structuredContent!.url).toContain(`/text?version=${core.versionId}`);
      const answers = r.structuredContent!.answers as { model: string; body: string; compare_version_id: string | null }[];
      expect(answers.map((a) => a.model)).toEqual(["claude-test"]);
      expect(answers[0]!.body).toBe("public answer");
      expect(answers[0]!.compare_version_id).toBeNull();
      expect(JSON.stringify(answers)).not.toContain("device-test");
      expect(JSON.stringify(answers)).not.toContain("pending-test");
    }
  });

  it("never returns more than ten, newest first", async () => {
    const r = await call(deps(free.id), "get_ai_answers", { subject: `bill_version:${capVersionId}` });
    expect(r.isError, r.content[0]?.text).toBe(false);
    const answers = r.structuredContent!.answers as { model: string }[];
    expect(answers).toHaveLength(10);
    expect(answers[0]!.model).toBe("model-0");
  });

  it("says other subject kinds are not stored yet, and refuses an unknown kind", async () => {
    const person = await call(deps(free.id), "get_ai_answers", { subject: `person:${personId}` });
    expect(person.isError).toBe(true);
    expect(person.content[0]!.text).toContain("person");
    expect(person.content[0]!.text).toContain("not stored yet");
    const unknown = await call(deps(free.id), "get_ai_answers", { subject: "nonesuch:1" });
    expect(unknown.isError).toBe(true);
  });
});

describe("tool errors", () => {
  it("names an unknown id instead of throwing", async () => {
    const missing = "00000000-0000-4000-8000-000000000000";
    const d = deps(free.id);
    const person = await call(d, "get_person", { person_id: missing });
    expect(person.isError).toBe(true);
    expect(person.content[0]!.text).toBe("No person has that id.");
    const votes = await call(d, "get_person_votes", { person_id: missing });
    expect(votes.isError).toBe(true);
    expect(votes.content[0]!.text).toBe("No person has that id.");
    const committee = await call(d, "get_committee", { committee_id: missing });
    expect(committee.isError).toBe(true);
    expect(committee.content[0]!.text).toBe("No committee has that id.");
    const dashboard = await call(d, "get_dashboard", { scope: "zz" });
    expect(dashboard.isError).toBe(true);
    expect(dashboard.content[0]!.text).toBe("No dashboard has that scope.");
    const district = await call(d, "get_district", { map: mapKey, district: "999" });
    expect(district.isError).toBe(true);
    expect(district.content[0]!.text).toContain("No district");
    const answers = await call(d, "get_ai_answers", { subject: `bill_version:${missing}` });
    expect(answers.isError).toBe(true);
    expect(answers.content[0]!.text).toBe("No bill version has that id.");
  });

  it("turns a bad argument into a tool error, not an exception", async () => {
    const d = deps(free.id);
    const bad = [
      ["search_people", { query: "Ada", state: "waz" }],
      ["search_people", { query: "Ada", chamber: "both" }],
      ["get_hearings", { from: "not-a-date" }],
      ["get_hearings", { from: "2027-02-10", to: "2027-02-01" }],
      ["get_dashboard", { scope: "wa", type: "nope" }],
      ["get_dashboard", { scope: "W" }],
      ["get_trends", { scope: "wa", weeks: "many" }],
      ["get_district", { map: "BAD MAP", district: "1" }],
      ["get_person", { person_id: "not-an-id" }],
      ["get_ai_answers", { subject: "no-colon" }],
    ] as const;
    for (const [name, args] of bad) {
      const r = await call(d, name, args);
      expect(r.isError, `${name} ${JSON.stringify(args)}`).toBe(true);
    }
  });
});
