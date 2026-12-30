// K-735 routes against the local database. Both routes need a session (401 without one). A turn is
// one generation, refused with 429 over AI_DAILY_LIMIT, while a tool call over the MCP cap or the
// per-minute rate is refused; a turn over the cap keeps going with a refusal to the model. A
// client guest's turn reads only their client's rows, two users share one pooled connection without
// seeing each other's rows, an injected instruction in a result changes no tool call, the key
// sentinel appears nowhere, a resume is bound to its generation and user, and MCP's tools/list is
// byte-identical.
import { randomUUID } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import type { Client } from "pg";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { addClient } from "@/lib/data/members";
import { addBills, createList } from "@/lib/data/lists";
import { inWorkspace } from "@/lib/db";
import { sharedRead } from "@/lib/cache";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { callTool, handleMessage, type McpDeps } from "@/lib/mcp/server";
import { DAILY_CAP, type Tier } from "@/lib/mcp/tiers";
import { dayOf, kvUsage } from "@/lib/mcp/usage";
import { assistantTier, runReadTool, type AssistantToolDeps } from "@/lib/assistant/tools";
import { resumeStateHash, TURN_MS, type ResumeState } from "@/lib/assistant/turn";
import { admin, addMember, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";
import { chunked } from "./ai-fixtures";
import mainToolsList from "./fixtures/k734-main-tools-list.json";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const { POST: turnPost } = await import("@/app/api/assistant/turn/route");
const { POST: toolPost } = await import("@/app/api/assistant/tool/route");
const { mcpRuntime } = await import("@/lib/mcp/oauth");

const t = tag();
const ORIGIN = "https://kestrel.test";
const SENTINEL = `sk-SENTINEL-${t}-do-not-log`;
let core: Core;
type U = { id: string; email: string };
let ann: U;
let ben: U;
let cal: U;
let db: Client;
let slug: string;
let clientA: string;
let clientB: string;
let listA: string;
let listB: string;
let guestA: U;
let guestB: U;

type StubOutcome = { toolCalls?: { id: string; name: string; args: Record<string, unknown> }[]; text?: string };

function sseFor(provider: string, outcome: StubOutcome): string {
  const events: string[] = [];
  if (provider === "anthropic") {
    events.push(JSON.stringify({ type: "message_start", message: { model: "claude-x", usage: { input_tokens: 1 } } }));
    if (outcome.toolCalls) {
      outcome.toolCalls.forEach((call, i) => {
        events.push(JSON.stringify({ type: "content_block_start", index: i, content_block: { type: "tool_use", id: call.id, name: call.name } }));
        events.push(JSON.stringify({ type: "content_block_delta", index: i, delta: { type: "input_json_delta", partial_json: JSON.stringify(call.args) } }));
        events.push(JSON.stringify({ type: "content_block_stop", index: i }));
      });
      events.push(JSON.stringify({ type: "message_delta", delta: { stop_reason: "tool_use" }, usage: { output_tokens: 2 } }));
    } else {
      events.push(JSON.stringify({ type: "content_block_start", index: 0, content_block: { type: "text" } }));
      events.push(JSON.stringify({ type: "content_block_delta", index: 0, delta: { type: "text_delta", text: outcome.text ?? "" } }));
      events.push(JSON.stringify({ type: "content_block_stop", index: 0 }));
      events.push(JSON.stringify({ type: "message_delta", delta: { stop_reason: "end_turn" }, usage: { output_tokens: 2 } }));
    }
  } else if (provider === "gemini") {
    const parts = outcome.toolCalls
      ? outcome.toolCalls.map((call) => ({ functionCall: { name: call.name, args: call.args } }))
      : [{ text: outcome.text ?? "" }];
    events.push(JSON.stringify({ modelVersion: "gemini-x", candidates: [{ content: { parts }, finishReason: "STOP" }], usageMetadata: { promptTokenCount: 1, candidatesTokenCount: 2 } }));
  } else {
    if (outcome.toolCalls) {
      events.push(JSON.stringify({
        model: "gpt-x",
        choices: [{ delta: { tool_calls: outcome.toolCalls.map((call, index) => ({ index, id: call.id, type: "function", function: { name: call.name, arguments: JSON.stringify(call.args) } })) } }],
      }));
      events.push(JSON.stringify({ choices: [{ delta: {}, finish_reason: "tool_calls" }] }));
    } else {
      events.push(JSON.stringify({ model: "gpt-x", choices: [{ delta: { content: outcome.text ?? "" } }] }));
      events.push(JSON.stringify({ choices: [{ delta: {}, finish_reason: "stop" }] }));
    }
    events.push(JSON.stringify({ choices: [], usage: { prompt_tokens: 1, completion_tokens: 2 } }), "[DONE]");
  }
  return events.map((event) => (event === "[DONE]" ? "data: [DONE]\n\n" : `data: ${event}\n\n`)).join("");
}

/** A fetch that answers each provider call from a script and records every request body. */
function providerFetch(provider: string, outcomes: StubOutcome[]): typeof fetch & { calls: { url: string; body: Record<string, unknown> }[] } {
  const calls: { url: string; body: Record<string, unknown> }[] = [];
  const f = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), body: JSON.parse(String(init?.body ?? "{}")) });
    const outcome = outcomes.shift() ?? { text: "The record does not say." };
    return new Response(chunked(sseFor(provider, outcome), 9), {
      status: 200,
      headers: { "content-type": "text/event-stream" },
    });
  }) as typeof fetch & { calls: { url: string; body: Record<string, unknown> }[] };
  f.calls = calls;
  return f;
}

type Event = { event: string; data: Record<string, unknown> };
async function read(res: Response): Promise<{ status: number; events: Event[]; raw: string }> {
  const raw = await res.text();
  if (!(res.headers.get("content-type") ?? "").startsWith("text/event-stream")) {
    return { status: res.status, events: [{ event: "json", data: JSON.parse(raw) }], raw };
  }
  const events = raw
    .split("\n\n")
    .filter(Boolean)
    .map((block) => ({
      event: /^event: (.*)$/m.exec(block)?.[1] ?? "message",
      data: JSON.parse(/^data: (.*)$/m.exec(block)?.[1] ?? "{}"),
    }));
  return { status: res.status, events, raw };
}

function turnRequest(body: Record<string, unknown>, key: string | null = "sk-test-key-0001"): Request {
  return new Request("http://localhost/api/assistant/turn", {
    method: "POST",
    headers: { "content-type": "application/json", ...(key ? { "x-ai-key": key } : {}) },
    body: JSON.stringify(body),
  });
}

function toolRequest(body: Record<string, unknown>): Request {
  return new Request("http://localhost/api/assistant/tool", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

const ask = (provider: string, model: string, over: Record<string, unknown> = {}) => ({
  provider,
  model,
  messages: [{ role: "user", text: "What moved?" }],
  ...over,
});

function toolDeps(userId: string, over: Partial<AssistantToolDeps> = {}): AssistantToolDeps {
  const kv = memoryKV();
  return {
    userId,
    tier: "team",
    origin: ORIGIN,
    shared: sharedRead,
    kv,
    usage: kvUsage(kv),
    limiter: memoryMcpLimiter(),
    dbBusy: async () => false,
    guestRead: true,
    ...over,
  };
}

function mcpDeps(userId: string, tier: Tier): McpDeps {
  return {
    userId,
    origin: ORIGIN,
    limiter: memoryMcpLimiter(),
    usage: kvUsage(memoryKV()),
    dbBusy: async () => false,
    shared: sharedRead,
    tierOf: async () => tier,
  };
}

/** Write the server's one-use pause record for a hand-built resume state. */
async function rememberResume(userId: string, value: unknown): Promise<void> {
  const state = value as ResumeState;
  const { env } = await mcpRuntime();
  const record = {
    userId,
    steps: state.steps,
    pendingId: state.pending.id,
    stateHash: await resumeStateHash(state.messages, state.handles, state.pending),
  };
  await env.MCP_USAGE.put(`assistant:resume:${state.generationId}`, JSON.stringify(record), { expirationTtl: 180 });
}

/** Issue an on-device turn id the way the browser does. */
async function startTurn(): Promise<string> {
  const res = await toolPost(toolRequest({ start: true }));
  return ((await res.json()) as { turn: string }).turn;
}

async function setPlan(name: string, plan: Tier): Promise<void> {
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = $1 where slug = $2", [plan, name]);
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  const users = (await Promise.all(["Ann", "Ben", "Cal", "Gia", "Gus"].map((n) => makeUser(t, n)))) as U[];
  [ann, ben, cal, guestA, guestB] = [users[0]!, users[1]!, users[2]!, users[3]!, users[4]!];
  db = await admin();
  slug = `firm-${t}`;
  const ws = await makeWorkspace(ann.id, slug, "Assistant firm");
  await setPlan(slug, "team");
  await inWorkspace(ann.id, slug, async (tx) => {
    clientA = await addClient(tx, "Tenants Union");
    clientB = await addClient(tx, "Water District");
    listA = await createList(tx, "Tenants bills", clientA);
    listB = await createList(tx, "Water bills", clientB);
    await addBills(tx, listA, core.jurisdictionId, "HB 1");
    await addBills(tx, listB, core.jurisdictionId, "HB 2");
  });
  await addMember(guestA.id, ws, "guest", clientA);
  await addMember(guestB.id, ws, "guest", clientB);
});

afterAll(async () => {
  await db.query("delete from app.ai_generations where user_id = any($1::uuid[])", [[ann.id, ben.id, cal.id, guestA.id, guestB.id]]);
  await db.end();
  await cleanup(t);
});

afterEach(() => {
  session.userId = null;
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("a session is required", () => {
  it("answers 401 without one on both routes", async () => {
    session.userId = null;
    expect((await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5")))).status).toBe(401);
    expect((await toolPost(toolRequest({ name: "find_bills", args: {}, turn: "t1" }))).status).toBe(401);
  });
});

describe("POST /api/assistant/turn", () => {
  it("runs a two-tool turn for each of the four provider formats", async () => {
    const bill = core.bills[0]!.id;
    const cases = [
      ["anthropic", "claude-haiku-5-5"],
      ["openai", "gpt-5-mini"],
      ["gemini", "gemini-3.5-flash-lite"],
      ["openrouter", "meta-llama/llama-3.3-70b-instruct:free"],
    ] as const;
    session.userId = ben.id;
    for (const [provider, model] of cases) {
      const f = providerFetch(provider, [
        { toolCalls: [{ id: "c1", name: "search_bills", args: { query: "HB" } }, { id: "c2", name: "get_bill", args: { bill_id: bill } }] },
        { text: "HB 1 is the tenant bill." },
      ]);
      vi.stubGlobal("fetch", f);
      const res = await read(await turnPost(turnRequest(ask(provider, model))));
      expect(res.status, provider).toBe(200);
      expect(res.events.filter((e) => e.event === "tool").map((e) => e.data.name), provider).toEqual(["search_bills", "get_bill"]);
      const done = res.events.find((e) => e.event === "done")!;
      expect(done.data.answer, provider).toBe("HB 1 is the tenant bill.");
      expect(f.calls.length, provider).toBe(2);
    }
  });

  it("answers 429 over AI_DAILY_LIMIT and writes a limited log row", async () => {
    session.userId = cal.id;
    vi.stubEnv("AI_DAILY_LIMIT", "0");
    const res = await read(await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5"))));
    expect(res.status).toBe(429);
    expect(res.events[0]!.data).toEqual({ error: "limit_reached" });
    const { rows } = await db.query("select status, error_kind from app.ai_generations where user_id = $1 and task = 'assistant_turn'", [cal.id]);
    expect(rows).toContainEqual({ status: "limited", error_kind: "limit_reached" });
  });

  it("keeps going when a tool call is over the MCP daily cap, with a refusal to the model", async () => {
    session.userId = ben.id;
    const { env } = await mcpRuntime();
    const key = `mcp:user:${dayOf(Date.now())}:${ben.id}`;
    await env.MCP_USAGE.put(key, String(DAILY_CAP.team));
    try {
      const f = providerFetch("anthropic", [
        { toolCalls: [{ id: "c1", name: "search_bills", args: { query: "HB" } }] },
        { text: "The records do not say." },
      ]);
      vi.stubGlobal("fetch", f);
      const res = await read(await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5"))));
      expect(res.status).toBe(200);
      const tool = res.events.find((e) => e.event === "tool")!;
      expect(tool.data.ok).toBe(false);
      expect(String(tool.data.message)).toMatch(/used today's/);
      expect(res.events.at(-1)!.event).toBe("done");
      // The second provider call saw the refusal as a fenced tool result.
      const sent = JSON.stringify(f.calls[1]!.body);
      expect(sent).toMatch(/used today's/);
      expect(sent).toContain('untrusted=\\"true\\"');
    } finally {
      await env.MCP_USAGE.delete(key);
    }
  });

  it("keeps a client guest to their own client's rows", async () => {
    session.userId = guestA.id;
    const f = providerFetch("anthropic", [
      {
        toolCalls: [
          { id: "c1", name: "get_list", args: { workspace: slug, list_id: listA } },
          { id: "c2", name: "get_list", args: { workspace: slug, list_id: listB } },
        ],
      },
      { text: "One list." },
    ]);
    vi.stubGlobal("fetch", f);
    const res = await read(await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5"))));
    expect(res.status).toBe(200);
    const tools = res.events.filter((e) => e.event === "tool");
    expect(tools[0]!.data.ok).toBe(true);
    expect(tools[1]!.data.ok).toBe(false);
    expect(res.raw).not.toContain("Water bills");
  });

  it("leaves no trace of the key in a response, a log line, or a stored row", async () => {
    session.userId = ann.id;
    const lines: string[] = [];
    const spies = (["log", "error", "warn", "info", "debug"] as const).map((method) =>
      vi.spyOn(console, method).mockImplementation((...args: unknown[]) => {
        lines.push(args.map((a) => (a instanceof Error ? `${a.message} ${a.stack}` : typeof a === "string" ? a : JSON.stringify(a))).join(" "));
      }),
    );
    try {
      vi.stubGlobal("fetch", (async () =>
        new Response(JSON.stringify({ error: { message: `Incorrect API key provided: ${SENTINEL}` } }), { status: 401 })) as typeof fetch);
      const refused = await read(await turnPost(turnRequest(ask("openai", "gpt-5-mini"), SENTINEL)));
      expect(refused.events.at(-1)).toEqual({ event: "error", data: { kind: "key_rejected" } });
      expect(refused.raw).not.toContain(SENTINEL);

      vi.stubGlobal("fetch", providerFetch("anthropic", [
        { toolCalls: [{ id: "c1", name: "search_bills", args: { query: "HB" } }] },
        { text: "HB 1." },
      ]));
      const worked = await read(await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5"), SENTINEL)));
      expect(worked.events.at(-1)!.event).toBe("done");

      for (const res of [refused.raw, worked.raw]) expect(res).not.toContain(SENTINEL);
      expect(lines.join("\n")).not.toContain(SENTINEL);
      const { rows } = await db.query<{ t: string }>(
        "select coalesce(string_agg(g::text, ' '), '') as t from app.ai_generations g where g.user_id = $1",
        [ann.id],
      );
      expect(rows[0]!.t).not.toContain(SENTINEL);
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });

  it("keeps the key out of a run_code pause and its resume", async () => {
    session.userId = ann.id;
    const lines: string[] = [];
    const spies = (["log", "error", "warn", "info", "debug"] as const).map((method) =>
      vi.spyOn(console, method).mockImplementation((...args: unknown[]) => {
        lines.push(args.map((a) => (a instanceof Error ? `${a.message} ${a.stack}` : typeof a === "string" ? a : JSON.stringify(a))).join(" "));
      }),
    );
    try {
      vi.stubGlobal("fetch", providerFetch("anthropic", [
        { toolCalls: [{ id: "c1", name: "run_code", args: { code: "return 1", handles: [] } }] },
        { text: "The code returned 1." },
      ]));
      const first = await read(await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5"), SENTINEL)));
      const paused = first.events.find((e) => e.event === "resume");
      if (!paused) throw new Error("no resume");
      expect(first.events.map((e) => e.event)).toContain("code");
      const second = await read(await turnPost(turnRequest(
        ask("anthropic", "claude-haiku-5-5", { resume: paused.data.state, code_result: { ok: true, value: 1 } }),
        SENTINEL,
      )));
      expect(second.events.at(-1)!.event).toBe("done");
      for (const raw of [first.raw, second.raw]) expect(raw).not.toContain(SENTINEL);
      expect(lines.join("\n")).not.toContain(SENTINEL);
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });

  it("refuses a resume for another user, another generation, or one that is too large", async () => {
    const row = await db.query<{ id: string }>(
      `insert into app.ai_generations (user_id, provider, model, task, status, error_kind)
       values ($1, 'anthropic', 'claude-x', 'assistant_turn', 'failed', 'interrupted') returning id`,
      [ann.id],
    );
    const state = {
      v: 1,
      generationId: row.rows[0]!.id,
      steps: 2,
      elapsedMs: 0,
      messages: [{ role: "user", text: "q" }],
      handles: [],
      pending: { id: "c2", name: "run_code", args: { code: "return 1", handles: [] } },
    };
    session.userId = ben.id;
    const otherUser = await read(await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5", { resume: state, code_result: {} }))));
    expect(otherUser.status).toBe(404);

    session.userId = ann.id;
    const otherGeneration = await read(await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5", {
      resume: { ...state, generationId: randomUUID() },
      code_result: {},
    }))));
    expect(otherGeneration.status).toBe(404);

    const huge = {
      ...state,
      handles: [{ id: "r1", tool: "search_bills", rows: [{ text: "x".repeat(9 * 1024 * 1024) }], meta: null, rowCount: 1 }],
    };
    const tooLarge = await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5", { resume: huge, code_result: {} })));
    expect(tooLarge.status).toBe(413);
  });

  it("carries a resumed turn's time limit instead of resetting it", async () => {
    session.userId = ann.id;
    const row = await db.query<{ id: string }>(
      `insert into app.ai_generations (user_id, provider, model, task, status, error_kind, created_at)
       values ($1, 'anthropic', 'claude-x', 'assistant_turn', 'failed', 'interrupted', now() - make_interval(secs => $2))
       returning id`,
      // Past the turn clock (900 s since K-844), so the resumed turn has no time left.
      [ann.id, TURN_MS / 1000 + 20],
    );
    const state = {
      v: 1,
      generationId: row.rows[0]!.id,
      steps: 2,
      elapsedMs: 1,
      messages: [{ role: "user", text: "q" }],
      handles: [],
      pending: { id: "c2", name: "run_code", args: { code: "return 1", handles: [] } },
    };
    await rememberResume(ann.id, state);
    const f = providerFetch("anthropic", []);
    vi.stubGlobal("fetch", f);
    const res = await read(await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5", { resume: state, code_result: {} }))));
    expect(res.status).toBe(200);
    expect(res.events.at(-1)!.event).toBe("done");
    expect(res.events.at(-1)!.data.stopped).toBe("time");
    expect(f.calls).toHaveLength(0);
  });

  it("refuses to resume a turn that failed with a provider error", async () => {
    session.userId = ann.id;
    const row = await db.query<{ id: string }>(
      `insert into app.ai_generations (user_id, provider, model, task, status, error_kind)
       values ($1, 'anthropic', 'claude-x', 'assistant_turn', 'failed', 'provider_error') returning id`,
      [ann.id],
    );
    const state = {
      v: 1,
      generationId: row.rows[0]!.id,
      steps: 2,
      elapsedMs: 1,
      messages: [{ role: "user", text: "q" }],
      handles: [],
      pending: { id: "c2", name: "run_code", args: { code: "return 1", handles: [] } },
    };
    await rememberResume(ann.id, state);
    const res = await read(await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5", { resume: state, code_result: {} }))));
    expect(res.status).toBe(404);
  });

  it("refuses a code result over 256 KB", async () => {
    session.userId = ann.id;
    const row = await db.query<{ id: string }>(
      `insert into app.ai_generations (user_id, provider, model, task, status, error_kind)
       values ($1, 'anthropic', 'claude-x', 'assistant_turn', 'failed', 'interrupted') returning id`,
      [ann.id],
    );
    const state = {
      v: 1,
      generationId: row.rows[0]!.id,
      steps: 2,
      elapsedMs: 1,
      messages: [{ role: "user", text: "q" }],
      handles: [],
      pending: { id: "c2", name: "run_code", args: { code: "return 1", handles: [] } },
    };
    const res = await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5", {
      resume: state,
      code_result: { text: "x".repeat(257 * 1024) },
    })));
    expect(res.status).toBe(413);
  });

  it("records a settled turn's time, tokens, and model", async () => {
    session.userId = ben.id;
    vi.stubGlobal("fetch", providerFetch("anthropic", [{ text: "HB 1." }]));
    const res = await read(await turnPost(turnRequest(ask("anthropic", "claude-haiku-5-5"))));
    expect(res.status).toBe(200);
    const { rows } = await db.query<{ msTotal: number | null; inputTokens: number | null; outputTokens: number | null; model: string }>(
      `select ms_total as "msTotal", input_tokens as "inputTokens", output_tokens as "outputTokens", model
         from app.ai_generations where user_id = $1 and task = 'assistant_turn' and status = 'done'
        order by created_at desc limit 1`,
      [ben.id],
    );
    expect(rows[0]).toMatchObject({ inputTokens: 1, outputTokens: 2, model: "claude-x" });
    expect(rows[0]!.msTotal).not.toBeNull();
  });
});

describe("POST /api/assistant/tool", () => {
  it("issues a turn id on the server and refuses one it did not issue", async () => {
    session.userId = ben.id;
    const turn = await startTurn();
    expect(turn).toMatch(/^[0-9a-f]{32}$/);
    const ok = await toolPost(toolRequest({ name: "get_bill", args: { bill_id: core.bills[0]!.id }, turn }));
    expect(ok.status).toBe(200);
    const forged = await toolPost(toolRequest({ name: "get_bill", args: { bill_id: core.bills[0]!.id }, turn: "t1" }));
    expect(forged.status).toBe(400);
  });

  it("runs one read tool and returns its trimmed result", async () => {
    session.userId = ben.id;
    const turn = await startTurn();
    const res = await toolPost(toolRequest({ name: "get_bill", args: { bill_id: core.bills[0]!.id }, turn }));
    expect(res.status).toBe(200);
    const body = (await res.json()) as { result: Record<string, unknown> };
    expect(body.result.identifier).toBe("HB 1");
  });

  it("answers 429 over the MCP daily cap", async () => {
    session.userId = cal.id;
    const turn = await startTurn();
    const { env } = await mcpRuntime();
    const key = `mcp:user:${dayOf(Date.now())}:${cal.id}`;
    await env.MCP_USAGE.put(key, String(DAILY_CAP.public));
    const res = await toolPost(toolRequest({ name: "get_bill", args: { bill_id: core.bills[0]!.id }, turn }));
    expect(res.status).toBe(429);
    expect(((await res.json()) as { error: string }).error).toBe("cap");
    await env.MCP_USAGE.delete(key);
  });

  it("answers 429 over the per-minute rate", async () => {
    session.userId = cal.id;
    const turn = await startTurn();
    let last: Response | null = null;
    for (let i = 0; i <= 20; i += 1) {
      last = await toolPost(toolRequest({ name: "get_bill", args: { bill_id: core.bills[0]!.id }, turn }));
    }
    expect(last!.status).toBe(429);
    expect(((await last!.json()) as { error: string }).error).toBe("rate");
  });

  it("allows at most two queries a turn", async () => {
    session.userId = ben.id;
    const turn = await startTurn();
    const first = await toolPost(toolRequest({ name: "query", args: {}, turn }));
    const second = await toolPost(toolRequest({ name: "query", args: {}, turn }));
    const third = await toolPost(toolRequest({ name: "query", args: {}, turn }));
    expect(first.status).toBe(200);
    expect(second.status).toBe(200);
    expect(third.status).toBe(429);
    expect(((await third.json()) as { error: string }).error).toBe("cap");
  });
});

describe("workspace isolation on one pooled connection", () => {
  it("gives each guest only their own client's list, even on the same connection", async () => {
    const client = await webClient();
    try {
      const depsA = toolDeps(guestA.id, { tier: await assistantTier(guestA.id), guest: true, tx: { client } });
      const depsB = toolDeps(guestB.id, { tier: await assistantTier(guestB.id), guest: true, tx: { client } });
      expect(await runReadTool("get_list", { workspace: slug, list_id: listA }, depsA)).toMatchObject({ ok: true });
      expect(await runReadTool("get_list", { workspace: slug, list_id: listB }, depsA)).toMatchObject({ ok: false });
      expect(await runReadTool("get_list", { workspace: slug, list_id: listB }, depsB)).toMatchObject({ ok: true });
      expect(await runReadTool("get_list", { workspace: slug, list_id: listA }, depsB)).toMatchObject({ ok: false });
    } finally {
      await client.end();
    }
  });
});

describe("MCP output is unchanged", () => {
  type Entry = { name: string; title: string; description: string; inputSchema: Record<string, unknown>; annotations: Record<string, unknown> };
  const MAIN = mainToolsList as Record<Tier, Entry[]>;
  const RECORDING = process.env.K735_RECORD === "1";
  const RESULTS = (() => {
    try {
      return JSON.parse(readFileSync(new URL("./fixtures/k735-main-tool-results.json", import.meta.url), "utf8")) as Record<
        string,
        Record<string, string>
      >;
    } catch (error) {
      if (RECORDING) return {};
      throw error;
    }
  })();

  const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;
  const TIME = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})/g;
  const TAG = new RegExp(t, "g");

  /** A result with the run's ids and times replaced, so it compares across test runs. */
  function stable(value: unknown): unknown {
    if (typeof value === "string") return value.replace(UUID, "<uuid>").replace(TIME, "<time>").replace(TAG, "<tag>");
    if (Array.isArray(value)) return value.map(stable);
    if (value && typeof value === "object") {
      const out: Record<string, unknown> = {};
      for (const [key, inner] of Object.entries(value)) out[key] = stable(inner);
      return out;
    }
    return value;
  }

  /** Fixture arguments for every tool main had, small enough to keep a stable result. */
  function argsFor(name: string): Record<string, unknown> {
    switch (name) {
      case "search_bills": return { query: "zzzzzz" };
      case "get_bill": return { bill_id: core.bills[0]!.id };
      case "get_bill_text": return { bill_id: core.bills[0]!.id, version_id: core.versionId };
      case "get_vote": return { vote_id: core.voteId };
      case "search_people": return { query: "zzzzzz" };
      case "get_person": return { person_id: randomUUID() };
      case "get_person_votes": return { person_id: randomUUID() };
      case "get_committee": return { committee_id: randomUUID() };
      case "get_hearings": return { state: "wa", from: "1990-01-01", to: "1990-01-02" };
      case "get_dashboard": return { scope: "wa", panel: "summary" };
      case "get_trends": return { scope: "wa", weeks: 1 };
      case "get_district": return { map: "wa-lower", district: "1" };
      case "get_ai_answers": return { subject: `bill_version:${core.versionId}` };
      case "list_workspaces": return {};
      case "get_list": return { workspace: slug, list_id: listA };
      case "recent_events": return { workspace: slug, list_id: listA };
      case "get_workspace_insights": return { workspace: slug, panel: "pipeline" };
      case "get_workspace_trends": return { workspace: slug, days: 1 };
      case "find_bills": return { states: [core.abbr] };
      case "count_bills": return { group_by: "state", states: [core.abbr] };
      case "compare_votes": return { person_id: randomUUID(), session: randomUUID() };
      case "find_lobbying": return { client: `no-such-client-${t}` };
      default: return {};
    }
  }

  async function entries(tier: Tier): Promise<Entry[]> {
    const res = await handleMessage(mcpDeps(ann.id, tier), { jsonrpc: "2.0", id: 1, method: "tools/list" });
    return ((await res!.json()) as { result: { tools: Entry[] } }).result.tools;
  }

  async function callThroughMcp(tier: Tier, name: string): Promise<unknown> {
    const res = await handleMessage(mcpDeps(ann.id, tier), {
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: { name, arguments: argsFor(name) },
    });
    return (await res!.json()) as unknown;
  }

  it("keeps every tool main had byte-identical", async () => {
    for (const tier of ["public", "advocate", "team", "firm"] as Tier[]) {
      const list = await entries(tier);
      expect(list.slice(0, MAIN[tier].length), tier).toEqual(MAIN[tier]);
      expect(JSON.stringify(list.slice(0, MAIN[tier].length)), tier).toBe(JSON.stringify(MAIN[tier]));
    }
  });

  // Recorded from main's unchanged MCP tool code; only ids and clocks are normalized, so a change
  // to any tool's result shape, order, or text fails here.
  it("returns main's result for every tool on every tier", async () => {
    const recorded: Record<string, Record<string, string>> = RECORDING ? {} : RESULTS;
    for (const tier of ["public", "advocate", "team", "firm"] as Tier[]) {
      for (const tool of MAIN[tier]) {
        const body = await callThroughMcp(tier, tool.name);
        const json = JSON.stringify(stable(body));
        if (RECORDING) {
          recorded[tier] ??= {};
          recorded[tier][tool.name] = json;
        } else {
          expect(json, `${tier}/${tool.name}`).toBe(RESULTS[tier]?.[tool.name]);
        }
      }
    }
    if (RECORDING) {
      writeFileSync(new URL("./fixtures/k735-main-tool-results.json", import.meta.url), `${JSON.stringify(recorded, null, 2)}\n`);
    }
  });

  it("returns the same result through the MCP path and the assistant's tool runner", async () => {
    const d = mcpDeps(ann.id, "team");
    const mcp = (await callTool(d, "get_bill", { bill_id: core.bills[0]!.id })) as { structuredContent: unknown };
    const assistant = await runReadTool("get_bill", { bill_id: core.bills[0]!.id }, toolDeps(ann.id, { tier: "team" }));
    expect(assistant).toEqual({ ok: true, value: mcp.structuredContent });
  });

  it("still refuses a client guest on get_list through MCP", async () => {
    const res = await handleMessage(mcpDeps(guestA.id, "team"), {
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: { name: "get_list", arguments: { workspace: slug, list_id: listA } },
    });
    const body = (await res!.json()) as { result: { isError: boolean; content: { text: string }[] } };
    expect(body.result.isError).toBe(true);
    expect(body.result.content[0]!.text).toMatch(/Client guests cannot read a workspace/);
  });
});
