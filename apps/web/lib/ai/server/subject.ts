// The /api/ai/* routes' work for subjects other than bill versions (K-725, decision 0702). Each
// route still takes `version` (and `compare`) for a bill exactly as before; `subject=<kind>:<id>`,
// plus `ws=<slug>` for a workspace's insights, comes here.
//
// A public subject (a person, committee, roll call, dashboard, trend, or district map) works like a
// bill: its facts are read on a public connection (withPublic), a key's answer goes to the shared
// public cache, and an on-device answer stays private to its owner.
//
// A workspace subject (ws_insights) needs a session, a membership read through lib/db's workspace
// helper (inWorkspace: rule 16, with row-level security behind it: rule 15), and a Team or Firm
// plan. Its facts are read inside that workspace's transaction, so a client guest's facts and
// answers are their own client's only; its answers are `workspace` rows, shared with the members
// who may read them; and nothing about it is cacheable outside the reader's browser.
import { NotFound, asUser, inWorkspace, type WorkspaceTx } from "@/lib/db";
import { withPublic } from "@/lib/data/public";
import type { AiOutputFact } from "@kestrel/schema/ai";
import type { ClientBase } from "pg";
import { checkFactsOutput } from "../checks";
import { sha256Hex } from "../hash";
import { TEMPERATURE } from "../presets";
import type { KeyProvider } from "../providers";
import { factsBuilder, type BuiltFacts } from "../subjects/facts";
import {
  isWorkspaceSlug,
  parseSubjectParam,
  parseSubjectPreset,
  renderSubjectPrompt,
  subjectCacheKey,
  subjectCheckSource,
  subjectMaxTokens,
  subjectPresetVersion,
  tasksFor,
  type SubjectPreset,
  type SubjectPromptInput,
  type SubjectRef,
} from "../subjects/presets";
import { claimAndStream, isKey, json, refused, type GenerateDeps, type RefusedAnswer } from "./generate";
import {
  claimStateOf,
  claimSubject,
  dailyLimit,
  findSubjectDone,
  logGeneration,
  readSubjectOutputs,
  storeSubjectPrivate,
  usedToday,
  type SubjectOutputView,
} from "./store";

/** The plans whose workspaces have insights, and so insights answers (spec section 11). */
export function hasInsights(plan: string): boolean {
  return plan === "team" || plan === "firm";
}

/** A subject request: the subject, and the workspace a workspace subject is asked in. */
export type SubjectAsk = { ref: SubjectRef; ws: string | null };

/**
 * The subject a request names, or null when it is malformed: an unknown kind or id, a workspace
 * subject without `ws`, or a public one with it. `bill_version` is the caller's to map to the
 * version path, so it is returned as is.
 */
export function readSubject(subject: unknown, ws: unknown): SubjectAsk | { kind: "bill_version"; id: string } | null {
  const ref = parseSubjectParam(subject);
  if (!ref) return null;
  if (ref.kind === "bill_version") return ws === null || ws === undefined || ws === "" ? ref : null;
  const wsSlug = ws === undefined || ws === "" ? null : ws;
  if (ref.kind === "ws_insights") return isWorkspaceSlug(wsSlug) ? { ref, ws: wsSlug } : null;
  return wsSlug === null ? { ref, ws: null } : null;
}

/**
 * The workspace scope an answer is in: the workspace, the client a guest is limited to, and the
 * read-only transaction a facts builder reads it through (K-729).
 */
type Scope = { id: string; slug: string; name: string; clientId: string | null; tx: WorkspaceTx };

function scopeOf(tx: WorkspaceTx): Scope {
  return {
    id: tx.ws.id,
    slug: tx.ws.slug,
    name: tx.ws.name,
    clientId: tx.ws.role === "guest" ? tx.ws.clientId : null,
    tx,
  };
}

/**
 * Run `fn` inside the workspace a workspace subject names, as `userId`. Not found when the user is
 * no member (an outsider cannot tell a private workspace from a missing one) or the subject's
 * workspace is another one; plan_required below Team.
 */
async function inSubjectWorkspace<T>(
  userId: string,
  ask: SubjectAsk,
  fn: (tx: WorkspaceTx, scope: Scope) => Promise<T>,
  options: { readOnly?: boolean } = {},
): Promise<T | RefusedAnswer> {
  try {
    return await inWorkspace(
      userId,
      ask.ws!,
      async (tx): Promise<T | RefusedAnswer> => {
        if (tx.ws.id !== ask.ref.base) return { error: "not_found" };
        if (!hasInsights(tx.ws.plan)) return { error: "plan_required" };
        return fn(tx, scopeOf(tx));
      },
      options,
    );
  } catch (error) {
    if (error instanceof NotFound) return { error: "not_found" };
    throw error;
  }
}

function isRefusal(v: unknown): v is RefusedAnswer {
  return typeof v === "object" && v !== null && "error" in v && Object.keys(v).length === 1;
}

/** One transaction as the user, in the subject's workspace when it has one. */
function txFor(userId: string, ask: SubjectAsk) {
  return <R>(fn: (c: ClientBase) => Promise<R>, options: { readOnly?: boolean } = {}): Promise<R> =>
    ask.ws
      ? inWorkspace(userId, ask.ws, (tx) => {
          if (tx.ws.id !== ask.ref.base || !hasInsights(tx.ws.plan)) throw new NotFound("workspace");
          return fn(tx.client);
        }, options)
      : asUser(userId, (_db, c) => fn(c), options);
}

/**
 * The subject's facts, from its kind's builder: on a public connection, or inside the workspace.
 * Not found when the kind has no builder yet (K-726) or the builder finds no such subject.
 */
async function loadFacts(userId: string, ask: SubjectAsk): Promise<{ built: BuiltFacts; scope: Scope | null } | RefusedAnswer> {
  const builder = factsBuilder(ask.ref.kind);
  if (!builder) return { error: "not_found" };
  if (!ask.ws) {
    const built = await withPublic((c) => builder(c, ask.ref.id, { ref: ask.ref, workspace: null }));
    return built ? { built, scope: null } : { error: "not_found" };
  }
  const got = await inSubjectWorkspace(
    userId,
    ask,
    async (tx, scope) => {
      const built = await builder(tx.client, ask.ref.id, { ref: ask.ref, workspace: scope });
      return built ? { built, scope } : ({ error: "not_found" } as RefusedAnswer);
    },
    { readOnly: true },
  );
  return got;
}

function promptInput(built: BuiltFacts): SubjectPromptInput {
  return { label: built.label, facts: { text: built.text, facts: built.facts, asOf: built.asOf } };
}

/** The most facts one answer keeps, and the most characters one fact's text may have (K-727). */
export const MAX_STORED_FACTS = 200;
export const MAX_FACT_TEXT = 400;

/** The facts' links as stored: only their text and a same-site path (K-727). */
function outputFacts(facts: readonly { text: string; href?: string }[]): AiOutputFact[] {
  return facts.map((f) => (f.href ? { text: f.text, href: f.href } : { text: f.text }));
}

/**
 * The facts a browser sends back with its on-device answer, which are the ones the model saw.
 * Null when it sent none; "bad" when the shape is wrong. Only a text and a same-site path are kept.
 */
export function readSentFacts(raw: unknown): AiOutputFact[] | null | "bad" {
  if (raw === undefined) return null;
  if (!Array.isArray(raw) || raw.length > MAX_STORED_FACTS) return "bad";
  const out: AiOutputFact[] = [];
  for (const item of raw) {
    if (typeof item !== "object" || item === null) return "bad";
    const { text, href } = item as { text?: unknown; href?: unknown };
    if (typeof text !== "string" || text.length === 0 || text.length > MAX_FACT_TEXT) return "bad";
    if (href === undefined) {
      out.push({ text });
      continue;
    }
    if (typeof href !== "string" || !href.startsWith("/") || href.startsWith("//")) return "bad";
    out.push({ text, href });
  }
  return out;
}

export type SubjectGenerateInput = SubjectAsk & { preset: SubjectPreset; provider: KeyProvider; model: string };

/** POST /api/ai/generate for a subject: as for a bill, with the subject's facts as the text. */
export async function generateSubject(input: SubjectGenerateInput, deps: GenerateDeps): Promise<Response> {
  const now = deps.now ?? Date.now;
  const loaded = await loadFacts(deps.userId, input);
  if (isRefusal(loaded)) return refused(loaded);
  const { built, scope } = loaded;
  const facts = promptInput(built);
  const factsSha256 = await sha256Hex(built.text);
  const params = { temperature: TEMPERATURE, max_tokens: subjectMaxTokens(input.preset) };
  const key = await subjectCacheKey({
    subject: input.ref,
    factsSha256,
    preset: input.preset,
    provider: input.provider,
    model: input.model,
    params,
    workspaceId: scope?.id ?? null,
    clientId: scope?.clientId ?? null,
  });
  const tx = txFor(deps.userId, input);
  const hit = await tx((c) => findSubjectDone(c, key), { readOnly: true });
  if (hit) return json(200, { cached: true, output: hit });
  if (!isKey(deps.key)) return refused({ error: "key_required" });
  const apiKey = deps.key;
  const prompt = renderSubjectPrompt(input.preset, facts);
  const source = subjectCheckSource(facts);
  const kind = input.ref.kind;
  return claimAndStream<SubjectOutputView>(
    {
      provider: input.provider,
      model: input.model,
      task: input.preset.task,
      subjectKind: kind,
      tx,
      claim: (c) =>
        claimSubject(c, {
          ...input.preset,
          cacheKey: key,
          kind,
          subjectId: input.ref.id,
          factsSha256,
          factsAsOf: built.asOf,
          facts: outputFacts(built.facts),
          presetVersion: subjectPresetVersion(kind),
          provider: input.provider,
          model: input.model,
          params,
          promptTemplate: prompt.template,
          inputChars: built.text.length,
          textChars: built.text.length,
          truncated: false,
          workspace: scope ? { id: scope.id, clientId: scope.clientId } : null,
        }),
      state: (c) => claimStateOf(c, key, scope ? "workspace" : "public", findSubjectDone),
      find: (c) => findSubjectDone(c, key),
      check: (body) => checkFactsOutput(body, input.preset.length, source),
      prompt,
      params,
    },
    deps,
    apiKey,
    now,
  );
}

/** The longest on-device answer Kestrel stores (as for a bill). */
const MAX_PRIVATE_BODY = 20_000;

const int = (v: unknown, max: number) => (typeof v === "number" && Number.isInteger(v) && v >= 0 && v <= max ? v : null);

/** POST /api/ai/private for a subject: an on-device answer, its owner's alone. */
export async function storeSubjectOnDevice(b: Record<string, unknown>, ask: SubjectAsk, deps: { userId: string; limit?: number }): Promise<Response> {
  const preset = parseSubjectPreset(b, ask.ref);
  const sentFacts = readSentFacts(b.facts);
  const model = b.model;
  const body = b.body;
  if (
    sentFacts === "bad" ||
    !preset ||
    typeof model !== "string" ||
    !/^[\x20-\x7e]{1,120}$/.test(model) ||
    model.trim() !== model ||
    typeof body !== "string" ||
    body.trim() === "" ||
    body.length > MAX_PRIVATE_BODY
  ) {
    return json(400, { error: "bad_request" });
  }
  const loaded = await loadFacts(deps.userId, ask);
  if (isRefusal(loaded)) return refused(loaded);
  const { built, scope } = loaded;
  const facts = promptInput(built);
  const factsSha256 = await sha256Hex(built.text);
  const temperature = typeof b.temperature === "number" && b.temperature >= 0 && b.temperature <= 2 ? b.temperature : null;
  const key = await subjectCacheKey({
    subject: ask.ref,
    factsSha256,
    preset,
    provider: "on_device",
    model,
    params: { temperature: temperature ?? 0, max_tokens: 0 },
    workspaceId: scope?.id ?? null,
    clientId: scope?.clientId ?? null,
    ownerUserId: deps.userId,
  });
  const prompt = renderSubjectPrompt(preset, facts);
  const checks = checkFactsOutput(body, preset.length, subjectCheckSource(facts));
  const msTotal = int(b.msTotal, 3_600_000);
  const kind = ask.ref.kind;
  return txFor(deps.userId, ask)(async (c) => {
    const used = await usedToday(c, deps.userId);
    if (used.generations >= (deps.limit ?? dailyLimit(process.env, used.plan))) {
      await logGeneration(c, { userId: deps.userId, provider: "on_device", model, task: preset.task, status: "limited", errorKind: "limit_reached", subjectKind: kind });
      return json(429, { error: "limit_reached" });
    }
    const id = await storeSubjectPrivate(c, deps.userId, {
      ...preset,
      cacheKey: key,
      kind,
      subjectId: ask.ref.id,
      factsSha256,
      factsAsOf: built.asOf,
      facts: sentFacts ?? outputFacts(built.facts),
      presetVersion: subjectPresetVersion(kind),
      model,
      params: temperature === null ? {} : { temperature },
      promptTemplate: prompt.template,
      inputChars: int(b.inputChars, 1_000_000) ?? built.text.length,
      textChars: built.text.length,
      truncated: typeof b.truncated === "boolean" ? b.truncated : false,
      msFirstToken: int(b.msFirstToken, 3_600_000),
      msTotal,
      finishReason: typeof b.finishReason === "string" ? b.finishReason.slice(0, 40) : null,
      checks,
      body,
      workspace: scope ? { id: scope.id, clientId: scope.clientId } : null,
    });
    await logGeneration(c, { userId: deps.userId, outputId: id, provider: "on_device", model, task: preset.task, status: "done", msTotal, subjectKind: kind });
    return json(200, { id, checks });
  });
}

/** What GET /api/ai/input returns for a subject: what the browser's model writes from. */
export type SubjectInputAnswer = SubjectPromptInput & { task: string };

/** GET /api/ai/input for a subject: its facts, for Chrome's built-in model. Calls no model. */
export async function subjectInput(ask: SubjectAsk, task: unknown, userId: string): Promise<Response> {
  if (typeof task !== "string" || !(tasksFor(ask.ref.kind) as string[]).includes(task)) return json(400, { error: "bad_request" });
  const loaded = await loadFacts(userId, ask);
  if (isRefusal(loaded)) return refused(loaded);
  return json(200, { task, ...promptInput(loaded.built) } satisfies SubjectInputAnswer);
}

export type SubjectOutputsAnswer = { outputs: SubjectOutputView[] };

/**
 * GET /api/ai/outputs for a subject: one indexed read (ai_outputs_subject). A workspace subject's
 * answers are read inside the workspace as its member; never with no session.
 */
export async function subjectOutputs(
  ask: SubjectAsk,
  preset: SubjectPreset,
  userId: string | null,
): Promise<{ outputs: SubjectOutputView[] } | RefusedAnswer> {
  const base = { kind: ask.ref.kind, subjectId: ask.ref.id, preset };
  if (!ask.ws) {
    const outputs = userId
      ? await asUser(userId, (_db, c) => readSubjectOutputs(c, { ...base, workspace: null }, userId), { readOnly: true })
      : await withPublic((c) => readSubjectOutputs(c, { ...base, workspace: null }, null));
    return { outputs };
  }
  if (!userId) return { error: "unauthorized" };
  const got = await inSubjectWorkspace(
    userId,
    ask,
    async (tx, scope) => ({
      outputs: await readSubjectOutputs(tx.client, { ...base, workspace: { id: scope.id, clientId: scope.clientId } }, userId),
    }),
    { readOnly: true },
  );
  return got;
}
