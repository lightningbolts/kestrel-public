// K-732 Done when: the two workspace insight tools and the MCP prompts. The tools read Team and
// Firm workspaces only, through bindWorkspace, and refuse a guest and an Advocate workspace. Every
// result carries source and as_of. Prompts list and get from the hand-written handler, advertise
// the prompts capability, reuse SUBJECT_RULES and the subject task texts by reference, validate
// their arguments, and count against the same daily caps as tool calls. The existing tools'
// tools/list entries are unchanged.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { sharedRead } from "@/lib/cache";
import { SUBJECT_RULES, SUBJECT_TASKS } from "@/lib/ai/subjects/presets";
import { PANELS } from "@/lib/data/insights";
import { addClient } from "@/lib/data/members";
import { inWorkspace } from "@/lib/db";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { PROMPTS } from "@/lib/mcp/prompts";
import { callTool, handleMessage, userTier, type McpDeps } from "@/lib/mcp/server";
import {
  ALL_TOOLS,
  BILL_TOOLS,
  DAILY_CAP,
  INSIGHT_TOOLS,
  pricingUrl,
  type Tier,
} from "@/lib/mcp/tiers";
import { kvUsage, type Usage } from "@/lib/mcp/usage";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";
import mainToolsList from "./fixtures/k732-main-tools-list.json";

const t = tag();
const ORIGIN = "https://kestrel.test";
let core: Core;
type U = { id: string; email: string };
let free: U;
let advocate: U;
let team: U;
let firm: U;
let guest: U;
let teamSlug: string;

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

type Rpc = { result?: Record<string, unknown>; error?: { code: number; message: string } };
async function message(d: McpDeps, method: string, params?: Record<string, unknown>): Promise<Rpc> {
  const res = await handleMessage(d, { jsonrpc: "2.0", id: 1, method, params });
  return (await res!.json()) as Rpc;
}

async function toolNames(d: McpDeps): Promise<string[]> {
  const body = await message(d, "tools/list");
  return ((body.result as { tools: { name: string }[] }).tools ?? []).map((x) => x.name);
}

type ToolEntry = {
  name: string;
  title: string;
  description: string;
  inputSchema: Record<string, unknown>;
  annotations: Record<string, unknown>;
};
type MainToolsList = Record<Tier, ToolEntry[]>;
const MAIN_TOOLS = mainToolsList as MainToolsList;

async function toolEntries(d: McpDeps): Promise<ToolEntry[]> {
  const body = await message(d, "tools/list");
  return (body.result as { tools: ToolEntry[] }).tools ?? [];
}

/** Today's date in the workspace's zone, as the trend tool computes its cutoff. */
function laDay(offset = 0): string {
  const today = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Los_Angeles",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
  const d = new Date(`${today}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + offset);
  return d.toISOString().slice(0, 10);
}

async function promptNames(d: McpDeps): Promise<string[]> {
  const body = await message(d, "prompts/list");
  return ((body.result as { prompts: { name: string }[] }).prompts ?? []).map((x) => x.name);
}

async function setPlan(slug: string, plan: Tier) {
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = $1 where slug = $2", [plan, slug]);
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  [free, advocate, team, firm, guest] = (await Promise.all(
    ["Fay", "Abe", "Tam", "Flo", "Gus"].map((n) => makeUser(t, n)),
  )) as [U, U, U, U, U];
  await makeWorkspace(free.id, `fay-${t}`, "Fay free");
  await makeWorkspace(advocate.id, `abe-${t}`, "Abe personal");
  teamSlug = `tam-${t}`;
  const teamWs = await makeWorkspace(team.id, teamSlug, "Tam team");
  await makeWorkspace(firm.id, `flo-${t}`, "Flo firm");
  await setPlan(`abe-${t}`, "advocate");
  await setPlan(teamSlug, "team");
  await setPlan(`flo-${t}`, "firm");
  const guestClient = await inWorkspace(team.id, teamSlug, (tx) => addClient(tx, `Guest client ${t}`));
  await addMember(guest.id, teamWs, "guest", guestClient);

  const c = await admin();
  try {
    await c.query(
      `insert into app.ws_pipeline (workspace_id, client_id, stage, position, bill_count, moved_this_week,
         refreshed_at, bill_ids, moved_bill_ids)
       values ($1, null, 'in_committee', 'support', 1, 0, now(), array[$2]::uuid[], array[]::uuid[])`,
      [teamWs, core.bills[0]!.id],
    );
    await c.query(
      `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
       values ($1, null, 'stale', $2::jsonb, $3::jsonb, '2026-12-09T12:00:00Z'),
              ($1, null, 'pipeline', '[]'::jsonb, '[]'::jsonb, '2026-12-10T12:00:00Z'),
              ($1, null, 'sponsors', $4::jsonb, '[]'::jsonb, '2026-12-09T12:00:00Z')`,
      [
        teamWs,
        JSON.stringify([
          {
            bill_id: core.bills[0]!.id,
            identifier: "HB 1",
            title: "Concerning tenant protections",
            position: "support",
            stage: "passed_origin",
            last_action_on: "2027-02-20",
            days: 21,
          },
        ]),
        JSON.stringify([{ adapter: "test_adapter", as_of: "2026-12-09T11:00:00Z" }]),
        // 51 rows, so the row cap leaves one out and the panel says it is truncated.
        JSON.stringify(
          Array.from({ length: 51 }, (_, i) => ({
            bill_id: core.bills[0]!.id,
            identifier: `S ${i}`,
            abbr: "wa",
            position: `p${i}`,
            minority_only: false,
          })),
        ),
      ],
    );
    await c.query(
      `insert into app.ws_pipeline_daily (workspace_id, client_id, day, stage, position, bill_count, bill_ids, computed_at)
       values ($1, null, (now() at time zone 'America/Los_Angeles')::date, 'in_committee', 'support', 1, array[$2]::uuid[], now()),
              ($1, null, (now() at time zone 'America/Los_Angeles')::date - 1, 'in_committee', 'support', 1, array[$2]::uuid[], now()),
              ($1, null, (now() at time zone 'America/Los_Angeles')::date, 'in_committee', 'oppose', 1, array[$2]::uuid[], now()),
              ($1, null, (now() at time zone 'America/Los_Angeles')::date - 30, 'in_committee', 'oppose', 1, array[$2]::uuid[], now())`,
      [teamWs, core.bills[0]!.id],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

describe("the tool list and its tiers", () => {
  it("lists the free tools and no insight tool for free users", async () => {
    expect(await toolNames(deps(free.id))).toEqual([...BILL_TOOLS]);
    for (const name of INSIGHT_TOOLS) expect(BILL_TOOLS).not.toContain(name);
  });

  it("lists the insight tools for every paid tier, in TOOLS order", async () => {
    for (const u of [advocate, team, firm]) {
      const names = await toolNames(deps(u.id));
      expect(names).toEqual([...ALL_TOOLS]);
      for (const name of INSIGHT_TOOLS) expect(names).toContain(name);
    }
  });

  it("keeps every existing tool's tools/list entry exactly as origin/main has it", async () => {
    const users: Record<Tier, U> = { public: free, advocate, team, firm };
    for (const tier of ["public", "advocate", "team", "firm"] as Tier[]) {
      const entries = await toolEntries(deps(users[tier].id));
      // New tools may be added; every entry main had must be exactly the same, in the same order.
      // Filter by name from the fixture, not by this task's own additions, so a later task's tool
      // (K-734's lookups, for example) is left out instead of failing this pin.
      const mainNames = new Set(MAIN_TOOLS[tier].map((entry) => entry.name));
      expect(entries.filter((entry) => mainNames.has(entry.name)), tier).toEqual(MAIN_TOOLS[tier]);
    }
  });

  it("refuses a free user's insight tools with the Team upgrade error", async () => {
    for (const name of INSIGHT_TOOLS) {
      const r = await call(deps(free.id), name, { workspace: teamSlug });
      expect(r.isError).toBe(true);
      expect(r.content[0]!.text).toContain("Team");
      expect(r.content[0]!.text).toContain(pricingUrl(ORIGIN));
    }
  });

  it("refuses an Advocate workspace and names Team", async () => {
    for (const name of INSIGHT_TOOLS) {
      const r = await call(deps(advocate.id), name, { workspace: `abe-${t}` });
      expect(r.isError).toBe(true);
      expect(r.content[0]!.text).toContain("Team");
      expect(r.content[0]!.text).toContain(pricingUrl(ORIGIN));
    }
  });

  it("refuses a client guest, exactly as the other workspace tools do", async () => {
    const d = deps(guest.id, { tierOf: async () => "team" });
    for (const name of INSIGHT_TOOLS) {
      const r = await call(d, name, { workspace: teamSlug });
      expect(r.isError).toBe(true);
      expect(r.content[0]!.text).toMatch(/guests/);
    }
  });

  it("refuses a workspace the caller is not a member of", async () => {
    const r = await call(deps(team.id), "get_workspace_insights", { workspace: `flo-${t}` });
    expect(r.isError).toBe(true);
    expect(r.content[0]!.text).toMatch(/not a member/);
  });
});

describe("workspace insights", () => {
  it("returns one panel with its rows, sources, and its own as_of", async () => {
    const r = await call(deps(team.id), "get_workspace_insights", { workspace: teamSlug, panel: "stale" });
    expect(r.isError, r.content[0]?.text).toBe(false);
    const body = r.structuredContent!;
    expect(body.source).toBe(`${ORIGIN}/w/${teamSlug}/insights`);
    // The pipeline panel was computed a day later; a stale read must not claim its newer time.
    expect(body.as_of).toBe("2026-12-09T12:00:00.000Z");
    expect(body.workspace).toBe(teamSlug);
    expect(body.workspace_name).toBe("Tam team");
    expect(body.workspace_url).toBe(`${ORIGIN}/w/${teamSlug}`);
    expect(body.cap).toBe(50);
    expect(body.bill_count).toBe(1);
    const panels = body.panels as {
      name: string;
      meta: { sources: { adapter: string }[]; computed_at: string };
      rows: { bill_id: string }[];
      total: number;
      truncated: boolean;
    }[];
    expect(panels).toHaveLength(1);
    expect(panels[0]!.name).toBe("stale");
    expect(panels[0]!.rows.map((row) => row.bill_id)).toEqual([core.bills[0]!.id]);
    expect(panels[0]!.total).toBe(1);
    expect(panels[0]!.truncated).toBe(false);
    expect(panels[0]!.meta.sources[0]!.adapter).toBe("test_adapter");
    expect(panels[0]!.meta.computed_at).toBe("2026-12-09T12:00:00.000Z");
  });

  it("returns every panel when no panel is named", async () => {
    const r = await call(deps(team.id), "get_workspace_insights", { workspace: teamSlug });
    expect(r.isError, r.content[0]?.text).toBe(false);
    const panels = r.structuredContent!.panels as { name: string }[];
    expect(panels.map((p) => p.name)).toEqual([...PANELS]);
  });

  it("caps each panel's rows, saying how many it held and that it truncated them", async () => {
    const r = await call(deps(team.id), "get_workspace_insights", { workspace: teamSlug, panel: "sponsors" });
    expect(r.isError, r.content[0]?.text).toBe(false);
    const panel = (r.structuredContent!.panels as {
      rows: unknown[];
      total: number;
      truncated: boolean;
    }[])[0]!;
    expect(panel.rows).toHaveLength(50);
    expect(panel.total).toBe(51);
    expect(panel.truncated).toBe(true);
  });

  it("returns a trend for one side, capped at 120 days", async () => {
    const r = await call(deps(team.id), "get_workspace_trends", { workspace: teamSlug, side: "support", days: 500 });
    expect(r.isError, r.content[0]?.text).toBe(false);
    const body = r.structuredContent!;
    expect(body.source).toBe(`${ORIGIN}/w/${teamSlug}/insights`);
    expect(body.workspace).toBe(teamSlug);
    expect(body.workspace_name).toBe("Tam team");
    expect(body.workspace_url).toBe(`${ORIGIN}/w/${teamSlug}`);
    expect(body.cap).toBe(120);
    expect(body.side).toBe("support");
    expect(body.days).toBeLessThanOrEqual(120);
    expect(body.bill_count_120d).toBe(1);
    const series = body.series as { day: string; total: number; counts: { committee: number } }[];
    expect(series).toHaveLength(2);
    expect(series[0]!.total).toBe(1);
    expect(series[0]!.counts.committee).toBe(1);
  });

  it("returns calendar days, not the last N days that happen to have data", async () => {
    const all = await call(deps(team.id), "get_workspace_trends", { workspace: teamSlug, side: "oppose", days: 120 });
    expect(all.isError, all.content[0]?.text).toBe(false);
    const allDays = (all.structuredContent!.series as { day: string }[]).map((d) => d.day);
    // The seeded oppose rows are today and 30 days ago.
    expect(allDays).toContain(laDay(-30));

    const week = await call(deps(team.id), "get_workspace_trends", { workspace: teamSlug, side: "oppose", days: 7 });
    expect(week.isError, week.content[0]?.text).toBe(false);
    const days = (week.structuredContent!.series as { day: string }[]).map((d) => d.day);
    // 30 days ago has data, but it is not in this week: the old slice(-7) would have returned it.
    expect(days).toEqual([laDay()]);
    expect(week.structuredContent!.days).toBe(1);
  });

  it("refuses a panel and a side it does not know", async () => {
    const panel = await call(deps(team.id), "get_workspace_insights", { workspace: teamSlug, panel: "nope" });
    expect(panel.isError).toBe(true);
    const side = await call(deps(team.id), "get_workspace_trends", { workspace: teamSlug, side: "maybe" });
    expect(side.isError).toBe(true);
  });
});

describe("prompts", () => {
  const THREE = ["brief_legislator", "explain_roll_call", "explain_dashboard"];

  it("lists the three public prompts for free and Advocate, and all four for Team and Firm", async () => {
    expect(await promptNames(deps(free.id))).toEqual(THREE);
    expect(await promptNames(deps(advocate.id))).toEqual(THREE);
    for (const u of [team, firm]) {
      expect(await promptNames(deps(u.id))).toEqual([...THREE, "weekly_client_update"]);
    }
    const body = await message(deps(free.id), "prompts/list");
    const prompts = body.result!.prompts as {
      name: string;
      title: string;
      description: string;
      arguments: { name: string; required?: boolean }[];
    }[];
    expect(prompts[0]!.title).toBe("Brief me on a legislator");
    expect(prompts[0]!.arguments).toEqual([{ name: "person_id", description: expect.any(String), required: true }]);
    expect(prompts[2]!.arguments.map((a) => a.name)).toEqual(["scope"]);
  });

  it("advertises the prompts capability in initialize", async () => {
    const body = await message(deps(free.id), "initialize", { protocolVersion: "2025-06-18" });
    expect(body.result!.capabilities).toEqual({
      tools: { listChanged: false },
      prompts: { listChanged: false },
    });
  });

  it("builds every prompt from the subject rules and task text, and names its tools", async () => {
    const person = "0190a1b2-c3d4-7e5f-8a9b-000000000001";
    const vote = "0190a1b2-c3d4-7e5f-8a9b-000000000002";
    const cases: [string, Record<string, string>, string[]][] = [
      ["brief_legislator", { person_id: person }, ["get_person", person]],
      ["explain_roll_call", { vote_id: vote }, ["get_vote", vote]],
      ["explain_dashboard", { scope: "wa" }, ["get_dashboard", "wa", "get_trends"]],
      ["weekly_client_update", { workspace: teamSlug }, ["get_workspace_insights", teamSlug, "get_workspace_trends"]],
    ];
    for (const [name, args, wants] of cases) {
      const body = await message(deps(team.id), "prompts/get", { name, arguments: args });
      expect(body.error, name).toBeUndefined();
      const text = (body.result!.messages as { content: { text: string } }[])[0]!.content.text;
      expect(text).toContain(SUBJECT_RULES);
      expect(text).toContain(SUBJECT_TASKS[
        name === "brief_legislator"
          ? "person_profile"
          : name === "explain_roll_call"
            ? "vote_explain"
            : name === "explain_dashboard"
              ? "dashboard_overview"
              : "ws_brief"
      ].instruction);
      for (const want of wants) expect(text).toContain(want);
      expect(text).toContain("Aye and Nay");
    }
  });

  it("reads the prompt descriptions from PROMPTS", async () => {
    const body = await message(deps(team.id), "prompts/get", { name: "explain_dashboard", arguments: { scope: "wa" } });
    expect(body.result!.description).toBe(PROMPTS.find((p) => p.name === "explain_dashboard")!.description);
  });

  it("refuses the weekly update below Team, naming Team", async () => {
    for (const u of [free, advocate]) {
      const body = await message(deps(u.id), "prompts/get", {
        name: "weekly_client_update",
        arguments: { workspace: teamSlug },
      });
      expect(body.error?.code).toBe(-32000);
      expect(body.error?.message).toContain("Team");
      expect(body.error?.message).toContain(pricingUrl(ORIGIN));
    }
  });

  it("returns an application error when the per-minute limit blocks a prompt", async () => {
    const body = await message(
      deps(team.id, { limiter: { allow: async () => false } }),
      "prompts/get",
      { name: "brief_legislator", arguments: { person_id: "0190a1b2-c3d4-7e5f-8a9b-000000000001" } },
    );
    expect(body.error?.code).toBe(-32000);
    expect(body.error?.message).toMatch(/Too many Kestrel calls this minute/);
  });

  it("refuses missing and badly formed arguments", async () => {
    const bad: [string, Record<string, unknown>][] = [
      ["brief_legislator", {}],
      ["brief_legislator", { person_id: "not-an-id" }],
      ["explain_roll_call", { vote_id: 7 }],
      ["explain_dashboard", { scope: "waz" }],
      ["weekly_client_update", { workspace: "BAD SLUG" }],
      ["weekly_client_update", { workspace: teamSlug, list_id: "not-an-id" }],
      ["nonesuch", {}],
    ];
    for (const [name, args] of bad) {
      const body = await message(deps(team.id), "prompts/get", { name, arguments: args });
      expect(body.error?.code, `${name} ${JSON.stringify(args)}`).toBe(-32602);
    }
    const noName = await message(deps(team.id), "prompts/get", {});
    expect(noName.error?.code).toBe(-32602);
  });

  it("counts a prompt against the tier's daily cap and the same daily total", async () => {
    const usage = kvUsage(memoryKV());
    const d = deps(team.id, { usage, limiter: { allow: async () => true } });
    await message(d, "prompts/get", { name: "brief_legislator", arguments: { person_id: "0190a1b2-c3d4-7e5f-8a9b-000000000001" } });
    expect((await usage.today()).byTier.team).toBe(1);
    expect(await usage.userCalls(team.id)).toBe(1);

    for (let i = 0; i < DAILY_CAP.team; i++) {
      await usage.record({ userId: team.id, tier: "team", tool: "get_bill", cached: null });
    }
    const capped = await message(d, "prompts/get", {
      name: "brief_legislator",
      arguments: { person_id: "0190a1b2-c3d4-7e5f-8a9b-000000000001" },
    });
    expect(capped.error?.code).toBe(-32000);
    expect(capped.error?.message).toContain(String(DAILY_CAP.team.toLocaleString("en-US")));
  });

  it("lets a free prompt through the free limiter and counts it as a free call", async () => {
    const usage: Usage = kvUsage(memoryKV());
    const body = await message(
      deps(free.id, { usage, limiter: memoryMcpLimiter(() => 1_000) }),
      "prompts/get",
      { name: "explain_dashboard", arguments: { scope: "wa" } },
    );
    expect(body.error).toBeUndefined();
    expect((await usage.today()).freeCalls).toBe(1);
  });
});
