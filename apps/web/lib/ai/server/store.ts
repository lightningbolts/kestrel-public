// Reads and writes of app.ai_outputs and app.ai_generations (K-700, decision 0681). Every call runs
// inside a transaction lib/db opened (asUser), so row-level security binds it; the queries also
// name the user or visibility themselves, so a missing policy and a missing filter would both have
// to fail before a row leaks (rules 15 and 16).
import type { ClientBase } from "pg";
import {
  AI_TASKS,
  type AiErrorKind,
  type AiLogStatus,
  type AiLogTask,
  type AiMode,
  type AiOutputFact,
  type AiProvider,
  type AiSubjectKind,
  type AiSubjectTask,
  type AiVisibility,
} from "@kestrel/schema/ai";
import type { Checks } from "../checks";
import type { Preset } from "../presets";

/** One answer as the routes return it. Never the owner's id or the cache key. */
export type OutputView = Preset & {
  id: string;
  versionId: string;
  compareVersionId: string | null;
  presetVersion: string;
  provider: AiProvider;
  mode: AiMode;
  model: string;
  params: Record<string, unknown>;
  promptTemplate: string;
  textSha256: string;
  inputChars: number;
  textChars: number;
  truncated: boolean;
  inputTokens: number | null;
  outputTokens: number | null;
  msFirstToken: number | null;
  msTotal: number | null;
  finishReason: string | null;
  checks: Partial<Checks>;
  body: string;
  visibility: "public" | "private";
  servedCount: number;
  lastServedAt: string | null;
  createdAt: string;
  /**
   * An answer cut at the former 48,000-character cap (decision 0899): kept and listed, never
   * served for a new request. Only bill answers carry it.
   */
  stale?: boolean;
};

/** SQL: a stored answer cut at the former cap, from before answers recorded how they read (params.read). */
const OLD_CUT = `(o.truncated and not (o.params ? 'read'))`;

export { isOldCut } from "../reading";

const VIEW = `o.id, o.version_id as "versionId", o.compare_version_id as "compareVersionId", o.task, o.audience,
  o.length, o.format, o.language, o.preset_version as "presetVersion", o.provider, o.mode, o.model, o.params,
  o.prompt_template as "promptTemplate", o.text_sha256 as "textSha256", o.input_chars as "inputChars",
  o.text_chars as "textChars", o.truncated, o.input_tokens as "inputTokens", o.output_tokens as "outputTokens",
  o.ms_first_token as "msFirstToken", o.ms_total as "msTotal", o.finish_reason as "finishReason", o.checks, o.body,
  o.visibility, o.served_count as "servedCount", o.last_served_at as "lastServedAt", o.created_at as "createdAt",
  ${OLD_CUT} as stale`;

export type OutputQuery = { versionId: string; compareId: string | null; preset: Preset };

/**
 * The done answers for one version and preset: the newest public answer of each provider and
 * model, and, for a signed-in reader, the newest of their own private answers of each model. An
 * answer cut at the former cap is its own group (decision 0899), so a newer answer from the same
 * model never hides it from the reader.
 */
export async function readOutputs(client: ClientBase, q: OutputQuery, userId: string | null): Promise<OutputView[]> {
  const { rows } = await client.query<OutputView>(
    `select * from (
       select distinct on (o.visibility, o.provider, o.model, ${OLD_CUT}) ${VIEW}
         from app.ai_outputs o
        where o.version_id = $1 and o.compare_version_id is not distinct from $2
          and o.task = $3 and o.audience = $4 and o.length = $5 and o.format = $6 and o.language = $7
          and o.status = 'done'
          and (o.visibility = 'public' or (o.owner_user_id = $8::uuid and $8::uuid is not null))
        order by o.visibility, o.provider, o.model, ${OLD_CUT}, o.created_at desc) x
      order by x.visibility = 'private' desc, x.stale, x."createdAt" desc
      limit 20`,
    [q.versionId, q.compareId, q.preset.task, q.preset.audience, q.preset.length, q.preset.format, q.preset.language, userId],
  );
  return rows.map(clean);
}

/** Dates as ISO strings, so a JSON answer and a test read the same thing. */
function clean(r: OutputView): OutputView {
  const iso = (d: unknown) => (d instanceof Date ? d.toISOString() : (d as string | null));
  return { ...r, createdAt: iso(r.createdAt)!, lastServedAt: iso(r.lastServedAt) };
}

/** Bump the served count of these answers (one statement; app.ai_served checks who may). */
export async function markServed(client: ClientBase, ids: string[]): Promise<void> {
  if (ids.length > 0) await client.query("select app.ai_served($1::uuid[])", [ids]);
}

/** The done public answer with this cache key, or null. */
export async function findDone(client: ClientBase, cacheKey: string): Promise<OutputView | null> {
  const { rows } = await client.query<OutputView>(
    `select ${VIEW} from app.ai_outputs o where o.cache_key = $1 and o.status = 'done' and o.visibility = 'public'`,
    [cacheKey],
  );
  return rows[0] ? clean(rows[0]) : null;
}

/** How long a claim holds before another request may take it over. */
export const CLAIM_SECONDS = 90;

export type ClaimRow = Preset & {
  cacheKey: string;
  billId: string;
  versionId: string;
  compareVersionId: string | null;
  presetVersion: string;
  provider: Exclude<AiProvider, "on_device">;
  model: string;
  params: Record<string, unknown>;
  promptTemplate: string;
  textSha256: string;
  inputChars: number;
  textChars: number;
  truncated: boolean;
};

/**
 * Claim the answer for this cache key: a pending row, new, or taken over from a failed attempt or
 * a claim older than CLAIM_SECONDS. Returns the row's id, or null when another request holds a
 * fresh claim or the answer is already done.
 */
export async function claim(client: ClientBase, r: ClaimRow): Promise<string | null> {
  const { rows } = await client.query<{ id: string }>(
    `insert into app.ai_outputs (cache_key, bill_id, version_id, compare_version_id, task, audience, length, format,
       language, preset_version, provider, mode, model, params, prompt_template, text_sha256, input_chars, text_chars,
       truncated, status, claimed_at, visibility)
     values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, 'byok', $12, $13, $14, $15, $16, $17, $18, 'pending', now(), 'public')
     on conflict (cache_key) do update set
       status = 'pending', claimed_at = now(), model = excluded.model, params = excluded.params,
       prompt_template = excluded.prompt_template, text_sha256 = excluded.text_sha256,
       input_chars = excluded.input_chars, text_chars = excluded.text_chars, truncated = excluded.truncated,
       body = '', checks = '{}'::jsonb, input_tokens = null, output_tokens = null, ms_first_token = null,
       ms_total = null, finish_reason = null
     where ai_outputs.status = 'failed'
        or (ai_outputs.status = 'pending' and ai_outputs.claimed_at < now() - make_interval(secs => ${CLAIM_SECONDS}))
     returning id`,
    [
      r.cacheKey, r.billId, r.versionId, r.compareVersionId, r.task, r.audience, r.length, r.format, r.language,
      r.presetVersion, r.provider, r.model, JSON.stringify(r.params), r.promptTemplate, r.textSha256, r.inputChars,
      r.textChars, r.truncated,
    ],
  );
  return rows[0]?.id ?? null;
}

export type ClaimState<T> = { state: "done"; output: T } | { state: "held" } | { state: "free" };

/** Where another request's claim on this key stands: done (with the answer), held, or free to take. */
export async function claimState(client: ClientBase, cacheKey: string): Promise<ClaimState<OutputView>> {
  return claimStateOf(client, cacheKey, "public", findDone);
}

/** claimState for a key's answer of one visibility, read back through `find` when done. */
export async function claimStateOf<T>(
  client: ClientBase,
  cacheKey: string,
  visibility: "public" | "workspace",
  find: (client: ClientBase, cacheKey: string) => Promise<T | null>,
): Promise<ClaimState<T>> {
  const { rows } = await client.query<{ status: string; fresh: boolean }>(
    `select status, claimed_at > now() - make_interval(secs => ${CLAIM_SECONDS}) as fresh
       from app.ai_outputs where cache_key = $1 and visibility = $2`,
    [cacheKey, visibility],
  );
  const row = rows[0];
  if (row?.status === "done") {
    const output = await find(client, cacheKey);
    if (output) return { state: "done", output };
  }
  if (row?.status === "pending" && row.fresh) return { state: "held" };
  return { state: "free" };
}

export type Finished = {
  model: string;
  inputTokens: number | null;
  outputTokens: number | null;
  msFirstToken: number | null;
  msTotal: number;
  finishReason: string | null;
  checks: Checks;
  body: string;
  /** How the text was read, when the run learned it as it went (a bill read in parts, decision 0899). */
  params?: Record<string, unknown>;
  promptTemplate?: string;
};

/** Store a claimed answer as done. */
export async function finishOutput(client: ClientBase, id: string, f: Finished): Promise<void> {
  await client.query(
    `update app.ai_outputs set status = 'done', model = $2, input_tokens = $3, output_tokens = $4, ms_first_token = $5,
            ms_total = $6, finish_reason = $7, checks = $8, body = $9,
            params = coalesce($10::jsonb, params), prompt_template = coalesce($11, prompt_template)
      where id = $1 and status = 'pending'`,
    [
      id, f.model, f.inputTokens, f.outputTokens, f.msFirstToken, f.msTotal, f.finishReason, JSON.stringify(f.checks), f.body,
      f.params ? JSON.stringify(f.params) : null, f.promptTemplate ?? null,
    ],
  );
}

/**
 * Renew a claim that is still running: a bill read in parts can take longer than CLAIM_SECONDS,
 * and another request must not take it over meanwhile (decision 0899).
 */
export async function touchClaim(client: ClientBase, id: string): Promise<void> {
  await client.query("update app.ai_outputs set claimed_at = now() where id = $1 and status = 'pending'", [id]);
}

/** Release a claim whose call failed, so the next request may try again. */
export async function failOutput(client: ClientBase, id: string): Promise<void> {
  await client.query("update app.ai_outputs set status = 'failed', body = '' where id = $1 and status = 'pending'", [id]);
}

export type PrivateRow = Preset & {
  cacheKey: string;
  billId: string;
  versionId: string;
  compareVersionId: string | null;
  presetVersion: string;
  model: string;
  params: Record<string, unknown>;
  promptTemplate: string;
  textSha256: string;
  inputChars: number;
  textChars: number;
  truncated: boolean;
  msFirstToken: number | null;
  msTotal: number | null;
  finishReason: string | null;
  checks: Checks;
  body: string;
};

/** Store an on-device answer in its owner's private cache, replacing their earlier one for the key. */
export async function storePrivate(client: ClientBase, userId: string, r: PrivateRow): Promise<string> {
  const { rows } = await client.query<{ id: string }>(
    `insert into app.ai_outputs (cache_key, bill_id, version_id, compare_version_id, task, audience, length, format,
       language, preset_version, provider, mode, model, params, prompt_template, text_sha256, input_chars, text_chars,
       truncated, ms_first_token, ms_total, finish_reason, checks, body, status, visibility, owner_user_id)
     values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, 'on_device', 'on_device', $11, $12, $13, $14, $15, $16, $17, $18,
             $19, $20, $21, $22, 'done', 'private', $23)
     on conflict (cache_key) do update set
       model = excluded.model, params = excluded.params, prompt_template = excluded.prompt_template,
       input_chars = excluded.input_chars, text_chars = excluded.text_chars, truncated = excluded.truncated,
       ms_first_token = excluded.ms_first_token, ms_total = excluded.ms_total, finish_reason = excluded.finish_reason,
       checks = excluded.checks, body = excluded.body, status = 'done'
     where ai_outputs.owner_user_id = $23
     returning id`,
    [
      r.cacheKey, r.billId, r.versionId, r.compareVersionId, r.task, r.audience, r.length, r.format, r.language,
      r.presetVersion, r.model, JSON.stringify(r.params), r.promptTemplate, r.textSha256, r.inputChars, r.textChars,
      r.truncated, r.msFirstToken, r.msTotal, r.finishReason, JSON.stringify(r.checks), r.body, userId,
    ],
  );
  if (!rows[0]) throw new Error("private answer not stored");
  return rows[0].id;
}

// ---- Answers about subjects other than bills (K-725, decision 0702) --------------------------

/** One subject answer as the routes return it. Never the owner's id, the cache key, or the workspace. */
export type SubjectOutputView = Omit<OutputView, "versionId" | "compareVersionId" | "task" | "visibility"> & {
  task: AiSubjectTask;
  subjectKind: AiSubjectKind;
  subjectId: string;
  factsSha256: string;
  /** The newest as-of time behind the facts the answer was written from. */
  factsAsOf: string | null;
  /** The facts' links as the model saw them (K-727); null for an answer saved before then. */
  facts: AiOutputFact[] | null;
  visibility: AiVisibility;
  /** A workspace answer scoped to one client (a guest's brief); never the client's id. */
  clientScoped: boolean;
};

const SUBJECT_VIEW = `o.id, o.subject_kind as "subjectKind", o.subject_id as "subjectId", o.task, o.audience, o.length,
  o.format, o.language, o.preset_version as "presetVersion", o.provider, o.mode, o.model, o.params,
  o.prompt_template as "promptTemplate", o.text_sha256 as "textSha256", o.facts_sha256 as "factsSha256",
  o.facts_as_of as "factsAsOf", o.facts, o.input_chars as "inputChars", o.text_chars as "textChars", o.truncated,
  o.input_tokens as "inputTokens", o.output_tokens as "outputTokens", o.ms_first_token as "msFirstToken",
  o.ms_total as "msTotal", o.finish_reason as "finishReason", o.checks, o.body, o.visibility,
  o.client_id is not null as "clientScoped", o.served_count as "servedCount", o.last_served_at as "lastServedAt",
  o.created_at as "createdAt"`;

function cleanSubject(r: SubjectOutputView): SubjectOutputView {
  const iso = (d: unknown) => (d instanceof Date ? d.toISOString() : (d as string | null));
  return { ...r, createdAt: iso(r.createdAt)!, lastServedAt: iso(r.lastServedAt), factsAsOf: iso(r.factsAsOf) };
}

export type SubjectOutputQuery = {
  kind: AiSubjectKind;
  subjectId: string;
  preset: { task: AiSubjectTask; audience: string; length: string; format: string; language: string };
  /** A workspace subject: the workspace and the client scope the reader sees (null: workspace-wide). */
  workspace: { id: string; clientId: string | null } | null;
};

/**
 * The done answers for one subject and preset, in one read through ai_outputs_subject: for a
 * public subject, the newest public answer of each provider and model and, for a signed-in
 * reader, their own private ones; for a workspace subject, the workspace's answers in the
 * reader's client scope, and their own on-device ones there.
 */
export async function readSubjectOutputs(
  client: ClientBase,
  q: SubjectOutputQuery,
  userId: string | null,
): Promise<SubjectOutputView[]> {
  const ws = q.workspace;
  const { rows } = await client.query<SubjectOutputView>(
    `select * from (
       select distinct on (o.visibility, o.owner_user_id is null, o.provider, o.model) ${SUBJECT_VIEW}
         from app.ai_outputs o
        where o.subject_kind = $1 and o.subject_id = $2
          and o.task = $3 and o.audience = $4 and o.length = $5 and o.format = $6 and o.language = $7
          and o.status = 'done'
          and ${
            ws
              ? `o.visibility = 'workspace' and o.workspace_id = $9::uuid and o.client_id is not distinct from $10::uuid
                 and (o.owner_user_id is null or o.owner_user_id = $8::uuid)`
              : `(o.visibility = 'public' or (o.visibility = 'private' and o.owner_user_id = $8::uuid and $8::uuid is not null))`
          }
        order by o.visibility, o.owner_user_id is null, o.provider, o.model, o.created_at desc) x
      order by x.mode = 'on_device' desc, x."createdAt" desc
      limit 20`,
    [
      q.kind, q.subjectId, q.preset.task, q.preset.audience, q.preset.length, q.preset.format, q.preset.language, userId,
      ...(ws ? [ws.id, ws.clientId] : []),
    ],
  );
  return rows.map(cleanSubject);
}

/** The done answer with this cache key that the caller may read (row-level security decides), or null. */
export async function findSubjectDone(client: ClientBase, cacheKey: string): Promise<SubjectOutputView | null> {
  const { rows } = await client.query<SubjectOutputView>(
    `select ${SUBJECT_VIEW} from app.ai_outputs o
      where o.cache_key = $1 and o.status = 'done' and o.subject_kind <> 'bill_version' and o.visibility <> 'private'`,
    [cacheKey],
  );
  return rows[0] ? cleanSubject(rows[0]) : null;
}

export type SubjectClaimRow = {
  cacheKey: string;
  kind: Exclude<AiSubjectKind, "bill_version">;
  subjectId: string;
  factsSha256: string;
  factsAsOf: string | null;
  /** The facts' links as the model saw them; null for a bill or a client that sent none. */
  facts: AiOutputFact[] | null;
  task: AiSubjectTask;
  audience: string;
  length: string;
  format: string;
  language: string;
  presetVersion: string;
  provider: Exclude<AiProvider, "on_device">;
  model: string;
  params: Record<string, unknown>;
  promptTemplate: string;
  inputChars: number;
  textChars: number;
  truncated: boolean;
  /** A workspace answer: its workspace and client scope. */
  workspace: { id: string; clientId: string | null } | null;
};

/**
 * Claim a subject answer, as claim() does for a bill's: a key's answer, with no owner, public or
 * the workspace's. The facts are the answer's text, so their hash is also its text hash.
 */
export async function claimSubject(client: ClientBase, r: SubjectClaimRow): Promise<string | null> {
  const { rows } = await client.query<{ id: string }>(
    `insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, facts_as_of, facts, task, audience, length,
       format, language, preset_version, provider, mode, model, params, prompt_template, text_sha256, input_chars,
       text_chars, truncated, status, claimed_at, visibility, workspace_id, client_id)
     values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, 'byok', $14, $15, $16, $4, $17, $18, $19, 'pending', now(),
             $20, $21, $22)
     on conflict (cache_key) do update set
       status = 'pending', claimed_at = now(), model = excluded.model, params = excluded.params,
       prompt_template = excluded.prompt_template, text_sha256 = excluded.text_sha256,
       facts_as_of = excluded.facts_as_of, facts = excluded.facts, input_chars = excluded.input_chars,
       text_chars = excluded.text_chars, truncated = excluded.truncated, body = '', checks = '{}'::jsonb,
       input_tokens = null, output_tokens = null, ms_first_token = null, ms_total = null, finish_reason = null
     where ai_outputs.status = 'failed'
        or (ai_outputs.status = 'pending' and ai_outputs.claimed_at < now() - make_interval(secs => ${CLAIM_SECONDS}))
     returning id`,
    [
      r.cacheKey, r.kind, r.subjectId, r.factsSha256, r.factsAsOf, r.facts ? JSON.stringify(r.facts) : null,
      r.task, r.audience, r.length, r.format, r.language, r.presetVersion, r.provider, r.model, JSON.stringify(r.params),
      r.promptTemplate, r.inputChars, r.textChars, r.truncated, r.workspace ? "workspace" : "public",
      r.workspace?.id ?? null, r.workspace?.clientId ?? null,
    ],
  );
  return rows[0]?.id ?? null;
}

export type SubjectPrivateRow = Omit<SubjectClaimRow, "provider" | "params"> & {
  params: Record<string, unknown>;
  msFirstToken: number | null;
  msTotal: number | null;
  finishReason: string | null;
  checks: Checks;
  body: string;
};

/**
 * Store an on-device subject answer, its owner's alone: private for a public subject, and in the
 * workspace (still only its owner's, while a member) for a workspace subject.
 */
export async function storeSubjectPrivate(client: ClientBase, userId: string, r: SubjectPrivateRow): Promise<string> {
  const { rows } = await client.query<{ id: string }>(
    `insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, facts_as_of, facts, task, audience, length,
       format, language, preset_version, provider, mode, model, params, prompt_template, text_sha256, input_chars,
       text_chars, truncated, ms_first_token, ms_total, finish_reason, checks, body, status, visibility, owner_user_id,
       workspace_id, client_id)
     values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, 'on_device', 'on_device', $13, $14, $15, $4, $16, $17,
             $18, $19, $20, $21, $22, $23, 'done', $24, $25, $26, $27)
     on conflict (cache_key) do update set
       model = excluded.model, params = excluded.params, prompt_template = excluded.prompt_template,
       facts_as_of = excluded.facts_as_of, facts = excluded.facts, input_chars = excluded.input_chars,
       text_chars = excluded.text_chars, truncated = excluded.truncated, ms_first_token = excluded.ms_first_token,
       ms_total = excluded.ms_total, finish_reason = excluded.finish_reason, checks = excluded.checks,
       body = excluded.body, status = 'done'
     where ai_outputs.owner_user_id = $25
     returning id`,
    [
      r.cacheKey, r.kind, r.subjectId, r.factsSha256, r.factsAsOf, r.facts ? JSON.stringify(r.facts) : null,
      r.task, r.audience, r.length, r.format, r.language, r.presetVersion, r.model, JSON.stringify(r.params),
      r.promptTemplate, r.inputChars, r.textChars, r.truncated, r.msFirstToken, r.msTotal, r.finishReason,
      JSON.stringify(r.checks), r.body, r.workspace ? "workspace" : "private", userId, r.workspace?.id ?? null,
      r.workspace?.clientId ?? null,
    ],
  );
  if (!rows[0]) throw new Error("private answer not stored");
  return rows[0].id;
}

// ---- The private log -----------------------------------------------------------------------

/** Generations per user per 24 hours (AGENTS.md rule 18) on the public plan. */
export const DEFAULT_DAILY_LIMIT = 100;
/** K-851 (decision 0760): a paid plan raises the daily limit. A user takes the best plan among the
 *  workspaces they belong to as a member (not as a client guest). */
export const PLAN_DAILY_LIMITS = { public: 100, advocate: 300, team: 1000, firm: 5000 } as const;
export type LimitPlan = keyof typeof PLAN_DAILY_LIMITS;
/** Key tests per user per 24 hours: outside the daily limit, but capped on their own. */
export const KEY_TEST_LIMIT = 20;

export function dailyLimit(env: Record<string, string | undefined> = process.env, plan?: string | null): number {
  // A set AI_DAILY_LIMIT is the operator's override for every plan; unset, the plan decides.
  const n = Number.parseInt(env.AI_DAILY_LIMIT ?? "", 10);
  if (Number.isFinite(n) && n >= 0) return n;
  return plan && plan in PLAN_DAILY_LIMITS ? PLAN_DAILY_LIMITS[plan as LimitPlan] : DEFAULT_DAILY_LIMIT;
}

/**
 * Hold this user's limit until the transaction ends, then count what they used in 24 hours: key
 * tests on their own, the law on a topic by its own limit (topicLaw.ts), everything else (but
 * refusals) against the daily limit. The lock makes two
 * requests from one user count in turn, so neither slips past the limit.
 */
export async function usedToday(
  client: ClientBase,
  userId: string,
): Promise<{ generations: number; keyTests: number; plan?: string | null }> {
  await client.query("select pg_advisory_xact_lock(hashtext('kestrel.ai:' || $1))", [userId]);
  const { rows } = await client.query<{ generations: number; keyTests: number; plan: string | null }>(
    `select count(*) filter (where task not in ('key_test', 'topic_law'))::int as generations,
            count(*) filter (where task = 'key_test')::int as "keyTests",
            (select w.plan from app.memberships m join app.workspaces w on w.id = m.workspace_id
              where m.user_id = $1 and m.role <> 'guest' and w.deleted_at is null
              order by array_position(array['public', 'advocate', 'team', 'firm'], w.plan) desc limit 1) as plan
       from app.ai_generations
      where user_id = $1 and created_at > now() - interval '24 hours' and status <> 'limited'`,
    [userId],
  );
  return rows[0] ?? { generations: 0, keyTests: 0 };
}

export type LogEntry = {
  userId: string;
  outputId?: string | null;
  provider: AiProvider;
  model: string;
  task: AiLogTask;
  status: AiLogStatus;
  errorKind?: AiErrorKind | null;
  msTotal?: number | null;
  inputTokens?: number | null;
  outputTokens?: number | null;
  /** What the attempt was about (K-725). Left out, it is read from the task: none for a key test. */
  subjectKind?: AiSubjectKind | null;
};

/** The subject kind a task belongs to: a bill task's is a bill version's, a key test has none. */
function kindOfTask(task: AiLogTask): AiSubjectKind | null {
  if (task === "key_test" || task === "topic_law") return null;
  return (AI_TASKS as readonly string[]).includes(task) ? "bill_version" : null;
}

/** Append one row to the user's log; returns its id. */
export async function logGeneration(client: ClientBase, e: LogEntry): Promise<string> {
  const { rows } = await client.query<{ id: string }>(
    `insert into app.ai_generations (user_id, output_id, provider, model, task, status, error_kind, ms_total,
       input_tokens, output_tokens, subject_kind)
     values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) returning id`,
    [e.userId, e.outputId ?? null, e.provider, e.model, e.task, e.status, e.errorKind ?? null, e.msTotal ?? null,
      e.inputTokens ?? null, e.outputTokens ?? null, e.subjectKind === undefined ? kindOfTask(e.task) : e.subjectKind],
  );
  return rows[0]!.id;
}

/** Settle a log row written when a generation started. */
export async function settleGeneration(
  client: ClientBase,
  id: string,
  e: Pick<LogEntry, "status"> & Partial<Pick<LogEntry, "errorKind" | "msTotal" | "inputTokens" | "outputTokens" | "outputId" | "model">>,
): Promise<void> {
  await client.query(
    `update app.ai_generations set status = $2, error_kind = $3, ms_total = $4, input_tokens = $5, output_tokens = $6,
            output_id = coalesce($7, output_id), model = coalesce($8, model)
      where id = $1`,
    [id, e.status, e.errorKind ?? null, e.msTotal ?? null, e.inputTokens ?? null, e.outputTokens ?? null, e.outputId ?? null, e.model ?? null],
  );
}

export type UsageRow = {
  id: string;
  outputId: string | null;
  provider: AiProvider;
  model: string;
  task: AiLogTask;
  status: AiLogStatus;
  errorKind: AiErrorKind | null;
  msTotal: number | null;
  inputTokens: number | null;
  outputTokens: number | null;
  createdAt: string;
  /** What the attempt was about (K-725); null for a key test. */
  subjectKind?: AiSubjectKind | null;
  /** The subject's id, through output_id's primary key (K-727); null for a bill or a key test. */
  subjectId: string | null;
};

export const USAGE_PAGE = 25;

/**
 * Narrow the usage list to one subject kind, or to one subject (`id`): the attempts that claimed
 * or stored an answer about it.
 */
export type UsageFilter = { kind: AiSubjectKind; id: string | null };

/** One page of the user's log, newest first, after the (createdAt, id) cursor when given. */
export async function usagePage(
  client: ClientBase,
  userId: string,
  after: { createdAt: string; id: string } | null,
  filter: UsageFilter | null = null,
): Promise<{ rows: UsageRow[]; next: string | null }> {
  // The filter reads the user's own rows through ai_generations_user, as the unfiltered page does,
  // and an answer by its primary key; the bill path sends no filter and runs the same plan as before.
  const { rows } = await client.query<Omit<UsageRow, "createdAt"> & { createdAt: Date | string }>(
    `select g.id, g.output_id as "outputId", g.provider, g.model, g.task, g.status, g.error_kind as "errorKind",
            g.ms_total as "msTotal", g.input_tokens as "inputTokens", g.output_tokens as "outputTokens",
            g.created_at as "createdAt", g.subject_kind as "subjectKind",
            (select o.subject_id from app.ai_outputs o where o.id = g.output_id) as "subjectId"
       from app.ai_generations g
      where g.user_id = $1 and ($2::timestamptz is null or (g.created_at, g.id) < ($2::timestamptz, $3::uuid))
        and ($4::text is null or g.subject_kind = $4)
        and ($5::text is null or exists (
              select 1 from app.ai_outputs o
               where o.id = g.output_id and o.subject_kind = $4 and coalesce(o.subject_id, o.version_id::text) = $5))
      order by g.created_at desc, g.id desc
      limit ${USAGE_PAGE + 1}`,
    [userId, after?.createdAt ?? null, after?.id ?? null, filter?.kind ?? null, filter?.id ?? null],
  );
  const page = rows.slice(0, USAGE_PAGE).map((r) => ({
    ...r,
    createdAt: r.createdAt instanceof Date ? r.createdAt.toISOString() : r.createdAt,
  }));
  const last = page[page.length - 1];
  return { rows: page, next: rows.length > USAGE_PAGE && last ? encodeCursor(last.createdAt, last.id) : null };
}

export function encodeCursor(createdAt: string, id: string): string {
  return Buffer.from(`${createdAt}|${id}`).toString("base64url");
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function decodeCursor(cursor: string | null): { createdAt: string; id: string } | null {
  if (!cursor) return null;
  try {
    const [createdAt, id] = Buffer.from(cursor, "base64url").toString("utf8").split("|");
    if (!createdAt || !id || !UUID.test(id) || Number.isNaN(Date.parse(createdAt))) return null;
    return { createdAt, id };
  } catch {
    return null;
  }
}

export function isUuid(v: unknown): v is string {
  return typeof v === "string" && UUID.test(v);
}
