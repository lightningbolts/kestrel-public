// K-1028 (decision 0899): an answer reads the whole bill. The window comes from the model, a text
// that fits is sent whole, a longer one is read in parts at section boundaries with notes on each,
// a provider that says the input is too long gets one fallback to smaller parts, a cancel stops
// the parts, an old answer cut at the former 48,000-character cap is never served for a new
// request, and the text is read from the database in one query per run. Every provider call is a
// fake (rule 14); no live call is made.
import type { Client } from "pg";
import pg from "pg";
import { createHash } from "node:crypto";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { admin, cleanup, makeCore, makeUser, tag, type Core } from "./fixtures";
import { CAUTIOUS_WINDOW, contextWindow } from "@/lib/ai/providers/windows";
import { estimateTokens, planRead, READ_CEILING, splitText } from "@/lib/ai/reading";
import { cacheKey, maxTokensFor, PRESET_VERSION, TEMPERATURE, type Preset } from "@/lib/ai/presets";
import { readLine } from "@/components/ai/panel/Answer";
import { runOnDevice } from "@/lib/ai/client/onDevice";
import { ON_DEVICE_READ_LIMIT, readChars } from "@/lib/ai/reading";
import { generate } from "@/lib/ai/server/generate";
import { readSources } from "@/lib/ai/server/source";
import { generateAnswer } from "@/lib/ai/client/generate";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { PanelView } from "@/components/ai/panel/PanelView";
import { SubjectPanelView } from "@/components/ai/panel/SubjectPanelView";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const { POST: generatePost } = await import("@/app/api/ai/generate/route");
const { GET: outputsGet } = await import("@/app/api/ai/outputs/route");
const { GET: inputGet } = await import("@/app/api/ai/input/route");
const { POST: privatePost } = await import("@/app/api/ai/private/route");

const PRESET: Preset = { task: "summary", audience: "public", length: "one_sentence", format: "paragraph", language: "en" };

// ---- A fake Anthropic: notes calls answer with the facts they were shown, the final call with one line.

type Call = { system: string; user: string };

const ev = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const START = ev("message_start", { type: "message_start", message: { model: "claude-test", usage: { input_tokens: 100, output_tokens: 1 } } });
const delta = (text: string) => ev("content_block_delta", { type: "content_block_delta", index: 0, delta: { type: "text_delta", text } });
const END =
  ev("message_delta", { type: "message_delta", delta: { stop_reason: "end_turn" }, usage: { output_tokens: 10 } }) + ev("message_stop", { type: "message_stop" });

function sse(text: string): string {
  return START + delta(text) + END;
}

/** The same answer as four deltas `gapMs` apart: a call that streams for a while. */
function slowSse(text: string, gapMs: number): ReadableStream<Uint8Array> {
  const enc = new TextEncoder();
  const step = Math.ceil(text.length / 4);
  const events = [START, ...[0, 1, 2, 3].map((i) => delta(text.slice(i * step, (i + 1) * step) || " ")), END];
  return new ReadableStream({
    async pull(c) {
      const e = events.shift();
      if (e === undefined) return c.close();
      if (e !== START) await new Promise((r) => setTimeout(r, gapMs));
      c.enqueue(enc.encode(e));
    },
  });
}

const TOO_LONG = JSON.stringify({ type: "error", error: { type: "invalid_request_error", message: "prompt is too long: 250000 tokens > 200000 maximum" } });

function fakeProvider(
  opts: {
    refuse?: (call: Call, n: number) => boolean;
    delayMs?: number;
    /** Each delta of the answer `gapMs` apart. */
    gapMs?: number;
    /** An answer of the test's own for this call, in place of the default. */
    text?: (call: Call, n: number) => string | undefined;
    onCall?: (call: Call, n: number) => Promise<void>;
  } = {},
) {
  const calls: Call[] = [];
  const f = (async (_url: RequestInfo | URL, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body ?? "{}")) as { system: string; messages: { content: string }[] };
    const call = { system: body.system, user: body.messages[0]!.content };
    calls.push(call);
    const n = calls.length;
    if (opts.delayMs) await new Promise((r) => setTimeout(r, opts.delayMs));
    await opts.onCall?.(call, n);
    if (opts.refuse?.(call, calls.length)) return new Response(TOO_LONG, { status: 400, headers: { "content-type": "application/json" } });
    const facts = [...new Set(call.user.match(/FACT-[A-Z]+/g) ?? [])];
    const notes = /Write the notes/.test(call.user);
    const text = opts.text?.(call, n) ?? (notes ? `- ${facts.join(", ") || "nothing new"}` : "The bill sets a fee.");
    const answer = opts.gapMs ? slowSse(text, opts.gapMs) : sse(text);
    return new Response(answer, { status: 200, headers: { "content-type": "text/event-stream" } });
  }) as typeof fetch & { calls: Call[] };
  f.calls = calls;
  return f;
}

type Event = { event: string; data: Record<string, unknown> };

async function read(res: Response): Promise<{ status: number; events: Event[] }> {
  const raw = await res.text();
  if (!(res.headers.get("content-type") ?? "").startsWith("text/event-stream")) return { status: res.status, events: [{ event: "json", data: JSON.parse(raw) }] };
  const events = raw
    .split("\n\n")
    .filter(Boolean)
    .map((b) => ({ event: /^event: (.*)$/m.exec(b)?.[1] ?? "message", data: JSON.parse(/^data: (.*)$/m.exec(b)?.[1] ?? "{}") }));
  return { status: res.status, events };
}

function request(body: Record<string, unknown>): Request {
  return new Request("http://localhost/api/ai/generate", {
    method: "POST",
    headers: { "content-type": "application/json", "x-ai-key": "sk-test-key-1028" },
    body: JSON.stringify(body),
  });
}

// ---- Bills: a short one, a long one with a fact only in its last section, and two long versions.

/** `n` sections of about `size` characters each, the last holding `last`. */
function sections(n: number, size: number, last: string): { heading: string; body: string }[] {
  return Array.from({ length: n }, (_, i) => ({
    heading: `Sec. ${i + 1}.`,
    body: `${"The department shall adopt rules for the program. ".repeat(Math.ceil(size / 50)).slice(0, size - 40)}\n${i === n - 1 ? last : "No fact here."}`,
  }));
}

const t = tag();
let core: Core;
let db: Client;
let ann: string;
let shortId: string;
let longId: string;
let earlierId: string;

async function addVersion(label: string, ordinal: number, secs: { heading: string; body: string }[]): Promise<string> {
  const text = secs.map((s) => s.body).join("\n");
  const sha = createHash("sha256").update(`${label}${text}`).digest("hex");
  const v = await db.query<{ id: string }>(
    `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, text_object_key, text_sha256)
     values ($1, $2, $3, $4, 'https://example.test/k1028.pdf', 'k1028/' || $2, decode($5, 'hex')) returning id`,
    [core.bills[1]!.id, `k1028-${label}`, label, ordinal, sha],
  );
  let at = 0;
  for (const [i, s] of secs.entries()) {
    await db.query(
      `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end) values ($1, $2, $3, $4, $5, $6)`,
      [v.rows[0]!.id, i + 1, s.heading, s.body, at, at + s.body.length],
    );
    at += s.body.length + 1;
  }
  return v.rows[0]!.id;
}

beforeAll(async () => {
  core = await makeCore(t);
  ann = (await makeUser(t, "Ann")).id;
  db = await admin();
  shortId = await addVersion("Short", 10, sections(2, 500, "FACT-SHORT"));
  longId = await addVersion("Long", 12, sections(30, 10_000, "FACT-LAST"));
  earlierId = await addVersion("Earlier", 11, sections(30, 10_000, "FACT-EARLIER"));
});

afterAll(async () => {
  await db.query("delete from app.ai_generations where user_id = $1", [ann]);
  await db.query("delete from app.ai_outputs where bill_id = $1", [core.bills[1]!.id]);
  await db.end();
  await cleanup(t);
});

beforeEach(() => {
  session.userId = ann;
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("windows and plans", () => {
  it("knows each suggested model's window and is cautious about an unknown one", () => {
    expect(contextWindow("gemini", "gemini-3.5-flash-lite")).toBe(1_048_576);
    expect(contextWindow("anthropic", "claude-haiku-5-5")).toBe(1_000_000);
    expect(contextWindow("openai", "gpt-6-luna")).toBe(1_050_000);
    expect(contextWindow("openrouter", "google/gemini-3.5-flash-lite")).toBe(1_048_576);
    expect(contextWindow("openrouter", "someone/new-model")).toBe(CAUTIOUS_WINDOW);
    expect(contextWindow("anthropic", "claude-haiku-5-5-20261101")).toBe(1_000_000);
  });

  it("sends a text whole when it fits and in parts when it does not", () => {
    const base = { promptChars: 2_000, maxTokens: 200 };
    expect(planRead({ ...base, window: 1_048_576, textChars: 300_000 })).toEqual({ mode: "whole" });
    const parts = planRead({ ...base, window: CAUTIOUS_WINDOW, textChars: 300_000 });
    expect(parts.mode).toBe("parts");
    if (parts.mode !== "parts") return;
    // Each part, with its prompt and notes, fits the window at the cautious estimate.
    expect(estimateTokens(parts.partChars + base.promptChars) + parts.noteTokens).toBeLessThan(CAUTIOUS_WINDOW);
  });

  it("splits at section boundaries and loses nothing", () => {
    const text = sections(6, 1_000, "FACT-LAST").map((s) => `${s.heading}\n${s.body}`).join("\n\n");
    const parts = splitText(text, 2_500);
    expect(parts.join("")).toBe(text);
    expect(parts.length).toBeGreaterThan(2);
    for (const p of parts.slice(1)) expect(p.startsWith("Sec. ")).toBe(true);
    for (const p of parts) expect(p.length).toBeLessThanOrEqual(2_500);
  });
});

describe("POST /api/ai/generate reads the whole bill", () => {
  it("sends a text that fits in one call", async () => {
    const f = fakeProvider();
    vi.stubGlobal("fetch", f);
    const r = await read(await generatePost(request({ version: shortId, ...PRESET, provider: "anthropic", model: "claude-haiku-5-5" })));
    expect(r.events.some((e) => e.event === "done")).toBe(true);
    expect(f.calls).toHaveLength(1);
    expect(f.calls[0]!.user).toContain("FACT-SHORT");
    const done = r.events.find((e) => e.event === "done")!.data.output as { truncated: boolean; params: Record<string, unknown> };
    expect(done.truncated).toBe(false);
    expect(done.params).toMatchObject({ read: 2, parts: 1 });
  });

  it("reads a long text in parts, reports progress, and the last section's fact reaches the answer's input", async () => {
    const f = fakeProvider();
    vi.stubGlobal("fetch", f);
    const r = await read(await generatePost(request({ version: longId, ...PRESET, provider: "anthropic", model: "k1028-small-model" })));
    const progress = r.events.filter((e) => e.event === "progress").map((e) => e.data as { part: number; parts: number });
    const parts = progress[0]!.parts;
    expect(parts).toBeGreaterThan(1);
    expect(progress.map((p) => p.part)).toEqual(Array.from({ length: parts }, (_, i) => i + 1));
    expect(f.calls).toHaveLength(parts + 1);
    const final = f.calls[f.calls.length - 1]!;
    expect(final.user).not.toContain("Write the notes");
    expect(final.user).toContain("FACT-LAST");
    // The final call reads notes, not the bill itself.
    expect(final.user.length).toBeLessThan(20_000);
    const done = r.events.find((e) => e.event === "done")!.data.output as { truncated: boolean; params: Record<string, unknown>; inputTokens: number };
    expect(done).toMatchObject({ truncated: false, params: { read: 2, parts } });
    expect(done.inputTokens).toBe(100 * (parts + 1));
  });

  it("falls back once to smaller parts when the provider says the input is too long, and never loops", async () => {
    const once = fakeProvider({ refuse: (_c, n) => n === 1 });
    vi.stubGlobal("fetch", once);
    const r = await read(await generatePost(request({ version: longId, ...PRESET, length: "words_100", provider: "anthropic", model: "claude-haiku-5-5" })));
    expect(r.events.some((e) => e.event === "done")).toBe(true);
    expect(once.calls[0]!.user).toContain("FACT-LAST");
    expect(once.calls.length).toBeGreaterThan(2);
    expect(once.calls[once.calls.length - 1]!.user).toContain("FACT-LAST");

    const always = fakeProvider({ refuse: () => true });
    vi.stubGlobal("fetch", always);
    const r2 = await read(await generatePost(request({ version: longId, ...PRESET, length: "sections", provider: "anthropic", model: "claude-haiku-5-5" })));
    expect(r2.events.find((e) => e.event === "error")?.data).toEqual({ kind: "provider_error" });
    // The whole text, then the first smaller part (and at most its one sibling): no second fallback.
    expect(always.calls.length).toBeLessThanOrEqual(3);
  });

  it("stops the parts when the reader cancels", async () => {
    const f = fakeProvider({ delayMs: 100 });
    vi.stubGlobal("fetch", f);
    const res = await generatePost(request({ version: longId, ...PRESET, format: "bullets", provider: "anthropic", model: "k1028-small-model" }));
    const reader = res.body!.getReader();
    // The reader leaves while the first parts are being read (waiting at most 5 seconds for them).
    for (let waited = 0; f.calls.length === 0 && waited < 5_000; waited += 10) await new Promise((r) => setTimeout(r, 10));
    expect(f.calls.length).toBeGreaterThan(0);
    await reader.cancel();
    await new Promise((r) => setTimeout(r, 500));
    // Two parts run at a time at most: the one that cancelled and its sibling, never the rest.
    expect(f.calls.length).toBeLessThanOrEqual(2);
    const row = await db.query<{ status: string }>(
      "select status from app.ai_outputs where version_id = $1 and format = 'bullets' and model = 'k1028-small-model'",
      [longId],
    );
    expect(row.rows[0]?.status).toBe("failed");
  });

  it("compares two long versions, reading both whole", async () => {
    const f = fakeProvider();
    vi.stubGlobal("fetch", f);
    const r = await read(
      await generatePost(request({ version: longId, compare: earlierId, ...PRESET, task: "changed", provider: "anthropic", model: "k1028-small-model" })),
    );
    expect(r.events.some((e) => e.event === "done")).toBe(true);
    const final = f.calls[f.calls.length - 1]!;
    expect(final.user).toContain("FACT-LAST");
    expect(final.user).toContain("FACT-EARLIER");
    expect(final.user.indexOf("FACT-EARLIER")).toBeLessThan(final.user.indexOf("FACT-LAST"));
  });

  it("reads the text in one query per run, however many parts", async () => {
    const spy = vi.spyOn(pg.Client.prototype, "query");
    const f = fakeProvider();
    vi.stubGlobal("fetch", f);
    await read(await generatePost(request({ version: longId, ...PRESET, language: "es", provider: "anthropic", model: "k1028-small-model" })));
    expect(f.calls.length).toBeGreaterThan(2);
    const textReads = spy.mock.calls.filter(([q]) => /bill_version_sections/.test(typeof q === "string" ? q : String((q as { text?: string }).text)));
    expect(textReads).toHaveLength(1);
  });
});

describe("old answers cut at the former cap", () => {
  it("is not served for a new request, stays stored unchanged, and is marked out of date", async () => {
    const preset: Preset = { ...PRESET, audience: "lobbyist" };
    const sha = await db.query<{ hex: string }>("select encode(text_sha256, 'hex') as hex from core.bill_versions where id = $1", [longId]);
    const key = await cacheKey({
      textSha256: sha.rows[0]!.hex,
      preset,
      provider: "anthropic",
      model: "claude-haiku-5-5",
      params: { temperature: TEMPERATURE, max_tokens: maxTokensFor(preset) },
    });
    const old = await db.query<{ id: string }>(
      `insert into app.ai_outputs (cache_key, bill_id, version_id, task, audience, length, format, language, preset_version,
         provider, mode, model, params, prompt_template, text_sha256, input_chars, text_chars, truncated, status, visibility, body, checks)
       values ($1, $2, $3, 'summary', 'lobbyist', 'one_sentence', 'paragraph', 'en', $4, 'anthropic', 'byok', 'claude-haiku-5-5',
         '{"temperature":0.2,"max_tokens":200}', 'old', $5, 48000, 300000, true, 'done', 'public', 'An old cut answer.', '{}')
       returning id`,
      [key, core.bills[1]!.id, longId, PRESET_VERSION, sha.rows[0]!.hex],
    );

    const listed = (await (
      await outputsGet(new Request(`http://localhost/api/ai/outputs?${new URLSearchParams({ version: longId, ...preset })}`))
    ).json()) as { outputs: { id: string; stale?: boolean }[] };
    expect(listed.outputs.find((o) => o.id === old.rows[0]!.id)).toMatchObject({ stale: true });
    // Listing it counts a view (served_count), as for any answer; generating must change nothing.
    await new Promise((r) => setTimeout(r, 100));
    const before = await db.query("select * from app.ai_outputs where id = $1", [old.rows[0]!.id]);

    const f = fakeProvider();
    vi.stubGlobal("fetch", f);
    const r = await read(await generatePost(request({ version: longId, ...preset, provider: "anthropic", model: "claude-haiku-5-5" })));
    expect(r.events.find((e) => e.event === "json")).toBeUndefined();
    expect(f.calls.length).toBeGreaterThan(0);
    const fresh = r.events.find((e) => e.event === "done")!.data.output as { id: string; truncated: boolean };
    expect(fresh.id).not.toBe(old.rows[0]!.id);
    expect(fresh.truncated).toBe(false);

    const after = await db.query("select * from app.ai_outputs where id = $1", [old.rows[0]!.id]);
    expect(after.rows[0]).toEqual(before.rows[0]);

    // The next request is served the new answer, with no call.
    const again = await read(await generatePost(request({ version: longId, ...preset, provider: "anthropic", model: "claude-haiku-5-5" })));
    expect(again.events[0]).toMatchObject({ event: "json", data: { cached: true, output: { id: fresh.id } } });
  });
});

describe("on-device reading", () => {
  it("returns the text up to the on-device limit with its size", async () => {
    const res = await inputGet(new Request(`http://localhost/api/ai/input?${new URLSearchParams({ version: longId, task: "summary" })}`));
    const body = (await res.json()) as { text: string; textChars: number; truncated: boolean };
    expect(body.text.length).toBeLessThanOrEqual(ON_DEVICE_READ_LIMIT);
    expect(body.text.length).toBeGreaterThan(12_000);
    expect(body.truncated).toBe(true);
    expect(body.textChars).toBeGreaterThan(ON_DEVICE_READ_LIMIT);
  });

  it("reads in parts with progress and writes the answer from the notes", async () => {
    const prompts: string[] = [];
    vi.stubGlobal("LanguageModel", {
      availability: async () => "available",
      create: async () => ({
        promptStreaming: (input: string) => {
          prompts.push(input);
          const facts = input.match(/FACT-[A-Z]+/g) ?? [];
          return (async function* () {
            yield /Write the notes/.test(input) ? `- ${facts.join(", ")}` : "A summary.";
          })();
        },
        destroy: () => undefined,
      }),
    });
    const posted: Record<string, unknown>[] = [];
    vi.stubGlobal("fetch", async (_u: string, init: RequestInit) => {
      posted.push(JSON.parse(String(init.body)));
      return Response.json({ id: "p1" });
    });
    const text = sections(5, 8_000, "FACT-LAST").map((s) => `${s.heading}\n${s.body}`).join("\n\n");
    const stages: { step: string; part?: number; parts?: number }[] = [];
    const r = await runOnDevice({
      version: "v1",
      preset: PRESET,
      input: { billLabel: "WA HB 1000 (2025-26)", versionLabel: "Original", text },
      onStage: (s) => stages.push(s),
    });
    expect(r.ok).toBe(true);
    const parts = stages.filter((s) => s.step === "part");
    expect(parts.length).toBeGreaterThan(1);
    expect(prompts).toHaveLength(parts.length + 1);
    expect(prompts[prompts.length - 1]).toContain("FACT-LAST");
    expect(posted[0]).toMatchObject({ truncated: false, parts: parts.length, inputChars: text.length });
  });

  it("stops the parts on cancel", async () => {
    const ctrl = new AbortController();
    let n = 0;
    vi.stubGlobal("LanguageModel", {
      availability: async () => "available",
      create: async () => ({
        promptStreaming: () => {
          n += 1;
          ctrl.abort();
          return (async function* () {
            yield "- note";
          })();
        },
        destroy: () => undefined,
      }),
    });
    const text = sections(5, 8_000, "FACT-LAST").map((s) => `${s.heading}\n${s.body}`).join("\n\n");
    const r = await runOnDevice({ version: "v1", preset: PRESET, input: { billLabel: "B", versionLabel: "O", text }, signal: ctrl.signal });
    expect(r).toEqual({ ok: false, error: "aborted" });
    expect(n).toBe(1);
  });
});

describe("the details line", () => {
  const out = (over: Record<string, unknown>) => ({ truncated: false, params: {}, inputChars: 1000, textChars: 1000, ...over }) as never;
  it("says the opening was read only when it was", () => {
    expect(readLine(out({ truncated: true, params: { temperature: 0.2 } }))).toMatch(/only the opening portion/);
    expect(readLine(out({}))).toBe("The full text was read.");
    expect(readLine(out({ params: { read: 2, parts: 1 } }))).toBe("The full text was read.");
    expect(readLine(out({ params: { read: 2, parts: 4 } }))).toBe("The full text was read in 4 parts.");
    const ceiling = readLine(out({ truncated: true, params: { read: 2, parts: 9 }, inputChars: READ_CEILING, textChars: 4_200_000 }));
    expect(ceiling).not.toMatch(/opening portion/);
    expect(ceiling).toContain("3,000,000");
    expect(ceiling).toContain("4,200,000");
  });
});

// ---- Review fixes (K-1028 review, 2026-12-23).

const key = "sk-test-key-1028";
const deps = (over: Record<string, unknown> = {}) => ({ userId: ann, key, ...over });
const input = (over: Record<string, unknown>) => ({ versionId: longId, compareId: null, preset: PRESET, provider: "anthropic" as const, model: "k1028-small-model", ...over });

describe("review: what is read and how it is said", () => {
  it("marks a text cut when one headless section is longer than the cap", async () => {
    const id = await addVersion("Headless", 13, [{ heading: "", body: "The department shall act. ".repeat(400) }]);
    const [read] = await readSources(db, [{ billId: core.bills[1]!.id, versionId: id }], 1_000);
    expect(read!.text.length).toBeLessThanOrEqual(1_000);
    expect(read!.truncated).toBe(true);
    // And the same section within the cap is whole.
    const [whole] = await readSources(db, [{ billId: core.bills[1]!.id, versionId: id }], 20_000);
    expect(whole!.truncated).toBe(false);
  });

  it("estimates only what a run reads, each version up to its ceiling", () => {
    expect(readChars({ a: 6_000_000 }, "a", null)).toBe(READ_CEILING);
    expect(readChars({ a: 4_000_000, b: 1_000_000 }, "a", "b")).toBe(READ_CEILING / 2 + 1_000_000);
    expect(readChars({ a: 200_000 }, "a", null)).toBe(200_000);
    expect(readChars({}, "a", null)).toBeNull();
  });
});

describe("review: a long run's claim, progress, and refusals", () => {
  it("renews its claim while a single long call runs, and not after", async () => {
    const seen: string[] = [];
    const claimedAt = async () =>
      (
        await db.query<{ at: string }>(
          "select claimed_at::text as at from app.ai_outputs where version_id = $1 and model = 'k1028-claim-model' and status = 'pending'",
          [shortId],
        )
      ).rows[0]?.at ?? "";
    const f = fakeProvider({
      onCall: async () => {
        seen.push(await claimedAt());
        await new Promise((r) => setTimeout(r, 400));
        seen.push(await claimedAt());
      },
    });
    const res = await generate(input({ versionId: shortId, model: "k1028-claim-model" }), deps({ fetch: f, keepClaimMs: 50 }));
    expect((await read(res)).events.some((e) => e.event === "done")).toBe(true);
    expect(f.calls).toHaveLength(1);
    expect(seen[1]! > seen[0]!).toBe(true);
    // A renewal that began just before the run settled may still be on its way (K-1054). It changes
    // nothing, because it only touches a pending row; what must stop is any new one.
    await new Promise((r) => setTimeout(r, 300));
    const spy = vi.spyOn(pg.Client.prototype, "query");
    await new Promise((r) => setTimeout(r, 200));
    expect(spy.mock.calls.filter(([q]) => /claimed_at = now\(\)/.test(String(q)))).toHaveLength(0);
  });

  it("tells the browser it is alive while a part's notes stream", async () => {
    const f = fakeProvider({ gapMs: 40 });
    const r = await read(await generate(input({ preset: { ...PRESET, audience: "staff" } }), deps({ fetch: f, aliveMs: 30 })));
    expect(r.events.some((e) => e.event === "done")).toBe(true);
    const firstWriting = r.events.findIndex((e) => e.event === "writing");
    expect(r.events.slice(0, firstWriting).filter((e) => e.event === "alive").length).toBeGreaterThan(1);
  });

  it("passes the alive events on to the panel", async () => {
    vi.stubGlobal("fetch", async () =>
      new Response(`event: alive\ndata: {}\n\nevent: error\ndata: {"kind":"provider_error"}\n\n`, { headers: { "content-type": "text/event-stream" } }),
    );
    let alive = 0;
    await generateAnswer({ ...PRESET, version: "v", provider: "anthropic", model: "m" }, key, { onAlive: () => (alive += 1) });
    expect(alive).toBe(1);
  });

  it("fails the run when a part's notes come back empty, and writes no answer", async () => {
    const f = fakeProvider({ text: (call, n) => (n === 2 && /Write the notes/.test(call.user) ? "  \n " : undefined) });
    const r = await read(await generate(input({ preset: { ...PRESET, audience: "advocate" } }), deps({ fetch: f })));
    expect(r.events.find((e) => e.event === "error")?.data).toEqual({ kind: "provider_error" });
    expect(f.calls.every((c) => /Write the notes/.test(c.user))).toBe(true);
    const row = await db.query<{ status: string }>(
      "select status from app.ai_outputs where version_id = $1 and audience = 'advocate' and model = 'k1028-small-model'",
      [longId],
    );
    expect(row.rows[0]?.status).toBe("failed");
  });

  it("starts nothing for a reader who left before the run began, and releases the claim", async () => {
    const f = fakeProvider();
    const gone = new AbortController();
    gone.abort();
    const res = await generate(input({ preset: { ...PRESET, audience: "journalist" } }), deps({ fetch: f, signal: gone.signal }));
    await res.text().catch(() => "");
    expect(f.calls).toHaveLength(0);
    const row = await db.query("select status from app.ai_outputs where version_id = $1 and audience = 'journalist' and status = 'pending'", [longId]);
    expect(row.rows).toHaveLength(0);
  });

  it("reads no text for a reader already at the daily limit", async () => {
    const spy = vi.spyOn(pg.Client.prototype, "query");
    const f = fakeProvider();
    const res = await generate(input({ preset: { ...PRESET, audience: "high_school" } }), deps({ fetch: f, limit: 0 }));
    expect(res.status).toBe(429);
    expect(f.calls).toHaveLength(0);
    expect(spy.mock.calls.filter(([q]) => /bill_version_sections/.test(String(q)))).toHaveLength(0);
  });
});

describe("review: answers and prompts kept", () => {
  it("keeps an old cut answer listed beside its replacement from the same model", async () => {
    const sha = (await db.query<{ hex: string }>("select encode(text_sha256, 'hex') as hex from core.bill_versions where id = $1", [longId])).rows[0]!.hex;
    const add = (key: string, params: string, truncated: boolean, at: string) =>
      db.query(
        `insert into app.ai_outputs (cache_key, bill_id, version_id, task, audience, length, format, language, preset_version,
           provider, mode, model, params, prompt_template, text_sha256, input_chars, text_chars, truncated, status, visibility, body, checks, created_at)
         values ($1, $2, $3, 'summary', 'public', 'words_250', 'qa', 'en', $4, 'gemini', 'byok', 'gemini-3.5-flash-lite',
           $5::jsonb, 't', $6, 1, 1, $7, 'done', 'public', 'An answer.', '{}', $8)`,
        [key, core.bills[1]!.id, longId, PRESET_VERSION, params, sha, truncated, at],
      );
    await add(createHash("sha256").update(`k1028-old-${t}`).digest("hex"), '{"temperature":0.2}', true, "2026-12-01T00:00:00Z");
    await add(createHash("sha256").update(`k1028-new-${t}`).digest("hex"), '{"temperature":0.2,"read":2,"parts":3}', false, "2026-12-22T00:00:00Z");
    const q = new URLSearchParams({ version: longId, ...PRESET, length: "words_250", format: "qa" });
    const listed = (await (await outputsGet(new Request(`http://localhost/api/ai/outputs?${q}`))).json()) as { outputs: { stale?: boolean }[] };
    expect(listed.outputs.map((o) => Boolean(o.stale))).toEqual([false, true]);
  });

  it("stores the parts prompt for an on-device answer read in parts", async () => {
    const res = await privatePost(
      new Request("http://localhost/api/ai/private", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ version: longId, ...PRESET, audience: "middle_school", model: "chrome-built-in", body: "A summary.", parts: 5, truncated: true }),
      }),
    );
    expect(res.status).toBe(200);
    const row = await db.query<{ prompt_template: string; params: Record<string, unknown> }>(
      "select prompt_template, params from app.ai_outputs where version_id = $1 and audience = 'middle_school' and model = 'chrome-built-in'",
      [longId],
    );
    expect(row.rows[0]!.params).toMatchObject({ read: 2, parts: 5 });
    expect(row.rows[0]!.prompt_template).toContain("Each part was read first with");
    expect(row.rows[0]!.prompt_template).toContain("{{NOTES}}");
  });
});

describe("review: progress is announced", () => {
  const streaming = (text: string) => ({
    preset: { ...PRESET },
    lookup: { status: "done", outputs: [] },
    picked: null,
    viewer: { signedIn: true, model: { kind: "key", provider: "anthropic", model: "m" } },
    run: { phase: "streaming", text, onDevice: false, startedAt: 0, stage: { step: "asking", model: "k1028-model" } },
  });
  const common = { signInHref: "/s", hrefFor: () => "#", onChoose: () => undefined, onPick: () => undefined, onGenerate: () => undefined, onStop: () => undefined, onRetryLoad: () => undefined, now: 14_000 };
  const bill = (state: unknown) =>
    renderToStaticMarkup(createElement(PanelView, { ...common, state, canCompare: false, versionLabels: {}, textSource: "", votesHref: "" } as never));
  const subject = (state: unknown) =>
    renderToStaticMarkup(createElement(SubjectPanelView, { ...common, state, choices: {}, taskHelp: "", facts: null, pageAsOf: null } as never));

  it("keeps the progress line out of a busy region and the ticking seconds out of announcements", () => {
    for (const draw of [bill, subject]) {
      const html = draw(streaming(""));
      const stage = /<p[^>]*ask-ai-stage[^>]*role="status"[^>]*>.*?<\/p>/.exec(html)?.[0] ?? "";
      expect(stage).toContain("k1028-model");
      const box = /<div[^>]*class="ask-ai-stream"[^>]*>/.exec(html)![0];
      expect(box).not.toContain("aria-busy");
      expect(stage).toMatch(/<span[^>]*class="ask-ai-elapsed"[^>]*aria-hidden="true"/);
      // While the answer itself streams, the box is busy until it is whole.
      expect(/<div[^>]*class="ask-ai-stream"[^>]*>/.exec(draw(streaming("The bill")))![0]).toContain('aria-busy="true"');
    }
  });

  it("announces the saved-answers check outside a busy region", () => {
    const loading = { ...streaming(""), run: { phase: "idle" }, lookup: { status: "loading", outputs: [] } };
    for (const html of [bill(loading), subject(loading)]) {
      const row = /<div class="ask-ai-status"[^>]*>/.exec(html)![0];
      expect(row).not.toContain("aria-busy");
      expect(html).toMatch(/role="status"[^>]*>Checking for saved answers/);
    }
  });
});

describe("review: on-device notes", () => {
  const long = () => sections(5, 8_000, "FACT-LAST").map((s) => `${s.heading}\n${s.body}`).join("\n\n");
  const model = (notes: () => AsyncGenerator<string>) =>
    vi.stubGlobal("LanguageModel", {
      availability: async () => "available",
      create: async () => ({
        promptStreaming: (input: string) => (/Write the notes/.test(input) ? notes() : (async function* () { yield "A summary."; })()),
        destroy: () => undefined,
      }),
    });

  it("fails rather than answer when a part's notes come back empty, and saves nothing", async () => {
    model(async function* () {
      yield " ";
    });
    const posted: unknown[] = [];
    vi.stubGlobal("fetch", async (_u: string, init: RequestInit) => (posted.push(init.body), Response.json({ id: "p1" })));
    const r = await runOnDevice({ version: "v1", preset: PRESET, input: { billLabel: "B", versionLabel: "O", text: long() } });
    expect(r).toEqual({ ok: false, error: "failed" });
    expect(posted).toHaveLength(0);
  });

  it("reports a part's notes as progress while they arrive", async () => {
    let clock = 0;
    vi.spyOn(Date, "now").mockImplementation(() => (clock += 6_000));
    model(async function* () {
      yield "- one";
      yield " two";
      yield " three";
    });
    vi.stubGlobal("fetch", async () => Response.json({ id: "p1" }));
    const stages: { step: string }[] = [];
    const r = await runOnDevice({ version: "v1", preset: PRESET, input: { billLabel: "B", versionLabel: "O", text: long() }, onStage: (s) => stages.push(s) });
    expect(r.ok).toBe(true);
    const parts = new Set(stages.filter((s) => s.step === "part").map((s) => JSON.stringify(s))).size;
    expect(stages.filter((s) => s.step === "part").length).toBeGreaterThan(parts);
  });
});
