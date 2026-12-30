// The assistant's read tools (K-735, decision 0718), shared by the reader's-key turn loop and the
// on-device route. The data tools extend MCP `get_vote` with a bill lookup, run through the same ToolContext,
// tier rules, caps, row-level security and workspace helper. `query` is K-742's runQuery; `run_code`
// is not run here, it is sent to the reader's browser.
import { SHOW_CHART_TOOL } from "./chartBuild";
import { withPublic } from "@/lib/data/public";
import { storedLaw } from "@/lib/ai/server/topicLaw";
import { asPolicyTopic } from "@/lib/topics/law/compare";
import { TOPIC_LAW_TOOL, storedKey, topicLaw } from "./topicLaw";
import type { ClientBase } from "pg";
import { named, NO_PARTY, partyMajority, rollCallLabel } from "./votes";
import { billTag } from "@/lib/cache";
import { CHECKPOINT_TTL } from "./journal-server";
import { resolveCommittee, resolveHandles, resolveList, resolvePersonFilters } from "./resolve";
import { sponsorFallback } from "./widen";
import { coerceArgs, optionalIdKeys, renameArgs } from "./coerce";
import { widenEmptySearch } from "./widen";
import { asUser, type TxOptions } from "@/lib/db";
import type { KV } from "@/lib/mcp/kv";
import { freeSwitchTripped, type Usage } from "@/lib/mcp/usage";
import { userTier, type McpLimiter } from "@/lib/mcp/server";
import {
  DAILY_CAP,
  INSIGHT_TOOLS,
  LOOKUP_TOOLS,
  RULE_TOOLS,
  PLAN_NAMES,
  WORKSPACE_TOOLS,
  higher,
  isPaid,
  insightPlanError,
  planError,
  toolsFor,
  type Tier,
  type ToolName,
} from "@/lib/mcp/tiers";
import { TOOL_BY_NAME, ToolError, findCommittees, positionLabel, type SharedRead, type ToolContext, type ToolDef as McpToolDef } from "@/lib/mcp/tools";
import { QUERY_TOOL } from "@/lib/assistant/query/tool";
import { QueryError, runQuery, type QueryResult } from "@/lib/assistant/query";
import { buildProposal, proposalsAllowed, draftReportAllowed, DRAFT_REPORT_TOOLS, PROPOSAL_TOOLS } from "@/lib/assistant/proposals";
import type { ToolDef as ProviderToolDef } from "@/lib/ai/providers/tools";

export type AssistantToolDeps = {
  userId: string;
  tier: Tier;
  origin: string;
  shared: SharedRead;
  tx?: TxOptions;
  /** The KV namespace for the query tool's daily budget and the on-device query count. */
  kv: KV;
  usage: Usage;
  limiter: McpLimiter;
  /** The database health check for free calls. */
  dbBusy: () => Promise<boolean>;
  /** K-735: let a client guest read their own client's rows (scoped by bindWorkspace and RLS). */
  guestRead?: boolean;
  /** True when the user is a client guest: the offered tools are the workspace read tools only. */
  guest?: boolean;
  /** The turn's signal, so an aborted turn stops before another tool starts. */
  signal?: AbortSignal;
  /** A clock for tests. */
  now?: () => number;
  /** K-739: offer the proposal tools. The route sets this only for a paid account that is not a guest. */
  proposals?: boolean;
};

/**
 * The assistant's tier is the MCP `userTier`, so a guest does not borrow their workspace's paid
 * plan for caps, rate, or tools (decision 0718 section 5, decision 0157).
 */
export async function assistantTier(userId: string, options: TxOptions = {}): Promise<Tier> {
  return userTier(userId, options);
}

/** True when the user belongs to any live workspace as a client guest. */
export async function assistantGuest(userId: string, options: TxOptions = {}): Promise<boolean> {
  return asUser(
    userId,
    async (_db, client) => {
      const { rows } = await client.query<{ guest: boolean }>(
        `select exists(
           select 1 from app.memberships m join app.workspaces w on w.id = m.workspace_id
            where m.user_id = $1 and m.role = 'guest' and w.deleted_at is null
         ) as guest`,
        [userId],
      );
      return rows[0]?.guest ?? false;
    },
    { ...options, readOnly: true },
  );
}

export type AssistantAccess = { tier: Tier; guest: boolean };

/**
 * The tier and the guest flag from one read-only transaction and one query (K-741). The rules are
 * `assistantTier`'s (the best plan over live, non-guest memberships) and `assistantGuest`'s (any
 * live guest membership), so the answer matches those two calls without their second checkout.
 */
export async function assistantAccess(userId: string, options: TxOptions = {}): Promise<AssistantAccess> {
  return asUser(
    userId,
    async (_db, client) => {
      const { rows } = await client.query<{ plan: Tier; guest: boolean }>(
        `select w.plan, (m.role = 'guest') as guest
           from app.memberships m join app.workspaces w on w.id = m.workspace_id
          where m.user_id = $1 and w.deleted_at is null`,
        [userId],
      );
      let tier: Tier = "public";
      let guest = false;
      for (const row of rows) {
        if (row.guest) guest = true;
        else tier = higher(tier, row.plan);
      }
      return { tier, guest };
    },
    { ...options, readOnly: true },
  );
}

export type ToolRefusal = {
  ok: false;
  reason: "tier" | "rate" | "cap" | "free" | "budget" | "error" | "invalid" | "query";
  message: string;
};

export type ToolSuccess = { ok: true; value: unknown };

export type AssistantToolResult = ToolSuccess | ToolRefusal;

/** The on-device loop's smaller set (plan 3.1): the four precise lookups, the get tools, and query. */
export const ON_DEVICE_TOOLS: readonly ToolName[] = [
  "search_bills",
  "search_people",
  "find_bills",
  "count_bills",
  "compare_votes",
  "get_bill",
  "get_bill_text",
  "get_vote",
  "get_person",
  "get_person_votes",
  "get_committee",
  "get_hearings",
  "get_dashboard",
  "get_trends",
  "get_district",
  "get_ai_answers",
  "get_list",
  // Decision 0753: "Who is lobbying on HB 1960?" had no tool on device, so the model searched
  // people, and "What changed on my bills this week?" had no tool at all. The server fills in the
  // reader's workspace for recent_events (K-806).
  "find_lobbying",
  "recent_events",
];

/** Queries the on-device loop may send in one turn. */
export const ON_DEVICE_QUERY_LIMIT = 2;

const LOOKUP = new Set<string>([...LOOKUP_TOOLS, ...RULE_TOOLS]);

function rejectUnknownArguments(tool: McpToolDef, args: Record<string, unknown>): void {
  const properties = (tool.inputSchema.properties ?? {}) as Record<string, unknown>;
  const unknown = Object.keys(args).filter((key) => !(key in properties));
  if (!unknown.length) return;
  // COPY: Neon
  throw new ToolError(
    `Unknown argument${unknown.length === 1 ? "" : "s"}: ${unknown.join(", ")}. ${tool.name} accepts ${Object.keys(properties).join(", ")}.`,
  );
}

async function recordUsage(deps: AssistantToolDeps, tool: ToolName | null): Promise<void> {
  try {
    await deps.usage.record({ userId: deps.userId, tier: deps.tier, tool, cached: null });
  } catch (error) {
    console.warn("assistant: usage count not written", error);
  }
}

/** The tools a tier may call, plus the workspace read tools for a client guest (K-735). */
export function assistantToolsFor(tier: Tier, guest = false): readonly ToolName[] {
  const allowed = toolsFor(tier);
  return guest ? [...allowed, ...WORKSPACE_TOOLS] : allowed;
}

/** The per-minute and daily checks every tool call shares with the MCP server. */
async function account(deps: AssistantToolDeps): Promise<ToolRefusal | null> {
  if (deps.signal?.aborted) {
    // COPY: Neon
    return { ok: false, reason: "error", message: "This turn took too long, so the call was not made." };
  }
  const paid = isPaid(deps.tier);
  if (!(await deps.limiter.allow(paid ? "paid" : "free", deps.userId))) {
    // COPY: Neon
    return {
      ok: false,
      reason: "rate",
      message: `Too many Kestrel calls this minute (${paid ? 60 : 20} a minute on the ${PLAN_NAMES[deps.tier]} plan). Try again in a minute.`,
    };
  }
  if (!paid && (await freeSwitchTripped(deps.usage, deps.dbBusy))) {
    // COPY: Neon
    return {
      ok: false,
      reason: "free",
      message: "Kestrel's free calls are paused for now because of heavy use. Try again later; paid plans are not paused.",
    };
  }
  if ((await deps.usage.userCalls(deps.userId)) >= DAILY_CAP[deps.tier]) {
    return { ok: false, reason: "cap", message: planError("cap", deps.tier, deps.origin) };
  }
  return null;
}

function context(deps: AssistantToolDeps): ToolContext {
  return {
    userId: deps.userId,
    tier: deps.tier,
    origin: deps.origin,
    shared: deps.shared,
    tx: deps.tx,
    cached: null,
    guestRead: deps.guestRead,
  };
}

/** get_bill already validates the UUID and selects the newest 50 current roll calls
 * via votes_bill. Fetch just the requested names in one vote_casts_vote index lookup. */
async function billRollCalls(ctx: ToolContext, args: Record<string, unknown>) {
  const bill = await TOOL_BY_NAME.get("get_bill")!.run(ctx, { bill_id: args.bill_id });
  const calls = bill.roll_calls as { vote_id: string }[];
  const ids = calls.map(call => call.vote_id);
  const includeAye = args.include_aye === true;
  const read = async (client: ClientBase) => {
    const { rows: totals } = await client.query<{ vote_id: string; party: string | null; position: string; n: number }>(
      `select vote_id, party_at_vote as party, position, count(*)::int as n
         from core.vote_casts where vote_id = any($1::uuid[]) group by 1, 2, 3`,
      [ids],
    );
    // An Aye is named when asked for, or when its party mostly voted Nay: that member broke with it (K-1180).
    const counts = new Map<string, Map<string, Record<string, number>>>();
    for (const { vote_id, party, position, n } of totals) {
      const parties = counts.get(vote_id) ?? new Map<string, Record<string, number>>();
      const own = parties.get(party ?? NO_PARTY) ?? {};
      own[positionLabel(position)] = n;
      parties.set(party ?? NO_PARTY, own);
      counts.set(vote_id, parties);
    }
    const parties = [...counts].flatMap(([vote_id, by]) => [...by].map(([party, own]) => ({ vote_id, party, counts: own, majority: partyMajority(party, own) })));
    const against = parties.filter((p) => p.majority === "Nay" && p.counts.Aye);
    const { rows: casts } = await client.query<{ vote_id: string; name: string; party: string | null; district: string | null; position: "nay" | "aye" }>(
      `select c.vote_id, coalesce(p.full_name, c.name_raw) as name, c.party_at_vote as party, c.district_at_vote as district, c.position
         from core.vote_casts c left join core.people p on p.id = c.person_id
        where c.vote_id = any($1::uuid[])
          and (c.position = 'nay' or (c.position = 'aye' and ($2 or (c.vote_id, c.party_at_vote) in (select * from unnest($3::uuid[], $4::text[])))))
        order by coalesce(p.sort_name, c.name_raw)`,
      [ids, includeAye, against.map((p) => p.vote_id), against.map((p) => p.party)],
    );
    return { parties, casts };
  };
  const { parties, casts } = !ids.length ? { parties: [], casts: [] } : isPaid(ctx.tier)
    ? await asUser(ctx.userId, (_db, client) => read(client), { ...ctx.tx, readOnly: true })
    : await ctx.shared(["assistant", "bill_votes_by_party", includeAye, ...ids], read, { tags: [billTag(String(bill.bill_id))] });
  return {
    bill_id: bill.bill_id, identifier: bill.identifier, title: bill.short_title || bill.title, source: bill.source, as_of: bill.as_of,
    roll_calls: calls.map(call => {
      const own = parties.filter((p) => p.vote_id === call.vote_id);
      const cast = casts.filter((c) => c.vote_id === call.vote_id).map((c) => ({ ...c, position: positionLabel(c.position) }));
      const names = (position: string) => cast.filter((c) => c.position === position).map(named);
      const majority = new Map(own.map((p) => [p.party, p.majority]));
      return {
        ...call, label: rollCallLabel(call), source: `${ctx.origin}/votes/${call.vote_id}`,
        by_party: own.map(({ party, counts, majority }) => ({ party, counts, majority })),
        broke_with_party: cast.filter((c) => { const most = majority.get(c.party ?? NO_PARTY); return most && c.position !== most; }).map((c) => `${named(c)}: ${c.position}`),
        Nay: names("Nay"), ...(includeAye ? { Aye: names("Aye") } : {}),
      };
    }),
  };
}

/**
 * Run one MCP read tool, exactly as the MCP server does: its tier's tools, the per-minute limit,
 * the free switch, the daily cap, then the tool, with usage counted after. A refusal is a result
 * the model sees, never a thrown request.
 */
/** Postgres cancelled the statement at statement_timeout (SQLSTATE 57014). */
export function isStatementTimeout(error: unknown): boolean {
  const seen = new Set<unknown>();
  for (let e: unknown = error; e && typeof e === "object" && !seen.has(e); e = (e as { cause?: unknown }).cause) {
    seen.add(e);
    const { code, message } = e as { code?: unknown; message?: unknown };
    if (code === "57014" || (typeof message === "string" && /statement timeout/i.test(message))) return true;
  }
  return false;
}

/** A value that is only an argument's name, as a placeholder: "list_id", "<workspace>", "bill id". */
export function echoesName(key: string, value: string): boolean {
  const squash = (text: string) => text.toLowerCase().replace(/[^a-z]/g, "");
  const v = squash(value);
  return v.length > 0 && (v === squash(key) || ["listid", "workspace", "workspacename", "billid", "personid", "committeeid", "voteid", "sessionid", "listname"].includes(v));
}

export async function runReadTool(name: string, args: Record<string, unknown>, deps: AssistantToolDeps): Promise<AssistantToolResult> {
  const tool = TOOL_BY_NAME.get(name);
  if (!tool) return { ok: false, reason: "invalid", message: `Unknown tool: ${name}.` };
  if (!assistantToolsFor(deps.tier, deps.guest).includes(tool.name)) {
    return {
      ok: false,
      reason: "tier",
      message: (INSIGHT_TOOLS as readonly string[]).includes(tool.name)
        ? insightPlanError(deps.origin)
        : planError("tool", deps.tier, deps.origin),
    };
  }
  const refusal = await account(deps);
  if (refusal) return refusal;
  const ctx = context(deps);
  let value: unknown;
  let ignored: string[] = [];
  try {
    // A name or bill number in place of an id is looked up first (K-803).
    const runTool = (name: string, toolArgs: Record<string, unknown>) => TOOL_BY_NAME.get(name)!.run(ctx, toolArgs);
    const search = (name: string, searchArgs: Record<string, unknown>) =>
      name === "find_committees" ? findCommittees(ctx, searchArgs) : runTool(name, searchArgs);
    // K-828: a small model fills a slot with its own name ({"list_id": "list_id", "workspace":
    // "workspace"}); that is no value at all, so it is dropped before any lookup.
    args = Object.fromEntries(Object.entries(args).filter(([key, value]) => !(typeof value === "string" && echoesName(key, value))));
    // A list's name, or no list, is looked up with list_workspaces (K-806); a committee's name by name (K-807).
    const listed = await resolveList(tool.name, args, search);
    const named = listed.kind === "ok" ? await resolveCommittee(tool.name, listed.args, search) : listed;
    const resolved = named.kind === "ok" ? await resolveHandles(tool.name, named.args, search) : named;
    if (resolved.kind === "choose") {
      await recordUsage(deps, tool.name);
      return { ok: true, value: {
        choose: true,
        message: resolved.field === "list_id" && resolved.query === "your lists"
          ? `These are the reader's lists, with how many bills each holds. Answer from them, or call ${tool.name} with one list's workspace and list_id to read its bills.`
          : `More than one match for "${resolved.query}". Call ${tool.name} again with the ${resolved.field} of the right one, or ask the reader which one.`,
        candidates: resolved.candidates,
      } };
    }
    if (resolved.kind === "none") {
      await recordUsage(deps, tool.name);
      if (resolved.field === "committee_id") {
        return { ok: false, reason: "error", message: `Kestrel found no committee named "${resolved.query}". Try the committee's own name, such as Finance or Appropriations, with the state.` };
      }
      if (resolved.field === "list_id" || resolved.field === "workspace") {
        return { ok: false, reason: "error", message: `Kestrel found no list matching "${resolved.query}" in your workspaces. Call list_workspaces to see your lists.` };
      }
      return { ok: false, reason: "error", message: `Kestrel found nothing matching "${resolved.query}". ${resolved.field} must be the id a Kestrel tool returned, or a bill number or name Kestrel can find. Call ${resolved.field === "bill_id" ? "search_bills" : "search_people"} with other words, then use the id it returns.` };
    }
    // Common spellings become what the tool takes; an unreadable optional filter is dropped (K-804).
    const schema = tool.inputSchema as Parameters<typeof coerceArgs>[0];
    const people = await resolvePersonFilters(tool.name, resolved.args, search);
    const coerced = coerceArgs(schema, renameArgs(schema, people.args));
    args = coerced.args;
    ignored = [...people.ignored, ...coerced.ignored];
    if (LOOKUP.has(tool.name)) rejectUnknownArguments(tool, args);
    const once = (a: Record<string, unknown>) => name === "get_vote" && a.bill_id
      ? billRollCalls(ctx, a)
      : widenEmptySearch(tool.name, a, (b) => runTool(tool.name, b));
    // K-831: a read cancelled at the statement limit while the database is busy runs once more;
    // two harness answers failed on "could not read that record" from one such timeout.
    const run = async (a: Record<string, unknown>) => {
      try {
        return await once(a);
      } catch (error) {
        if (!isStatementTimeout(error)) throw error;
        return once(a);
      }
    };
    try {
      value = await run(args);
      // K-832: an empty bill search that names one legislator reads that legislator's bills.
      if (tool.name === "find_bills") {
        const bySponsor = await sponsorFallback(args, value, async (name) => {
          const found = (await resolvePersonFilters("find_bills", { sponsor: name }, search)).args.sponsor;
          return typeof found === "string" ? found : null;
        }, run);
        if (bySponsor) ({ value, args } = bySponsor);
      }
    } catch (error) {
      // K-818: a refusal of a call that carries optional ids (a version_id that is not on the bill)
      // runs once more without them, and the result says what was left out.
      // K-820: a real list_id with a workspace the model named ("user workspace") is refused; the
      // list is looked up without the workspace, so it runs in the list's own workspace.
      if (error instanceof ToolError && typeof args.workspace === "string" && typeof args.list_id === "string" && /workspace/i.test(error.message)) {
        const again = await resolveList(tool.name, { ...args, workspace: undefined }, search);
        if (again.kind !== "ok" || again.args.workspace === args.workspace) throw error;
        ignored.push(`workspace=${JSON.stringify(args.workspace)}`);
        args = again.args;
        value = await run(args);
      } else {
        const extra = error instanceof ToolError ? optionalIdKeys(schema, args) : [];
        if (!extra.length) throw error;
        ignored.push(...extra.map((k) => `${k}=${JSON.stringify(args[k])}`));
        args = Object.fromEntries(Object.entries(args).filter(([k]) => !extra.includes(k)));
        value = await run(args);
      }
    }
  } catch (error) {
    if (LOOKUP.has(tool.name)) await recordUsage(deps, tool.name);
    if (name === "get_vote" && error instanceof ToolError && !args.bill_id) {
      return { ok: false, reason: "error", message: "Use a vote_id from get_bill or call get_vote with the page bill_id. Otherwise call search_bills for the bill_id." };
    }
    if (error instanceof ToolError) return { ok: false, reason: "error", message: error.message };
    return { ok: false, reason: "error", message: "Kestrel could not read that record. Try again." };
  }
  await recordUsage(deps, tool.name);
  if (ignored.length && value && typeof value === "object" && !Array.isArray(value)) {
    value = { ...(value as Record<string, unknown>), ignored_arguments: `Kestrel could not use ${ignored.join(", ")}, so it ran without ${ignored.length === 1 ? "it" : "them"}.` };
  }
  return { ok: true, value };
}

/**
 * A run_code call counts against the same per-minute rate and daily cap as a read, though its code
 * runs in the reader's browser. Returns a refusal the model sees when the account is over a limit.
 */
export async function recordRunCode(deps: AssistantToolDeps): Promise<ToolRefusal | null> {
  const refusal = await account(deps);
  if (refusal) return refusal;
  await recordUsage(deps, null);
  return null;
}

/** Read what each state's law says on a topic, with the same caps as any other read (K-1071). */
export async function runTopicLaw(args: Record<string, unknown>, deps: AssistantToolDeps): Promise<AssistantToolResult> {
  const refusal = await account(deps);
  if (refusal) return refusal;
  const key = storedKey(args.topic);
  const stored = key ? await withPublic((c) => storedLaw(c, key)) : null;
  const value = topicLaw(args, deps.origin, stored && stored.states.length > 0 ? asPolicyTopic(stored) : null);
  if (typeof value === "string") return { ok: false, reason: "invalid", message: value };
  await recordUsage(deps, null);
  return { ok: true, value };
}

/** Run one `query` with the MCP caps and rate, then K-742's own budget and cost guard. */
export async function runQueryTool(args: Record<string, unknown>, deps: AssistantToolDeps): Promise<AssistantToolResult> {
  const refusal = await account(deps);
  if (refusal) return refusal;
  try {
    const value: QueryResult = await runQuery({ ...context(deps), kv: deps.kv }, args, {
      now: deps.now ?? Date.now,
    });
    await recordUsage(deps, null);
    return { ok: true, value };
  } catch (error) {
    if (error instanceof QueryError) {
      // A validation failure reads no database and counts nothing (decision 0713); one that passed
      // validation counts, even when the cost guard or a timeout refused it.
      if (error.kind !== "validation") await recordUsage(deps, null);
      const reason = error.kind === "validation" ? "invalid" : error.kind === "budget" ? "budget" : "query";
      return { ok: false, reason, message: error.message };
    }
    await recordUsage(deps, null);
    return { ok: false, reason: "error", message: "The query could not run. Narrow the filters or try again." };
  }
}

/**
 * Issue a turn id for the on-device loop (K-735). The browser used to pick it, so a new id reset
 * the two-query count; the server now issues it and the tool route accepts only its own ids.
 */
export async function startOnDeviceTurn(deps: AssistantToolDeps): Promise<string> {
  const turn = crypto.randomUUID().replace(/-/g, "");
  await deps.kv.put(`assistant:tool:turn:${deps.userId}:${turn}`, "1", { expirationTtl: CHECKPOINT_TTL });
  return turn;
}

/** True when this server issued `turn` to this user and it has not expired. */
export async function onDeviceTurnValid(deps: AssistantToolDeps, turn: string): Promise<boolean> {
  return (await deps.kv.get(`assistant:tool:turn:${deps.userId}:${turn}`)) === "1";
}

/** One turn's per-user query count for the on-device loop: at most two queries a turn. */
export async function onDeviceQueryCount(deps: AssistantToolDeps, turn: string): Promise<number> {
  const n = Number(await deps.kv.get(`assistant:tool:queries:${deps.userId}:${turn}`));
  return Number.isFinite(n) && n > 0 ? n : 0;
}

/** Count one on-device query, with a short life so a turn's id cannot be reused forever. */
export async function recordOnDeviceQuery(deps: AssistantToolDeps, turn: string): Promise<number> {
  const key = `assistant:tool:queries:${deps.userId}:${turn}`;
  const n = (await onDeviceQueryCount(deps, turn)) + 1;
  await deps.kv.put(key, String(n), { expirationTtl: CHECKPOINT_TTL });
  return n;
}

/** Run one tool for the on-device route: the subset only, and query at most twice a turn. */
export async function runOnDeviceTool(
  name: string,
  args: Record<string, unknown>,
  deps: AssistantToolDeps,
  turn: string,
): Promise<AssistantToolResult> {
  if (name === "query") {
    if ((await onDeviceQueryCount(deps, turn)) >= ON_DEVICE_QUERY_LIMIT) {
      // COPY: Neon
      return {
        ok: false,
        reason: "cap",
        message: `The on-device model may run ${ON_DEVICE_QUERY_LIMIT} queries a turn. Use your own key for a larger question.`,
      };
    }
    // The per-turn cap counts attempts, not only successful queries, so a model cannot probe the
    // budget for free. The query tool's own daily budget still counts only valid queries.
    await recordOnDeviceQuery(deps, turn);
    return runQueryTool(args, deps);
  }
  if (name === "propose_add_to_list" && deps.proposals && proposalsAllowed(deps.tier, deps.guest)) {
    const refusal = await account(deps);
    if (refusal) return refusal;
    const card = await buildProposal(name, args, deps);
    await recordUsage(deps, null);
    return card.ok ? { ok: true, value: card } : { ok: false, reason: "error", message: card.message };
  }
  if (!(ON_DEVICE_TOOLS as readonly string[]).includes(name)) {
    // COPY: Neon
    return { ok: false, reason: "invalid", message: `The on-device model cannot call ${name}.` };
  }
  return runReadTool(name, args, deps);
}

/**
 * The tool definitions the reader's-key loop offers, and the on-device loop's smaller set. Proposal
 * tools (K-739) are only for a paid, non-guest reader in the keyed loop; K-740's draft and report
 * proposals are only for Team and Firm. Only the list card is available on device. MCP has no proposals.
 */
export function toolDefsFor(tier: Tier, onDevice = false, guest = false, proposals = false): ProviderToolDef[] {
  const allowed = onDevice ? ON_DEVICE_TOOLS : assistantToolsFor(tier, guest);
  const tools: ProviderToolDef[] = TOOLS_FOR(allowed).map((tool) => tool.name === "get_vote" ? {
    name: tool.name,
    description: "Use bill_id for the newest 50 roll calls with counts by party, who broke with their party, and Nay names (include_aye=true for Aye names), or vote_id for one full roll call.",
    inputSchema: {
      type: "object",
      properties: {
        vote_id: { type: "string" },
        bill_id: { type: "string", description: "A bill_id, or the bill number with its state, such as \"WA HB 1960\"." },
        include_aye: { type: "boolean" },
      },
      additionalProperties: false,
    },
  } : ({
    name: tool.name,
    description: tool.description,
    inputSchema: withHandleHints(tool.inputSchema),
  }));
  tools.push({ name: QUERY_TOOL.name, description: QUERY_TOOL.description, inputSchema: QUERY_TOOL.inputSchema });
  if (onDevice && proposals && proposalsAllowed(tier, guest)) {
    tools.push(...PROPOSAL_TOOLS.filter(tool => tool.name === "propose_add_to_list"));
  }
  if (!onDevice) tools.push(RUN_CODE_TOOL, SHOW_CHART_TOOL, TOPIC_LAW_TOOL);
  if (!onDevice && proposals && proposalsAllowed(tier, guest)) tools.push(...PROPOSAL_TOOLS);
  if (!onDevice && proposals && draftReportAllowed(tier, guest)) tools.push(...DRAFT_REPORT_TOOLS);
  return tools;
}

/**
 * Say in each id argument that a plain bill number or name works too (K-803): the runner resolves
 * it with search before the lookup, so a model never needs a search call just to get an id.
 */
function withHandleHints(schema: McpToolDef["inputSchema"]): McpToolDef["inputSchema"] {
  const properties = (schema.properties ?? {}) as Record<string, { description?: string }>;
  const hint: Record<string, string> = {
    bill_id: "A bill_id, or the bill number with its state, such as \"WA HB 1960\".",
    person_id: "A person_id, or the legislator's name, such as \"Chris Corry\".",
  };
  if (!Object.keys(hint).some((k) => k in properties)) return schema;
  const next = { ...properties };
  for (const [k, d] of Object.entries(hint)) if (k in next) next[k] = { ...next[k], description: d };
  return { ...schema, properties: next };
}

/** The TOOLS entries a tier or the on-device subset may call, in TOOLS order. */
function TOOLS_FOR(allowed: readonly string[]) {
  const names = new Set(allowed);
  return [...TOOL_BY_NAME.values()].filter((tool) => names.has(tool.name));
}

// COPY: Neon
export const RUN_CODE_TOOL: ProviderToolDef = {
  name: "run_code",
  description:
    "Run a short JavaScript function over rows a result handle (r1, r2, ...) holds, in the reader's browser: join, filter, rank, or compute rates. " +
    "It has no network, no page, no storage, and 2 seconds of CPU; `handles` is your input and you must return a JSON value. " +
    "Use it only on handles from earlier tool results.",
  inputSchema: {
    type: "object",
    properties: {
      code: { type: "string", description: "A function body that reads `handles` and returns a JSON value." },
      handles: {
        type: "array",
        items: { type: "string" },
        description: "The result handles the code reads, such as r1 and r2.",
      },
    },
    required: ["code"],
    additionalProperties: false,
  },
};
