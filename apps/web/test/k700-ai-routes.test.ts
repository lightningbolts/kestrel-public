// K-700 routes against the local database, with every provider call answered by a recorded fixture
// (rule 14). The shared cache: one provider call per answer, a stored answer for everyone after it,
// and one call when two requests race. Rule 18: a session and a daily limit. The key: never logged,
// stored, or echoed. On-device answers: their owner's alone.
import type { Client } from "pg";
import { createHash } from "node:crypto";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { asUser } from "@/lib/db";
import { admin, cleanup, makeCore, makeUser, tag, webClient, type Core } from "./fixtures";
import { fakeFetch } from "./ai-fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const { POST: generatePost } = await import("@/app/api/ai/generate/route");
const { POST: privatePost } = await import("@/app/api/ai/private/route");
const { GET: usageGet } = await import("@/app/api/ai/usage/route");
const { POST: testKeyPost } = await import("@/app/api/ai/test-key/route");
const { GET: outputsGet } = await import("@/app/api/ai/outputs/route");

const t = tag();
let core: Core;
let ann: string;
let ben: string;
let cal: string;
let db: Client;

const TEXT = "Sec. 1. A fee of $2,500 is due from each applicant.";
const SENTINEL = `sk-SENTINEL-${t}-do-not-log`;

const preset = (over: Record<string, string> = {}) => ({
  task: "summary",
  audience: "public",
  length: "one_sentence",
  format: "paragraph",
  language: "en",
  ...over,
});

function generateRequest(body: Record<string, unknown>, key: string | null = "sk-test-key-0001"): Request {
  return new Request("http://localhost/api/ai/generate", {
    method: "POST",
    headers: { "content-type": "application/json", ...(key ? { "x-ai-key": key } : {}) },
    body: JSON.stringify(body),
  });
}

type Event = { event: string; data: Record<string, unknown> };

/** A response's server-sent events, or its JSON as one "json" event. */
async function read(res: Response): Promise<{ status: number; events: Event[]; raw: string }> {
  const raw = await res.text();
  if (!(res.headers.get("content-type") ?? "").startsWith("text/event-stream")) {
    return { status: res.status, events: [{ event: "json", data: JSON.parse(raw) }], raw };
  }
  const events = raw
    .split("\n\n")
    .filter(Boolean)
    .map((block) => {
      const event = /^event: (.*)$/m.exec(block)?.[1] ?? "message";
      const data = JSON.parse(/^data: (.*)$/m.exec(block)?.[1] ?? "{}");
      return { event, data };
    });
  return { status: res.status, events, raw };
}

async function rowsAsText(): Promise<string> {
  const { rows } = await db.query<{ t: string }>(
    `select coalesce(string_agg(o::text, ' '), '') ||
            coalesce((select string_agg(g::text, ' ') from app.ai_generations g where g.user_id = any($2::uuid[])), '') as t
       from app.ai_outputs o where o.bill_id = $1`,
    [core.bills[0]!.id, [ann, ben, cal]],
  );
  return rows[0]!.t;
}

beforeAll(async () => {
  core = await makeCore(t);
  ann = (await makeUser(t, "Ann")).id;
  ben = (await makeUser(t, "Ben")).id;
  cal = (await makeUser(t, "Cal")).id;
  db = await admin();
  const sha = createHash("sha256").update(TEXT).digest("hex");
  await db.query(
    `update core.bill_versions set text_object_key = 'k700/test.txt', text_sha256 = decode($2, 'hex') where id = $1`,
    [core.versionId, sha],
  );
  await db.query(
    `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
     values ($1, 1, 'Sec. 1.', $2, 0, $3)`,
    [core.versionId, TEXT, TEXT.length],
  );
});

afterAll(async () => {
  await db.query("delete from app.ai_generations where user_id = any($1::uuid[])", [[ann, ben, cal]]);
  await db.query("delete from app.ai_outputs where bill_id = $1", [core.bills[0]!.id]);
  await db.end();
  await cleanup(t);
});

beforeEach(() => {
  session.userId = ann;
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("POST /api/ai/generate", () => {
  it("calls the provider once, then serves the stored answer, even with no key", async () => {
    const f = fakeFetch({ file: "anthropic-stream.sse" });
    vi.stubGlobal("fetch", f);
    const body = { version: core.versionId, ...preset(), provider: "anthropic", model: "claude-haiku-5-5" };

    const first = await read(await generatePost(generateRequest(body)));
    expect(first.status).toBe(200);
    expect(first.events.filter((e) => e.event === "delta").map((e) => e.data.text).join("")).toBe("The bill sets a $2,500 fee.");
    const done = first.events.find((e) => e.event === "done")!.data.output as Record<string, unknown>;
    expect(done).toMatchObject({
      body: "The bill sets a $2,500 fee.",
      model: "claude-haiku-5-5-20261101",
      inputTokens: 1234,
      outputTokens: 12,
      finishReason: "end_turn",
      visibility: "public",
      mode: "byok",
      truncated: false,
      checks: { ok: true, numbers: { missing: [] } },
    });
    expect(done).not.toHaveProperty("ownerUserId");
    expect(done.promptTemplate).toContain("{{BILL_TEXT}}");
    expect(done.promptTemplate).not.toContain("$2,500");
    expect(f.calls).toHaveLength(1);

    const second = await read(await generatePost(generateRequest(body)));
    expect(second.events[0]).toMatchObject({ event: "json", data: { cached: true, output: { id: done.id } } });

    session.userId = ben;
    const third = await read(await generatePost(generateRequest(body, null)));
    expect(third.events[0]).toMatchObject({ event: "json", data: { cached: true, output: { body: "The bill sets a $2,500 fee." } } });
    expect(f.calls).toHaveLength(1);

    const log = await db.query("select status, task, output_id from app.ai_generations where user_id = $1", [ann]);
    expect(log.rows).toEqual([{ status: "done", task: "summary", output_id: done.id }]);
  });

  it("makes one provider call when two requests race for one answer", async () => {
    const f = fakeFetch({ file: "openai-stream.sse", delayMs: 400 });
    vi.stubGlobal("fetch", f);
    const body = { version: core.versionId, ...preset({ format: "bullets" }), provider: "openai", model: "gpt-4.1-mini" };
    const as = async (userId: string) => {
      session.userId = userId;
      const res = await generatePost(generateRequest(body));
      return read(res);
    };
    const [a, b] = await Promise.all([as(ann), as(ben)]);
    expect(f.calls).toHaveLength(1);
    const bodies = [a, b].map((r) =>
      r.events[0]!.event === "json"
        ? (r.events[0]!.data.output as { body: string }).body
        : (r.events.find((e) => e.event === "done")!.data.output as { body: string }).body,
    );
    expect(bodies).toEqual(["The bill sets a $2,500 fee.", "The bill sets a $2,500 fee."]);
    expect([a, b].filter((r) => r.events[0]!.event === "json")).toHaveLength(1);
  });

  it("refuses past the daily limit with 429, and logs the refusal", async () => {
    vi.stubEnv("AI_DAILY_LIMIT", "1");
    vi.stubGlobal("fetch", fakeFetch({ file: "gemini-stream.sse" }));
    session.userId = cal;
    const ok = await read(await generatePost(generateRequest({ version: core.versionId, ...preset({ language: "es" }), provider: "gemini", model: "gemini-3.5-flash-lite" })));
    expect(ok.events.some((e) => e.event === "done")).toBe(true);
    const over = await generatePost(generateRequest({ version: core.versionId, ...preset({ format: "qa" }), provider: "gemini", model: "gemini-3.5-flash-lite" }));
    expect(over.status).toBe(429);
    expect(await over.json()).toEqual({ error: "limit_reached" });
    const log = await db.query("select status, error_kind from app.ai_generations where user_id = $1 order by created_at", [cal]);
    expect(log.rows).toEqual([
      { status: "done", error_kind: null },
      { status: "limited", error_kind: "limit_reached" },
    ]);
  });

  it("asks for a key only when there is no stored answer, and checks the request", async () => {
    vi.stubGlobal("fetch", fakeFetch({ file: "anthropic-stream.sse" }));
    const res = await generatePost(generateRequest({ version: core.versionId, ...preset({ audience: "staff" }), provider: "anthropic" }, null));
    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ error: "key_required" });
    const bad = await generatePost(generateRequest({ version: core.versionId, ...preset({ audience: "kids" }), provider: "anthropic" }));
    expect(bad.status).toBe(400);
    const changed = await generatePost(generateRequest({ version: core.versionId, ...preset({ task: "changed" }), provider: "anthropic" }));
    expect(changed.status).toBe(400);
  });

  it("releases the claim when the provider refuses the key, so a later request may try again", async () => {
    vi.stubGlobal("fetch", fakeFetch({ status: 401, file: "openai-error-401.json" }));
    const body = { version: core.versionId, ...preset({ audience: "journalist" }), provider: "openai", model: "gpt-4.1-mini" };
    const r = await read(await generatePost(generateRequest(body)));
    expect(r.events.at(-1)).toEqual({ event: "error", data: { kind: "key_rejected" } });
    const row = await db.query("select status from app.ai_outputs where bill_id = $1 and audience = 'journalist'", [core.bills[0]!.id]);
    expect(row.rows).toEqual([{ status: "failed" }]);
    vi.stubGlobal("fetch", fakeFetch({ file: "openai-stream.sse" }));
    const again = await read(await generatePost(generateRequest(body)));
    expect(again.events.some((e) => e.event === "done")).toBe(true);
  });
});

describe("a reader who leaves", () => {
  it("stops the provider call and releases the claim", async () => {
    let providerAborted = false;
    const hanging = (async (_url: RequestInfo | URL, init?: RequestInit) => {
      const first = new TextEncoder().encode(
        'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"The bill"}}\n\n',
      );
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          c.enqueue(first);
          init?.signal?.addEventListener("abort", () => {
            providerAborted = true;
            c.error(new DOMException("aborted", "AbortError"));
          });
        },
      });
      return new Response(body, { headers: { "content-type": "text/event-stream" } });
    }) as typeof fetch;
    vi.stubGlobal("fetch", hanging);
    session.userId = ann;
    const res = await generatePost(generateRequest({ version: core.versionId, ...preset({ audience: "high_school" }), provider: "anthropic" }));
    const reader = res.body!.getReader();
    const { value } = await reader.read();
    expect(new TextDecoder().decode(value)).toContain("event: delta");
    await reader.cancel();
    let rows: { status: string }[] = [];
    for (let i = 0; i < 40 && rows[0]?.status !== "failed"; i++) {
      await new Promise((r) => setTimeout(r, 50));
      rows = (await db.query("select status from app.ai_outputs where bill_id = $1 and audience = 'high_school'", [core.bills[0]!.id])).rows;
    }
    expect(providerAborted).toBe(true);
    expect(rows).toEqual([{ status: "failed" }]);
    const log = await db.query(
      "select g.status, g.error_kind from app.ai_generations g join app.ai_outputs o on o.id = g.output_id where o.audience = 'high_school' and g.user_id = $1",
      [ann],
    );
    expect(log.rows).toEqual([{ status: "failed", error_kind: "aborted" }]);
  });
});

describe("Vote outlook", () => {
  it("is written from the stored facts, which the provider receives, and says it is not a prediction", async () => {
    const { voteFacts } = await import("@/lib/ai/facts");
    const { withPublic } = await import("@/lib/data/public");
    const facts = (await withPublic((c) => voteFacts(c, core.bills[0]!.id)))!;
    expect(facts.facts.map((f) => f.kind)).toEqual(["stage", "floor_vote"]);
    expect(facts.text).toContain("House of Representatives floor roll call, 2027-02-20, Final passage: 3 Aye, 2 Nay, 1 Excused; passed");
    const f = fakeFetch({ file: "anthropic-stream.sse" });
    vi.stubGlobal("fetch", f);
    session.userId = ann;
    await read(await generatePost(generateRequest({ version: core.versionId, ...preset({ task: "vote_outlook" }), provider: "anthropic" })));
    const sent = f.calls[0]!.body as { system: string; messages: { content: string }[] };
    expect(sent.system).toMatch(/not a prediction/);
    expect(sent.messages[0]!.content).toContain(`<facts>\n${facts.text}\n</facts>`);
  });
});

describe("the key is never logged, stored, or echoed", () => {
  it("leaves no trace of a sentinel key in any log line, stored row, or answer", async () => {
    const lines: string[] = [];
    const spies = (["log", "error", "warn", "info", "debug"] as const).map((m) =>
      vi.spyOn(console, m).mockImplementation((...args: unknown[]) => {
        lines.push(args.map((a) => (a instanceof Error ? `${a.message} ${a.stack}` : typeof a === "string" ? a : JSON.stringify(a))).join(" "));
      }),
    );
    try {
      const echoing = (async (_url: RequestInfo | URL, init?: RequestInit) => {
        // A provider that echoes the key back in its error body, as OpenAI's does in part.
        const key = new Headers(init?.headers).get("authorization") ?? "";
        return new Response(JSON.stringify({ error: { message: `Incorrect API key provided: ${key}` } }), { status: 401 });
      }) as typeof fetch;
      const answers: string[] = [];
      vi.stubGlobal("fetch", fakeFetch({ file: "openrouter-stream.sse" }));
      answers.push((await read(await generatePost(generateRequest({ version: core.versionId, ...preset({ audience: "advocate" }), provider: "openrouter" }, SENTINEL)))).raw);
      vi.stubGlobal("fetch", echoing);
      answers.push((await read(await generatePost(generateRequest({ version: core.versionId, ...preset({ audience: "lobbyist" }), provider: "openai" }, SENTINEL)))).raw);
      answers.push((await read(await testKeyPost(new Request("http://localhost/api/ai/test-key", {
        method: "POST",
        headers: { "content-type": "application/json", "x-ai-key": SENTINEL },
        body: JSON.stringify({ provider: "openai" }),
      })))).raw);
      // A provider whose fetch fails with the key in the error's message.
      vi.stubGlobal("fetch", (async () => {
        throw new Error(`connect failed for ${SENTINEL}`);
      }) as unknown as typeof fetch);
      answers.push((await read(await generatePost(generateRequest({ version: core.versionId, ...preset({ audience: "middle_school" }), provider: "anthropic" }, SENTINEL)))).raw);

      expect(answers.some((a) => a.includes('"kind":"key_rejected"'))).toBe(true);
      for (const a of answers) expect(a).not.toContain(SENTINEL);
      for (const l of lines) expect(l).not.toContain(SENTINEL);
      expect(await rowsAsText()).not.toContain(SENTINEL);
      expect(await rowsAsText()).not.toContain("SENTINEL");
    } finally {
      for (const s of spies) s.mockRestore();
    }
  });
});

describe("on-device answers stay private", () => {
  const outputs = (cookie: string | null, over: Record<string, string> = {}) =>
    outputsGet(
      new Request(`http://localhost/api/ai/outputs?${new URLSearchParams({ version: core.versionId, ...preset(), ...over })}`, {
        headers: cookie ? { cookie } : {},
      }),
    );

  it("stores the answer for its owner and never shows it to anyone else", async () => {
    session.userId = ann;
    const res = await privatePost(
      new Request("http://localhost/api/ai/private", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ version: core.versionId, ...preset(), model: "chrome-built-in", body: "A private answer about the $2,500 fee.", msTotal: 1800, msFirstToken: 300 }),
      }),
    );
    expect(res.status).toBe(200);
    const stored = await db.query(
      "select visibility, mode, provider, owner_user_id from app.ai_outputs where model = 'chrome-built-in' and bill_id = $1",
      [core.bills[0]!.id],
    );
    expect(stored.rows).toEqual([{ visibility: "private", mode: "on_device", provider: "on_device", owner_user_id: ann }]);

    // Signed out: the public answer only, cacheable at the edge for 60 seconds.
    session.userId = null;
    const anon = await outputs(null);
    expect(anon.headers.get("cache-control")).toBe("public, max-age=0, s-maxage=60");
    const anonBody = (await anon.json()) as { outputs: { mode: string; body: string }[] };
    expect(anonBody.outputs.length).toBeGreaterThan(0);
    expect(anonBody.outputs.every((o) => o.mode === "byok")).toBe(true);
    expect(JSON.stringify(anonBody)).not.toContain("private answer");
    expect(JSON.stringify(anonBody)).not.toContain(ann);

    // Another signed-in reader: still no private answer, and never cached by a shared cache.
    session.userId = ben;
    const other = await outputs("sb-test-auth-token=1");
    expect(other.headers.get("cache-control")).toBe("private, no-store");
    expect(JSON.stringify(await other.json())).not.toContain("private answer");

    // The owner sees it, first.
    session.userId = ann;
    const own = (await (await outputs("sb-test-auth-token=1")).json()) as { outputs: { mode: string; visibility: string }[] };
    expect(own.outputs[0]).toMatchObject({ mode: "on_device", visibility: "private" });
    expect(JSON.stringify(own)).not.toContain("ownerUserId");
  });

  it("counts each served answer", async () => {
    session.userId = null;
    const before = await db.query<{ n: number }>("select sum(served_count)::int as n from app.ai_outputs where bill_id = $1 and visibility = 'public'", [core.bills[0]!.id]);
    const res = (await (await outputs(null)).json()) as { outputs: unknown[] };
    const after = await db.query<{ n: number }>("select sum(served_count)::int as n from app.ai_outputs where bill_id = $1 and visibility = 'public'", [core.bills[0]!.id]);
    expect(after.rows[0]!.n - before.rows[0]!.n).toBe(res.outputs.length);
  });

  it("refuses an oversized or unknown request", async () => {
    const big = await privatePost(
      new Request("http://localhost/api/ai/private", {
        method: "POST",
        body: JSON.stringify({ version: core.versionId, ...preset(), model: "chrome-built-in", body: "x".repeat(20_001) }),
      }),
    );
    expect(big.status).toBe(400);
    expect((await outputs(null, { audience: "kids" })).status).toBe(400);
  });
});

describe("rule 18: a session and a daily limit", () => {
  it("answers 401 without a session on generate, private, usage, and test-key", async () => {
    session.userId = null;
    const post = (url: string) => new Request(url, { method: "POST", body: "{}" });
    expect((await generatePost(post("http://localhost/api/ai/generate"))).status).toBe(401);
    expect((await privatePost(post("http://localhost/api/ai/private"))).status).toBe(401);
    expect((await testKeyPost(post("http://localhost/api/ai/test-key"))).status).toBe(401);
    expect((await usageGet(new Request("http://localhost/api/ai/usage"))).status).toBe(401);
  });

  it("counts an on-device answer toward the limit", async () => {
    vi.stubEnv("AI_DAILY_LIMIT", "0");
    session.userId = ben;
    const res = await privatePost(
      new Request("http://localhost/api/ai/private", {
        method: "POST",
        body: JSON.stringify({ version: core.versionId, ...preset({ format: "table" }), model: "chrome-built-in", body: "An answer." }),
      }),
    );
    expect(res.status).toBe(429);
  });
});

describe("pooled row-level security", () => {
  it("never shows the first user's private answers or log to the next user on one connection", async () => {
    const shared = await webClient();
    try {
      const see = (userId: string | null) =>
        asUser(
          userId,
          async (_db, c) => ({
            privateRows: (await c.query("select id from app.ai_outputs where visibility = 'private'")).rowCount,
            log: (await c.query("select id from app.ai_generations")).rowCount,
          }),
          { client: shared, readOnly: true },
        );
      const mine = await see(ann);
      expect(mine.privateRows).toBeGreaterThan(0);
      expect(mine.log).toBeGreaterThan(0);
      expect(await see(cal)).toMatchObject({ privateRows: 0 });
      expect(await see(null)).toEqual({ privateRows: 0, log: 0 });
    } finally {
      await shared.end();
    }
  });
});

describe("GET /api/ai/usage", () => {
  it("lists only the user's own log, newest first, 25 a page", async () => {
    await db.query(
      `insert into app.ai_generations (user_id, provider, model, task, status, created_at)
       select $1, 'openai', 'm', 'summary', 'done', now() - interval '2 days' - (n || ' minutes')::interval
         from generate_series(1, 30) n`,
      [ben],
    );
    session.userId = ben;
    const page1 = (await (await usageGet(new Request("http://localhost/api/ai/usage"))).json()) as { rows: { createdAt: string }[]; next: string };
    expect(page1.rows).toHaveLength(25);
    const times = page1.rows.map((r) => r.createdAt);
    expect([...times].sort().reverse()).toEqual(times);
    const page2 = (await (await usageGet(new Request(`http://localhost/api/ai/usage?after=${page1.next}`))).json()) as { rows: unknown[]; next: null };
    const total = await db.query<{ n: number }>("select count(*)::int as n from app.ai_generations where user_id = $1", [ben]);
    expect(page1.rows.length + page2.rows.length).toBe(total.rows[0]!.n);
    expect(page2.next).toBeNull();
    expect((await usageGet(new Request("http://localhost/api/ai/usage?after=nonsense"))).status).toBe(400);
  });
});

describe("POST /api/ai/test-key", () => {
  const call = (provider: string, key = "sk-test-key-0001") =>
    testKeyPost(
      new Request("http://localhost/api/ai/test-key", {
        method: "POST",
        headers: { "content-type": "application/json", "x-ai-key": key },
        body: JSON.stringify({ provider }),
      }),
    );

  it("says whether a key works with the smallest call, and logs it with no output", async () => {
    session.userId = cal;
    const f = fakeFetch({ file: "anthropic-stream.sse" });
    vi.stubGlobal("fetch", f);
    expect(await (await call("anthropic")).json()).toEqual({ ok: true, model: "claude-haiku-5-5-20261101" });
    expect(f.calls[0]!.body.max_tokens).toBeLessThanOrEqual(5);
    vi.stubGlobal("fetch", fakeFetch({ status: 400, file: "gemini-error-400.json" }));
    expect(await (await call("gemini")).json()).toEqual({ ok: false, kind: "key_rejected" });
    const log = await db.query("select status, output_id from app.ai_generations where user_id = $1 and task = 'key_test' order by created_at", [cal]);
    expect(log.rows).toEqual([
      { status: "done", output_id: null },
      { status: "rejected", output_id: null },
    ]);
  });

  it("is outside the daily limit but capped at 20 a day", async () => {
    vi.stubEnv("AI_DAILY_LIMIT", "0");
    session.userId = cal;
    vi.stubGlobal("fetch", fakeFetch({ file: "anthropic-stream.sse" }));
    expect((await call("anthropic")).status).toBe(200);
    await db.query(
      `insert into app.ai_generations (user_id, provider, model, task, status)
       select $1, 'anthropic', 'm', 'key_test', 'done' from generate_series(1, 20)`,
      [cal],
    );
    const over = await call("anthropic");
    expect(over.status).toBe(429);
  });
});
