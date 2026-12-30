// POST /api/ai/generate's work (K-700, decision 0681): one answer, written by the reader's own model
// through their own key, shared with everyone once it is done.
//
// validate -> cache key -> a done answer is returned as it is, with no provider call and no key ->
// the daily limit -> claim the key (or wait for another request's claim) -> read the text -> stream
// from the provider to the reader as server-sent events -> check the output -> store it -> log it.
//
// The key is used for the one provider call and then dropped: it is never logged, stored, or put in
// an error (decision 0681). The Worker only waits on the network while it streams, so the request
// stays far below the Workers CPU limit (rule 24).
import type { ClientBase } from "pg";
import type { AiErrorKind, AiLogTask, AiSubjectKind } from "@kestrel/schema/ai";
import { asUser } from "@/lib/db";
import { withPublic } from "@/lib/data/public";
import { checkOutput, checkSource, type Checks } from "../checks";
import { voteFacts } from "../facts";
import { sha256Hex } from "../hash";
import {
  cacheKey,
  maxTokensFor,
  needsCompare,
  PRESET_VERSION,
  renderPrompt,
  TEMPERATURE,
  type Preset,
} from "../presets";
import { ADAPTERS, ProviderError, type KeyProvider, type ProviderErrorKind, type StreamEnd } from "../providers";
import { contextWindow } from "../providers/windows";
import { estimateTokens, planRead, READ_CEILING } from "../reading";
import { billTemplate, billWriter, READ_VERSION, type CallArgs, type WriteContext, type Writer } from "./readBill";
import { readSources, versionSource, type VersionSource } from "./source";
import {
  claim,
  claimState,
  dailyLimit,
  failOutput,
  findDone,
  finishOutput,
  KEY_TEST_LIMIT,
  logGeneration,
  isOldCut,
  settleGeneration,
  touchClaim,
  usedToday,
  type ClaimState,
  type OutputView,
} from "./store";

/** The request header that carries the reader's key, and the only place a key may arrive. */
export const KEY_HEADER = "x-ai-key";

/** A key as a provider issues one: printable ASCII with no spaces. */
export function isKey(v: unknown): v is string {
  return typeof v === "string" && /^[\x21-\x7e]{8,512}$/.test(v);
}

/** A message with any copy of `key` blanked, for the one place an error is logged. */
export function scrub(message: string, key: string | null): string {
  return key && key.length >= 4 ? message.split(key).join("[key]") : message;
}

const NO_STORE = { "cache-control": "no-store" };

export function json(status: number, data: unknown): Response {
  return Response.json(data, { status, headers: NO_STORE });
}

/** The answer shapes the routes send; K-692's panel reads them. */
export type GenerateAnswer = { cached: true; output: OutputView };
export type StreamDone = { output: OutputView };
export type StreamError = { kind: ProviderErrorKind | "no_text" | "internal" };
/** A long bill read in parts (decision 0899): sent as each part starts. */
export type StreamProgress = { part: number; parts: number };
export type RefusedAnswer = {
  /** plan_required: a workspace subject on a plan below Team (K-725). */
  /** aborted: the reader left before the run began; nothing was read or claimed. */
  error: "bad_request" | "not_found" | "no_text" | "key_required" | "limit_reached" | "busy" | "unauthorized" | "plan_required" | "aborted";
};

export type GenerateInput = {
  versionId: string;
  compareId: string | null;
  preset: Preset;
  provider: KeyProvider;
  model: string;
};

export type GenerateDeps = {
  userId: string;
  key: string | null;
  /** The reader's request: aborting it stops the provider call. */
  signal?: AbortSignal;
  fetch?: typeof fetch;
  /** Hand the stream's work to the Worker's waitUntil, so a closed tab still settles the claim. */
  background?: (p: Promise<unknown>) => void;
  /** How often and how long to wait for another request's claim (tests shorten them). */
  pollMs?: number;
  waitMs?: number;
  limit?: number;
  now?: () => number;
  /** How often a running answer renews its claim, and how often a notes call says it is alive (tests shorten them). */
  keepClaimMs?: number;
  aliveMs?: number;
};

/** The longest one provider call may stream before it is stopped (each part's call has its own). */
const CALL_MS = 120_000;
/** How often a running answer renews its claim, well inside CLAIM_SECONDS (store.ts). */
const KEEP_CLAIM_MS = 30_000;
/**
 * At most how often a notes call, which sends no words to the reader, says it is alive: well
 * inside the panel's 90-second no-progress stop (decision 0695).
 */
const ALIVE_MS = 5_000;
/** The most text an answer may hold; past it the call is stopped. */
const MAX_BODY = 100_000;

type Prepared = {
  src: VersionSource;
  compare: VersionSource | null;
  facts: { text: string; sha: string } | null;
  params: { temperature: number; max_tokens: number };
  key: string;
};

/** Everything the cache key needs, from stored rows only (no text read). */
async function prepare(input: GenerateInput): Promise<Prepared | RefusedAnswer> {
  if (needsCompare(input.preset.task) !== (input.compareId !== null)) return { error: "bad_request" };
  const loaded = await withPublic(async (client) => {
    const src = await versionSource(client, input.versionId);
    const compare = input.compareId ? await versionSource(client, input.compareId) : null;
    const facts = src && input.preset.task === "vote_outlook" ? await voteFacts(client, src.billId) : null;
    return { src, compare, facts };
  });
  const { src, compare } = loaded;
  if (!src || (input.compareId && (!compare || compare.billId !== src.billId || compare.versionId === src.versionId))) {
    return { error: "not_found" };
  }
  if (!src.textSha256 || (compare && !compare.textSha256)) return { error: "no_text" };
  const facts = loaded.facts ? { text: loaded.facts.text, sha: await sha256Hex(loaded.facts.text) } : null;
  const params = { temperature: TEMPERATURE, max_tokens: maxTokensFor(input.preset) };
  const key = await cacheKey({
    textSha256: src.textSha256,
    compareSha256: compare?.textSha256 ?? null,
    factsSha256: facts?.sha ?? null,
    preset: input.preset,
    provider: input.provider,
    model: input.model,
    params,
  });
  return { src, compare, facts, params, key };
}

export function refused(r: RefusedAnswer): Response {
  const status = {
    bad_request: 400,
    not_found: 404,
    no_text: 409,
    key_required: 400,
    limit_reached: 429,
    busy: 503,
    unauthorized: 401,
    plan_required: 403,
    aborted: 499,
  };
  return json(status[r.error], r);
}

const sleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve) => {
    const t = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(t);
      resolve();
    });
  });

/** Answer one generate request. */
export async function generate(input: GenerateInput, deps: GenerateDeps): Promise<Response> {
  const now = deps.now ?? Date.now;
  const prep = await prepare(input);
  if ("error" in prep) return refused(prep);
  const { src, compare, facts, params } = prep;

  // An answer cut at the former 48,000-character cap (decision 0899) is out of date: its key's new
  // answer lives under a second key, and the old row is left as it is.
  const found = await asUser(
    deps.userId,
    async (_db, c) => {
      const first = await findDone(c, prep.key);
      if (!first || !isOldCut(first)) return { key: prep.key, hit: first };
      const key = await rereadKey(prep.key);
      return { key, hit: await findDone(c, key) };
    },
    { readOnly: true },
  );
  if (found.hit) return json(200, { cached: true, output: found.hit } satisfies GenerateAnswer);
  if (!isKey(deps.key)) return refused({ error: "key_required" });
  const apiKey = deps.key;
  const key = found.key;
  // Neither the text nor a claim for a reader who has left or is at the daily limit. The claim
  // checks the limit again in its own transaction, which is what holds.
  if (deps.signal?.aborted) return refused({ error: "aborted" });
  const limited = await deps_tx(deps, (c) =>
    refuseIfLimited(c, deps, { provider: input.provider, model: input.model, task: input.preset.task, subjectKind: "bill_version" }),
  );
  if (limited) return refused({ error: "limit_reached" });

  // The text, read once (one query, both versions for "What changed") up to the ceiling, then sent
  // whole or in parts as the model's window allows (decision 0899).
  const ceiling = compare ? Math.floor(READ_CEILING / 2) : READ_CEILING;
  const refs = [{ billId: src.billId, versionId: src.versionId }, ...(compare ? [{ billId: compare.billId, versionId: compare.versionId }] : [])];
  const [text, earlier = null] = await withPublic((client) => readSources(client, refs, ceiling));
  if (!text || (compare && !earlier)) return refused({ error: "no_text" });
  const empty = renderPrompt(input.preset, {
    billLabel: src.billLabel,
    versionLabel: src.versionLabel,
    text: "",
    compare: compare ? { versionLabel: compare.versionLabel, text: "" } : null,
    facts: facts?.text ?? null,
  });
  const window = contextWindow(input.provider, input.model);
  const promptChars = empty.system.length + empty.user.length;
  const plan = planRead({ window, promptChars, maxTokens: params.max_tokens, textChars: text.inputChars + (earlier?.inputChars ?? 0) });
  const read = {
    preset: input.preset,
    billLabel: src.billLabel,
    current: { role: "current" as const, versionLabel: src.versionLabel, text: text.text },
    earlier: compare && earlier ? { role: "earlier" as const, versionLabel: compare.versionLabel, text: earlier.text } : null,
    facts: facts?.text ?? null,
    plan,
    freeTokens: Math.floor(window * 0.9) - 1_000 - estimateTokens(promptChars) - params.max_tokens,
    params,
  };
  // The checks run against everything read, whichever way it was sent.
  const source = checkSource({
    billLabel: src.billLabel,
    versionLabel: src.versionLabel,
    text: text.text,
    compare: compare && earlier ? { versionLabel: compare.versionLabel, text: earlier.text } : null,
  });
  return claimAndStream(
    {
      provider: input.provider,
      model: input.model,
      task: input.preset.task,
      subjectKind: "bill_version",
      tx: (fn, options) => asUser(deps.userId, (_db, c) => fn(c), options),
      claim: (c) =>
        claim(c, {
          ...input.preset,
          cacheKey: key,
          billId: src.billId,
          versionId: src.versionId,
          compareVersionId: compare?.versionId ?? null,
          presetVersion: PRESET_VERSION,
          provider: input.provider,
          model: input.model,
          params: { ...params, read: READ_VERSION, parts: plan.mode === "whole" ? 1 : null },
          promptTemplate: billTemplate(read, plan.mode === "parts"),
          textSha256: src.textSha256!,
          inputChars: text.inputChars + (earlier?.inputChars ?? 0),
          textChars: text.textChars + (earlier?.textChars ?? 0),
          truncated: text.truncated || (earlier?.truncated ?? false),
        }),
      state: (c) => claimState(c, key),
      find: (c) => findDone(c, key),
      check: (body) => checkOutput(body, input.preset, source),
      prompt: { system: "", user: "" },
      params,
      write: billWriter(read),
    },
    deps,
    apiKey,
    now,
  );
}

/**
 * One claimed answer's run, for a bill version or another subject: everything after the cache
 * miss and the key check. The daily limit (shared by every subject), the claim (or a wait for
 * another request's), the log row, and the streamed provider call.
 */
export type ClaimedRun<T> = {
  provider: KeyProvider;
  model: string;
  task: AiLogTask;
  subjectKind: AiSubjectKind;
  /** One transaction as the user: asUser, or inWorkspace for a workspace subject. */
  tx: <R>(fn: (c: ClientBase) => Promise<R>, options?: { readOnly?: boolean }) => Promise<R>;
  claim: (c: ClientBase) => Promise<string | null>;
  state: (c: ClientBase) => Promise<ClaimState<T>>;
  find: (c: ClientBase) => Promise<T | null>;
  /** The output checks: they flag, never edit. */
  check: (body: string) => Checks;
  prompt: { system: string; user: string };
  params: { temperature: number; max_tokens: number };
  /** Writes the answer in more than one call (a bill read in parts); else one call of `prompt`. */
  write?: Writer;
};

/** The key of an answer that replaces one cut at the former cap (decision 0899). */
export async function rereadKey(key: string): Promise<string> {
  return sha256Hex(`${key}\nread=whole`);
}

/** The user's own transaction, for a bill answer. */
function deps_tx<R>(deps: GenerateDeps, fn: (c: ClientBase) => Promise<R>): Promise<R> {
  return asUser(deps.userId, (_db, c) => fn(c));
}

/** True, with a "limited" log row, when the user has no generation left today. */
async function refuseIfLimited(
  c: ClientBase,
  deps: GenerateDeps,
  run: Pick<ClaimedRun<unknown>, "provider" | "model" | "task" | "subjectKind">,
): Promise<boolean> {
  const used = await usedToday(c, deps.userId);
  if (used.generations < (deps.limit ?? dailyLimit(process.env, used.plan))) return false;
  await logGeneration(c, {
    userId: deps.userId,
    provider: run.provider,
    model: run.model,
    task: run.task,
    status: "limited",
    errorKind: "limit_reached",
    subjectKind: run.subjectKind,
  });
  return true;
}

export async function claimAndStream<T>(run: ClaimedRun<T>, deps: GenerateDeps, apiKey: string, now: () => number): Promise<Response> {
  const waitUntil = now() + (deps.waitMs ?? 60_000);
  for (;;) {
    if (deps.signal?.aborted) return refused({ error: "aborted" });
    const got = await run.tx(async (c) => {
      if (await refuseIfLimited(c, deps, run)) return "limited" as const;
      const outputId = await run.claim(c);
      if (!outputId) return null;
      // Written now as unfinished, so the claim counts at once and a lost Worker leaves a true record.
      const logId = await logGeneration(c, {
        userId: deps.userId,
        outputId,
        provider: run.provider,
        model: run.model,
        task: run.task,
        status: "failed",
        errorKind: "interrupted",
        subjectKind: run.subjectKind,
      });
      return { outputId, logId };
    });
    if (got === "limited") return refused({ error: "limit_reached" });
    if (got) return streamAnswer(run, deps, apiKey, got, now);
    // Another request holds the claim: wait for its answer instead of paying for a second one.
    for (;;) {
      if (deps.signal?.aborted || now() >= waitUntil) return refused({ error: "busy" });
      await sleep(deps.pollMs ?? 1000, deps.signal);
      const state = await run.tx((c) => run.state(c), { readOnly: true });
      if (state.state === "done") return json(200, { cached: true, output: state.output });
      if (state.state === "free") break;
    }
  }
}

/**
 * The calls a run may make: each with its own CALL_MS limit, all stopped by the run's `signal`.
 * `progress` sends a "progress" event; a notes call, whose words the reader never sees, sends an
 * "alive" event at most every ALIVE_MS as its words arrive, so the panel knows it is working.
 */
function callContext<T>(
  run: ClaimedRun<T>,
  deps: GenerateDeps,
  apiKey: string,
  signal: AbortSignal,
  send: (event: string, data: unknown) => void,
): WriteContext {
  async function* stream(a: CallArgs): AsyncGenerator<string, StreamEnd, void> {
    const own = new AbortController();
    const stop = () => own.abort();
    signal.addEventListener("abort", stop);
    const timer = setTimeout(stop, CALL_MS);
    try {
      if (signal.aborted) throw new ProviderError("aborted");
      return yield* ADAPTERS[run.provider]({
        key: apiKey,
        model: run.model,
        system: a.system,
        user: a.user,
        maxTokens: a.maxTokens,
        temperature: run.params.temperature,
        signal: own.signal,
        fetch: deps.fetch,
      });
    } finally {
      clearTimeout(timer);
      signal.removeEventListener("abort", stop);
    }
  }
  const aliveMs = deps.aliveMs ?? ALIVE_MS;
  let alive = Date.now();
  return {
    stream,
    signal,
    async call(a) {
      const s = stream(a);
      const pieces: string[] = [];
      let step = await s.next();
      while (!step.done) {
        pieces.push(step.value);
        if (Date.now() - alive >= aliveMs) {
          alive = Date.now();
          send("alive", {});
        }
        step = await s.next();
      }
      return { text: pieces.join(""), end: step.value };
    },
    progress: (part, parts) => send("progress", { part, parts } satisfies StreamProgress),
    writing: (parts) => send("writing", { parts }),
  };
}

function streamAnswer<T>(
  run: ClaimedRun<T>,
  deps: GenerateDeps,
  apiKey: string,
  ids: { outputId: string; logId: string },
  now: () => number,
): Response {
  const { prompt, params } = run;
  const abort = new AbortController();
  const stop = () => abort.abort();
  deps.signal?.addEventListener("abort", stop);
  // A signal that fired before the listener was added fires no event: check it, so the run stops
  // before any call and releases its claim.
  if (deps.signal?.aborted) abort.abort();
  const encoder = new TextEncoder();
  let open = true;
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const send = (event: string, data: unknown) => {
    if (!open) return;
    try {
      controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
    } catch {
      open = false;
    }
  };

  const work = async () => {
    const started = now();
    let firstToken: number | null = null;
    let body = "";
    // The claim is renewed all through the run, every call included, until it settles.
    const keep = setInterval(() => {
      void run.tx((c) => touchClaim(c, ids.outputId)).catch(() => undefined);
    }, deps.keepClaimMs ?? KEEP_CLAIM_MS);
    try {
      const ctx = callContext(run, deps, apiKey, abort.signal, send);
      const stream = run.write ? run.write(ctx) : ctx.stream({ system: prompt.system, user: prompt.user, maxTokens: params.max_tokens });
      let step = await stream.next();
      while (!step.done) {
        firstToken ??= now() - started;
        body += step.value;
        send("delta", { text: step.value });
        if (body.length > MAX_BODY) {
          abort.abort();
          throw new ProviderError("provider_error");
        }
        step = await stream.next();
      }
      const end: StreamEnd & { params?: Record<string, unknown>; promptTemplate?: string } = step.value;
      const checks = run.check(body);
      // An empty answer is a failed call, never a cached one.
      if (!checks.nonEmpty) throw new ProviderError("provider_error");
      const msTotal = now() - started;
      const output = await run.tx(async (c) => {
        await finishOutput(c, ids.outputId, {
          model: end.model,
          inputTokens: end.inputTokens,
          outputTokens: end.outputTokens,
          msFirstToken: firstToken,
          msTotal,
          finishReason: end.finishReason,
          checks,
          body,
          params: end.params,
          promptTemplate: end.promptTemplate,
        });
        await settleGeneration(c, ids.logId, {
          status: "done",
          errorKind: null,
          msTotal,
          inputTokens: end.inputTokens,
          outputTokens: end.outputTokens,
          model: end.model,
        });
        return run.find(c);
      });
      if (!output) throw new Error("finished answer not found");
      send("done", { output });
    } catch (error) {
      const kind: ProviderErrorKind | "internal" =
        error instanceof ProviderError ? error.kind : abort.signal.aborted ? "aborted" : "internal";
      if (kind === "internal") {
        // The one log line of this route: our own message, with the key blanked out in any case.
        console.error("ai generate failed:", scrub(error instanceof Error ? `${error.name}: ${error.message}` : "error", apiKey));
      }
      const errorKind: AiErrorKind = kind === "internal" ? "provider_error" : kind;
      await run.tx(async (c) => {
        await failOutput(c, ids.outputId);
        await settleGeneration(c, ids.logId, {
          status: kind === "key_rejected" ? "rejected" : "failed",
          errorKind,
          msTotal: now() - started,
        });
      }).catch(() => undefined);
      send("error", { kind } satisfies StreamError);
    } finally {
      clearInterval(keep);
      deps.signal?.removeEventListener("abort", stop);
      if (open) {
        open = false;
        try {
          controller.close();
        } catch {
          // The reader already went away.
        }
      }
    }
  };

  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c;
      const pending = work();
      deps.background?.(pending);
    },
    cancel() {
      open = false;
      abort.abort();
    },
  });
  return new Response(body, {
    status: 200,
    headers: { "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-store", "x-accel-buffering": "no" },
  });
}

/**
 * POST /api/ai/test-key's work: the smallest call the provider takes (a few output tokens), to say
 * whether the key works. Outside the daily limit, but at most KEY_TEST_LIMIT a day. Stores nothing
 * but one log row with no output.
 */
export async function testKey(
  provider: KeyProvider,
  model: string,
  deps: Pick<GenerateDeps, "userId" | "key" | "signal" | "fetch" | "now">,
): Promise<Response> {
  if (!isKey(deps.key)) return refused({ error: "key_required" });
  const apiKey = deps.key;
  const now = deps.now ?? Date.now;
  const allowed = await asUser(deps.userId, async (_db, c) => (await usedToday(c, deps.userId)).keyTests < KEY_TEST_LIMIT);
  if (!allowed) return refused({ error: "limit_reached" });
  const started = now();
  let kind: ProviderErrorKind | null = null;
  let model_ = model;
  let tokens: { inputTokens: number | null; outputTokens: number | null } = { inputTokens: null, outputTokens: null };
  try {
    const stream = ADAPTERS[provider]({
      key: apiKey,
      model,
      system: "Reply with the single word OK.",
      user: "OK?",
      maxTokens: 5,
      temperature: 0,
      signal: deps.signal,
      fetch: deps.fetch,
    });
    let step = await stream.next();
    while (!step.done) step = await stream.next();
    model_ = step.value.model;
    tokens = { inputTokens: step.value.inputTokens, outputTokens: step.value.outputTokens };
  } catch (error) {
    kind = error instanceof ProviderError ? error.kind : "provider_error";
  }
  await asUser(deps.userId, (_db, c) =>
    logGeneration(c, {
      userId: deps.userId,
      provider,
      model: model_,
      task: "key_test",
      status: kind === null ? "done" : kind === "key_rejected" ? "rejected" : "failed",
      errorKind: kind,
      msTotal: now() - started,
      ...tokens,
    }),
  );
  return json(200, kind === null ? { ok: true, model: model_ } : { ok: false, kind });
}
