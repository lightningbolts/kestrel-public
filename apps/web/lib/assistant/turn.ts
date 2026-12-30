// The assistant's turn loop (K-735, decision 0718). One question is one turn: up to 500 provider
// calls and 180 seconds on the reader's key (K-769 raised the step cap; the clock did not move). The model calls the MCP read tools, `query`, and
// `run_code`; every result over 4 KB becomes a K-742 handle, every result is fenced as untrusted,
// and the answer's links and numbers are checked against what the tools returned. `run_code` runs
// in the reader's browser: the loop streams the code and its handle rows, then a resume token with
// the conversation, and the browser posts the code's result back to the same route.
//
// The key is used only for the provider calls and is never logged, stored, or put in an error.
import type { Journal } from "./journal";
import { ProviderError, type KeyProvider, type ProviderErrorKind } from "@/lib/ai/providers";
import { StepError, TOOL_ADAPTERS, type ToolAdapter, type ToolCall, type ToolMessage, type ToolStreamEnd } from "@/lib/ai/providers/tools";
import { HandleError, HandleStore, jsonBytes, MAX_HANDLE_ROWS, MAX_HANDLES, MAX_TURN_BYTES, type HandleRow } from "./handles";
import { checkAssistantAnswer, rememberLabel, type AssistantChecks } from "./checks";
import { ASSISTANT_MAX_STEPS } from "./client/limits";
import { NEXT_STEP_COPY } from "./client/copy";
import { plainAnswer } from "./onDevice/plain";
import { withStageLabels } from "./labels";
import { PROPOSAL_POINTER_COPY } from "./proposal-pointer-copy";
import { keyPathSystemPrompt, type AssistantSubject } from "./rules";
import { billVoteIds, contextVoteBill, emptyVoteAnswer, voteLookup, voterAnswer, voterPosition, withTrueSeats, withVoteNames } from "./votes";
import { FailedCalls, KEYED_FAILURE_LIMITS, type FailureState } from "./failures";
import { ToolActivity, type Activity } from "./activity";
import { repairToolArgs } from "./subjectArgs";
import { collectUrls, fenceToolResult } from "./untrusted";
import { MAX_CHARTS, type ChatChart } from "./chart";
import { buildChart } from "./chartBuild";
import { buildProposal, isProposalTool, type Proposal, type ProposalItem } from "./proposals";
import {
  recordRunCode,
  runTopicLaw,
  runQueryTool,
  runReadTool,
  toolDefsFor,
  type AssistantToolDeps,
  type AssistantToolResult,
} from "./tools";

export { MAX_TURN_BYTES } from "./handles";

/** Provider calls in one turn on the reader's key (plan 3.1; 500 since K-769). */
export const MAX_STEPS = ASSISTANT_MAX_STEPS;
/**
 * Wall-clock limit for one turn on the reader's key. K-844 raised it from 180 seconds: a strong
 * model working through a many-step question (reading a committee, then each member's votes, then
 * drafting) spends most of its time thinking, and three minutes cut those turns short. The
 * per-minute tool rate, the daily caps, and the 500 steps still bound what one turn can read.
 */
export const TURN_MS = 900_000;
/**
 * One provider call's output cap. K-844 raised it from 4,096: a reasoning model's thinking counts
 * against it, and a long answer (a memo, a table of every member's votes) was cut off. A provider
 * bills only the tokens a call uses.
 */
const MAX_TOKENS = 16_384;
const TEMPERATURE = 0.2;
/** Characters of code one run_code call may carry. */
export const MAX_CODE_CHARS = 20_000;
/**
 * Messages one resume may carry, so a token cannot grow without bound. A step adds an assistant
 * message and a tool message, so 500 steps need 1,002; the 8 MB byte cap still binds first.
 */
const MAX_RESUME_MESSAGES = ASSISTANT_MAX_STEPS * 2 + 2;
/** Characters one message's text may carry on a resume. */
const MAX_MESSAGE_CHARS = 100_000;

/** A handle as the resume token carries it: the rows themselves, treated as untrusted data. */
export type TurnHandle = {
  id: string;
  tool: string;
  rows: HandleRow[];
  meta: unknown;
  rowCount: number;
};

/** The conversation state a run_code pause hands to the browser and gets back. */
export type ResumeState = {
  v: 1;
  generationId: string;
  steps: number;
  elapsedMs: number;
  messages: ToolMessage[];
  handles: TurnHandle[];
  pending: ToolCall;
};

export type ParseResume =
  | { ok: true; state: ResumeState }
  | { ok: false; reason: "size" | "shape" };

export type TurnEvent =
  | { type: "reset" }
  | { type: "activity"; activity: Activity }
  | { type: "step"; step: number; maxSteps: number; elapsedMs: number }
  | { type: "tool"; name: string; ok: boolean; message?: string; handle?: string; row_count?: number }
  | { type: "text"; text: string }
  | { type: "code"; code: string; handles: Record<string, HandleRow[]> }
  | { type: "resume"; state: ResumeState }
  | { type: "proposal"; id: string; workspace: Proposal["workspace"]; items: ProposalItem[] }
  | { type: "chart"; chart: ChatChart }
  | { type: "done"; answer: string; checks: AssistantChecks; stopped?: "steps" | "time" }
  | { type: "error"; kind: ProviderErrorKind | "refused" | "overloaded" | "interrupted" | "no_text" | "internal" | "bad_request" | "resume_limit" };

export type TurnResult = {
  status: "done" | "paused" | "failed";
  answer?: string;
  checks?: AssistantChecks;
  /** The provider or internal failure, for the route's log line. */
  kind?: ProviderErrorKind | "internal" | "no_text" | "interrupted";
  /** The turn's totals, for the usage page (K-735). */
  msTotal?: number;
  inputTokens?: number | null;
  outputTokens?: number | null;
  model?: string | null;
};

export type TurnRequestBody = {
  provider: KeyProvider;
  model: string;
  messages: unknown;
  page?: string | null;
  /** The page's subject, until the reader removes the context chip (K-796). */
  subject?: AssistantSubject | null;
  resume?: unknown;
  codeResult?: unknown;
};

export type TurnDeps = {
  journal?: Journal;
  tools: AssistantToolDeps;
  provider: KeyProvider;
  model: string;
  key: string;
  /** The generation row's id and the time the route wrote it; a resume keeps both. */
  generationId: string;
  startedAt: number;
  fetch?: typeof fetch;
  signal?: AbortSignal;
  now?: () => number;
  /** Tests replace the provider adapter. */
  adapter?: ToolAdapter;
  /** Tests replace the data tools; production runs runReadTool or runQueryTool. */
  runTool?: (name: string, args: Record<string, unknown>, tools: AssistantToolDeps) => Promise<AssistantToolResult>;
};

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function textOf(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function toolCallOf(value: unknown): ToolCall | null {
  if (!isObject(value)) return null;
  const id = textOf(value.id);
  const name = textOf(value.name);
  if (!id || !name || !isObject(value.args)) return null;
  const providerMeta = isObject(value.providerMeta) ? value.providerMeta : undefined;
  return { id, name, args: value.args, ...(providerMeta ? { providerMeta } : {}) };
}

function messageOf(value: unknown): ToolMessage | null {
  if (!isObject(value)) return null;
  const role = value.role;
  if (role === "user" || role === "assistant") {
    const text = textOf(value.text);
    if (text === null || text.length > MAX_MESSAGE_CHARS) return null;
    if (role === "user") return { role, text };
    const calls = Array.isArray(value.toolCalls) ? value.toolCalls : [];
    const toolCalls = calls.map(toolCallOf);
    if (toolCalls.some((call) => call === null)) return null;
    return { role, text, toolCalls: toolCalls as ToolCall[] };
  }
  if (role === "tool") {
    const callId = textOf(value.callId);
    const name = textOf(value.name);
    const content = textOf(value.content);
    if (callId === null || name === null || content === null || content.length > MAX_MESSAGE_CHARS) return null;
    return { role, callId, name, content };
  }
  return null;
}

/**
 * Validate a resume token. Its size is checked first (the K-742 8 MB per-turn byte cap), then its
 * shape. Handles are only names and rows: nothing in a resume is executed.
 */
export function parseResume(value: unknown): ParseResume {
  if (jsonBytes(value) > MAX_TURN_BYTES) return { ok: false, reason: "size" };
  if (!isObject(value) || value.v !== 1) return { ok: false, reason: "shape" };
  const generationId = textOf(value.generationId);
  const steps = value.steps;
  const elapsedMs = value.elapsedMs;
  if (
    !generationId ||
    typeof steps !== "number" ||
    !Number.isInteger(steps) ||
    steps < 0 ||
    steps > MAX_STEPS ||
    typeof elapsedMs !== "number" ||
    !Number.isFinite(elapsedMs) ||
    elapsedMs < 0
  ) {
    return { ok: false, reason: "shape" };
  }
  if (!Array.isArray(value.messages) || value.messages.length > MAX_RESUME_MESSAGES) return { ok: false, reason: "shape" };
  const messages = value.messages.map(messageOf);
  if (messages.some((message) => message === null)) return { ok: false, reason: "shape" };
  if (!Array.isArray(value.handles) || value.handles.length > MAX_HANDLES) return { ok: false, reason: "shape" };
  const handles: TurnHandle[] = [];
  for (const item of value.handles) {
    if (!isObject(item)) return { ok: false, reason: "shape" };
    const id = textOf(item.id);
    const tool = textOf(item.tool);
    const rowCount = item.rowCount;
    if (!id || !tool || !Array.isArray(item.rows) || item.rows.length > MAX_HANDLE_ROWS) {
      return { ok: false, reason: "shape" };
    }
    if (!item.rows.every((row) => isObject(row))) return { ok: false, reason: "shape" };
    if (typeof rowCount !== "number" || !Number.isInteger(rowCount) || rowCount < 0) return { ok: false, reason: "shape" };
    handles.push({ id, tool, rows: item.rows as HandleRow[], meta: item.meta ?? null, rowCount });
  }
  const pending = toolCallOf(value.pending);
  if (!pending) return { ok: false, reason: "shape" };
  return {
    ok: true,
    state: {
      v: 1,
      generationId,
      steps,
      elapsedMs,
      messages: messages as ToolMessage[],
      handles,
      pending,
    },
  };
}

/** The browser's conversation as our messages: user and assistant text only. */
export function conversationMessages(value: unknown): ToolMessage[] {
  if (!Array.isArray(value) || value.length === 0 || value.length > MAX_RESUME_MESSAGES) {
    throw new Error("messages must be a non-empty list");
  }
  const out: ToolMessage[] = [];
  for (const item of value) {
    if (!isObject(item) || item.role !== "user" && item.role !== "assistant") throw new Error("bad message");
    const text = textOf(item.text);
    if (text === null || text.length > MAX_MESSAGE_CHARS) throw new Error("bad message text");
    out.push(item.role === "user" ? { role: "user", text } : { role: "assistant", text, toolCalls: [] });
  }
  return out;
}

function dumpHandles(store: HandleStore): TurnHandle[] {
  return store.list().map((handle) => ({
    id: handle.id,
    tool: handle.tool,
    rows: [...store.rows(handle.id)],
    meta: handle.meta,
    rowCount: handle.rowCount,
  }));
}

/**
 * Put back the handles a paused turn held. K-742's store names handles in order, so keeping the
 * rows in the order they were made gives back `r1`, `r2`, ... under the same caps (K-735).
 */
function restoreHandles(store: HandleStore, handles: TurnHandle[]): void {
  for (const handle of handles) {
    if (handle.id !== `r${store.size + 1}`) {
      // COPY: Neon
      throw new HandleError("A resume's result handles are out of order.");
    }
    store.keep(handle.tool, handle.rows, handle.meta);
  }
}

/** One pause's one-use resume record, held in KV (K-735). */
type ResumeRecord = {
  failures?: FailureState;
  userId: string;
  steps: number;
  pendingId: string;
  stateHash: string;
};

const RESUME_PREFIX = "assistant:resume:";
/** Workers KV refuses a shorter life; the turn's own clock still ends it at TURN_MS. */
const RESUME_TTL_MIN = 60;

/** Canonical JSON: keys sorted, so the same state hashes the same way across requests. */
function canonical(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value ?? null);
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  const keys = Object.keys(value as Record<string, unknown>)
    .filter((key) => (value as Record<string, unknown>)[key] !== undefined)
    .sort();
  return `{${keys.map((key) => `${JSON.stringify(key)}:${canonical((value as Record<string, unknown>)[key])}`).join(",")}}`;
}

/** SHA-256 of the conversation, handles, and pending call the server paused on. */
export async function resumeStateHash(
  messages: readonly ToolMessage[],
  handles: readonly TurnHandle[],
  pending: ToolCall,
): Promise<string> {
  const bytes = new TextEncoder().encode(canonical({ messages, handles, pending }));
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Write the one-use record for a pause, before the browser is offered the resume. */
async function rememberPause(
  deps: TurnDeps,
  pending: ToolCall,
  messages: readonly ToolMessage[],
  handles: readonly TurnHandle[],
  steps: number,
  elapsedMs: number,
  failures: FailedCalls,
): Promise<void> {
  const record: ResumeRecord = {
    userId: deps.tools.userId,
    failures: failures.snapshot(),
    steps,
    pendingId: pending.id,
    stateHash: await resumeStateHash(messages, handles, pending),
  };
  const ttl = Math.max(RESUME_TTL_MIN, Math.ceil((TURN_MS - elapsedMs) / 1000));
  await deps.tools.kv.put(`${RESUME_PREFIX}${deps.generationId}`, JSON.stringify(record), { expirationTtl: ttl });
}

/** Read and delete a pause's record: each pause can be resumed once. */
async function takeResume(deps: TurnDeps): Promise<ResumeRecord | null> {
  const key = `${RESUME_PREFIX}${deps.generationId}`;
  const raw = await deps.tools.kv.get(key, "json");
  await deps.tools.kv.delete(key);
  if (!isObject(raw)) return null;
  const userId = textOf(raw.userId);
  const pendingId = textOf(raw.pendingId);
  const stateHashValue = textOf(raw.stateHash);
  const steps = raw.steps;
  if (!userId || !pendingId || !stateHashValue) return null;
  if (typeof steps !== "number" || !Number.isInteger(steps) || steps < 0 || steps > MAX_STEPS) return null;
  return { userId, steps, pendingId, stateHash: stateHashValue, failures: raw.failures as FailureState | undefined };
}

type ToolRun = {
  ok: boolean;
  content: string;
  message?: string;
  handle?: string;
  row_count?: number;
};

async function presentResult(
  name: string,
  result: AssistantToolResult,
  store: HandleStore,
  urls: Set<string>,
  source: string[],
): Promise<ToolRun> {
  if (!result.ok) return { ok: false, content: fenceToolResult(name, result.message), message: result.message };
  collectUrls(result.value, urls);
  source.push(typeof result.value === "string" ? result.value : JSON.stringify(result.value));
  let presented: unknown;
  try {
    presented = withStageLabels(withVoteNames(name, result.value, store.present(result.value, name)));
  } catch (error) {
    if (error instanceof HandleError) return { ok: false, content: fenceToolResult(name, error.message), message: error.message };
    throw error;
  }
  const shown = isObject(presented) ? presented : {};
  return {
    ok: true,
    content: fenceToolResult(name, JSON.stringify(presented ?? null)),
    ...(typeof shown.handle === "string" ? { handle: shown.handle } : {}),
    ...(typeof shown.row_count === "number" ? { row_count: shown.row_count } : {}),
  };
}

type CodePreparation =
  | { ok: true; code: string; handles: Record<string, HandleRow[]> }
  | { ok: false; message: string };

async function prepareRunCode(call: ToolCall, store: HandleStore, deps: TurnDeps, signal?: AbortSignal): Promise<CodePreparation> {
  const refusal = await recordRunCode({ ...deps.tools, signal });
  if (refusal) return { ok: false, message: refusal.message };
  const code = textOf(call.args.code) ?? "";
  if (!code.trim()) {
    // COPY: Neon
    return { ok: false, message: "run_code needs a function body in `code`." };
  }
  if (code.length > MAX_CODE_CHARS) {
    // COPY: Neon
    return { ok: false, message: `run_code takes code up to ${MAX_CODE_CHARS} characters.` };
  }
  const asked = Array.isArray(call.args.handles) ? call.args.handles.filter((id): id is string => typeof id === "string") : [];
  const handles: Record<string, HandleRow[]> = {};
  for (const id of asked) {
    if (!store.has(id)) {
      // COPY: Neon
      return { ok: false, message: `There is no result handle ${id} in this turn.` };
    }
    handles[id] = [...store.rows(id)];
  }
  return { ok: true, code, handles };
}

/**
 * Run one turn. Yields its events; returns how it ended. A `run_code` call pauses the turn: the
 * route sends the `code` and `resume` events and keeps the generation open for the browser's POST.
 */
export async function* runTurn(input: TurnRequestBody, deps: TurnDeps): AsyncGenerator<TurnEvent, TurnResult, void> {
  const now = deps.now ?? Date.now;
  const store = new HandleStore();
  const messages: ToolMessage[] = [];
  const urls = new Set<string>();
  const labels: Record<string, string> = {};
  const source: string[] = [];
  const proposals = new Map<string, Proposal>();
  let stepCount = 0;
  let charts = 0;
  let pending: ToolCall | null = null;
  const failures = new FailedCalls(KEYED_FAILURE_LIMITS);

  if (input.resume !== undefined) {
    const parsed = parseResume(input.resume);
    if (!parsed.ok) {
      yield { type: "error", kind: parsed.reason === "size" ? "resume_limit" : "bad_request" };
      return { status: "failed", kind: "internal" };
    }
    if (parsed.state.generationId !== deps.generationId || parsed.state.pending.name !== "run_code") {
      yield { type: "error", kind: "bad_request" };
      return { status: "failed", kind: "internal" };
    }
    if (input.codeResult === undefined) {
      yield { type: "error", kind: "bad_request" };
      return { status: "failed", kind: "internal" };
    }
    // The server's one-use record is the only trusted source for the step count, and it binds
    // the resume to this user and to exactly the state the server paused on (K-735 review).
    const record = deps.journal ? await deps.journal.run("resume", { resume: input.resume, codeResult: input.codeResult }, () => takeResume(deps)) : await takeResume(deps);
    if (
      !record ||
      record.userId !== deps.tools.userId ||
      record.pendingId !== parsed.state.pending.id ||
      record.stateHash !== (await resumeStateHash(parsed.state.messages, parsed.state.handles, parsed.state.pending))
    ) {
      yield { type: "error", kind: "bad_request" };
      return { status: "failed", kind: "interrupted" };
    }
    stepCount = record.steps;
    failures.restore(record.failures);
    messages.push(...parsed.state.messages);
    try {
      restoreHandles(store, parsed.state.handles);
    } catch {
      yield { type: "error", kind: "bad_request" };
      return { status: "failed", kind: "internal" };
    }
    pending = parsed.state.pending;
    charts = messages.filter((message) => message.role === "tool" && message.name === "show_chart" && message.content.includes("Drawn as a")).length;
    // Rebuild the answer's evidence from the restored conversation and rows, so a link or number
    // from before the pause is not flagged after it.
    for (const message of messages) {
      if (message.role !== "tool") continue;
      collectUrls(message.content, urls);
      source.push(message.content);
    }
    for (const handle of parsed.state.handles) {
      collectUrls(handle.rows, urls);
      source.push(JSON.stringify(handle.rows));
    }
    const codeRun = await presentResult("run_code", { ok: true, value: input.codeResult }, store, urls, source);
    messages.push({ role: "tool", callId: pending.id, name: pending.name, content: codeRun.content });
  } else {
    try {
      messages.push(...conversationMessages(input.messages));
    } catch {
      yield { type: "error", kind: "bad_request" };
      return { status: "failed", kind: "internal" };
    }
  }

  const system = keyPathSystemPrompt(input.page, input.subject);
  const tools = toolDefsFor(deps.tools.tier, false, deps.tools.guest, deps.tools.proposals === true);
  const question = messages.findLast((message) => message.role === "user")?.text ?? "";
  const requestedVotes = new Set<unknown>();
  const members: Record<string, unknown>[] = [];
  const activity = new ToolActivity(input.subject);
  const contextBill = contextVoteBill(question, input.subject);
  const adapter = deps.adapter ?? TOOL_ADAPTERS[deps.provider];
  let answer = "";
  let lastText = "";
  let lastStepRefused = false;
  let stopped: "steps" | "time" | null = null;
  let inputTokens: number | null = null;
  let outputTokens: number | null = null;
  let model = deps.model;

  for (;;) {
    if (stepCount >= MAX_STEPS) {
      stopped = "steps";
      break;
    }
    const elapsed = now() - deps.startedAt;
    if (elapsed >= TURN_MS) {
      stopped = "time";
      break;
    }
    yield { type: "step", step: stepCount + 1, maxSteps: MAX_STEPS, elapsedMs: elapsed };

    // The deadline covers a provider call that starts just under it: the fetch is aborted at the
    // turn's deadline, not only before the next step (K-735 review).
    const timed = AbortSignal.timeout(Math.max(1, TURN_MS - elapsed));
    const signal = deps.signal ? AbortSignal.any([deps.signal, timed]) : timed;
    const toolDeps: AssistantToolDeps = { ...deps.tools, signal };

    const requiredBill = stepCount === 0 && contextBill;
    let end: ToolStreamEnd;
    try {
      const args = {
        key: deps.key,
        model: deps.model,
        system: failures.stopped ? system + "\n" + failures.instruction : system,
        messages,
        tools: failures.stopped ? [] : tools,
        maxTokens: MAX_TOKENS,
        temperature: TEMPERATURE,
        signal,
        fetch: deps.fetch,
      };
      const stream = deps.journal
        ? deps.journal.stream("model", { step: stepCount + 1, model: deps.model }, () => adapter(args))
        : adapter(args);
      let piece = await stream.next();
      while (!piece.done) {
        if (!requiredBill && !failures.recoverable) yield piece.value ? { type: "text", text: piece.value } : { type: "reset" };
        piece = await stream.next();
      }
      end = piece.value;
    } catch (error) {
      if (timed.aborted && !deps.signal?.aborted) {
        stopped = "time";
        break;
      }
      if (failures.stopped && !deps.signal?.aborted) {
        answer = failures.finish("");
        break;
      }
      const kind: ProviderErrorKind | "internal" =
        error instanceof ProviderError ? error.kind : deps.signal?.aborted ? "aborted" : "internal";
      const detail = error instanceof StepError ? error.detail : undefined;
      yield { type: "error", kind: detail && detail !== "malformed" ? detail : kind };
      return { status: "failed", kind: detail === "no_text" || detail === "interrupted" ? detail : kind };
    }
    if (requiredBill && !failures.stopped && "text" in end.outcome) {
      end.text = "";
      end.outcome = { toolCalls: [{ id: "bill_" + contextBill, name: "get_bill", args: { bill_id: requiredBill } }] };
    }
    stepCount += 1;
    lastText = end.text;
    if (end.inputTokens !== null) inputTokens = (inputTokens ?? 0) + end.inputTokens;
    if (end.outputTokens !== null) outputTokens = (outputTokens ?? 0) + end.outputTokens;
    model = end.model || model;

    if ("text" in end.outcome) {
      const nudge = failures.nudge(end.outcome.text);
      if (nudge) {
        messages.push({ role: "user", text: nudge });
        lastText = "";
        continue;
      }
      answer = failures.stopped ? failures.finish(end.outcome.text) : end.outcome.text;
      break;
    }

    if (failures.stopped) { answer = failures.finish(""); break; }
    const calls = end.outcome.toolCalls.map((call) => stepCount === 1
      ? { ...call, ...voteLookup(question, call.name, call.args) }
      : call);
    for (const call of calls) if (call.name === "get_vote") requestedVotes.add(call.args.vote_id);
    const assistantMessage: ToolMessage = { role: "assistant", text: end.text, toolCalls: calls };
    messages.push(assistantMessage);
    let paused = false;
    let stepRefused = false;
    for (let index = 0; index < calls.length; index += 1) {
      const call = calls[index]!;
      if (now() - deps.startedAt >= TURN_MS) {
        assistantMessage.toolCalls = calls.slice(0, index);
        stopped = "time";
        paused = true;
        break;
      }
      const args = activity.args(call.name, repairToolArgs(call.name, call.args, input.subject));
      if (call.name === "get_vote" && args.bill_id && voterPosition(question) === "Aye") args.include_aye = true;
      call.args = args;
      const row = activity.describe(call.name, args, call.id);
      const repeated = failures.repeat(call.name, args);
      if (repeated) {
        messages.push({ role: "tool", callId: call.id, name: call.name, content: repeated });
        yield { type: "activity", activity: { ...row, status: "failed", reason: failures.reason } };
        assistantMessage.toolCalls = calls.slice(0, index + 1);
        break;
      }
      if (failures.stopped) { assistantMessage.toolCalls = calls.slice(0, index); break; }
      yield { type: "activity", activity: row };
      // A proposal writes nothing. It checks its arguments, joins the turn's one card for its
      // workspace, and gives the model a short plain summary (K-739).
      if (deps.tools.proposals && isProposalTool(call.name)) {
        const build = () => buildProposal(call.name, args, deps.tools);
        const built = deps.journal ? await deps.journal.run("proposal", { name: call.name, args }, build) : await build();
        if (!built.ok) {
          stepRefused = true;
          failures.record(call.name, args, false, built.message);
          yield { type: "activity", activity: { ...row, status: "failed", reason: built.message } };
          messages.push({ role: "tool", callId: call.id, name: call.name, content: fenceToolResult(call.name, built.message) });
          yield { type: "tool", name: call.name, ok: false, message: built.message };
          continue;
        }
        const card = proposals.get(built.workspace.id) ?? { id: built.id, workspace: built.workspace, items: [] };
        card.items.push(...built.items);
        proposals.set(built.workspace.id, card);
        messages.push({ role: "tool", callId: call.id, name: call.name, content: fenceToolResult(call.name, built.summary) });
        failures.record(call.name, args, true);
        yield { type: "activity", activity: { ...row, status: "done" } };
        yield { type: "tool", name: call.name, ok: true, message: built.summary };
        continue;
      }
      // A chart reads no database: it draws rows this turn already holds, so it counts as no call.
      if (call.name === "show_chart") {
        const built = charts < MAX_CHARTS
          ? buildChart(call.id, args, { store, source, urls, origin: deps.tools.origin, now: now() })
          : { ok: false as const, message: `An answer holds at most ${MAX_CHARTS} charts.` };
        const said = built.ok ? built.summary : built.message;
        if (built.ok) { charts += 1; yield { type: "chart", chart: built.chart }; }
        else stepRefused = true;
        failures.record(call.name, args, built.ok, built.ok ? undefined : said);
        yield { type: "activity", activity: { ...row, status: built.ok ? "done" : "failed", ...(built.ok ? {} : { reason: said }) } };
        messages.push({ role: "tool", callId: call.id, name: call.name, content: fenceToolResult(call.name, said) });
        yield { type: "tool", name: call.name, ok: built.ok, message: said };
        continue;
      }
      if (call.name === "run_code") {
        const prepare = () => prepareRunCode(call, store, deps, signal);
        const prepared = deps.journal ? await deps.journal.run("code", call, prepare) : await prepare();
        if (!prepared.ok) {
          stepRefused = true;
          failures.record(call.name, args, false, prepared.message);
          yield { type: "activity", activity: { ...row, status: "failed", reason: prepared.message } };
          messages.push({ role: "tool", callId: call.id, name: call.name, content: fenceToolResult(call.name, prepared.message) });
          yield { type: "tool", name: call.name, ok: false, message: prepared.message };
          continue;
        }
        // Only a pause cuts the assistant message's calls: a refused run_code keeps its place so
        // every later result still answers a call (K-735 review).
        assistantMessage.toolCalls = calls.slice(0, index + 1);
        const handles = dumpHandles(store);
        await rememberPause(deps, call, messages, handles, stepCount, now() - deps.startedAt, failures);
        yield { type: "tool", name: call.name, ok: true };
        for (const card of proposals.values()) {
          yield { type: "proposal", id: card.id, workspace: card.workspace, items: card.items };
        }
        yield { type: "activity", activity: { ...row, status: "done" } };
        yield { type: "code", code: prepared.code, handles: prepared.handles };
        yield {
          type: "resume",
          state: {
            v: 1,
            generationId: deps.generationId,
            steps: stepCount,
            elapsedMs: now() - deps.startedAt,
            messages,
            handles,
            pending: call,
          },
        };
        return { status: "paused" };
      }
      // Seed the page subject's real id into a call that named the page instead (K-797).
      const execute = () => deps.runTool
        ? deps.runTool(call.name, args, toolDeps)
        : call.name === "query"
          ? runQueryTool(args, toolDeps)
          : call.name === "get_topic_law"
            ? runTopicLaw(args, toolDeps)
            : runReadTool(call.name, args, toolDeps);
      const result = deps.journal ? await deps.journal.run("tool", { name: call.name, args }, execute) : await execute();
      // Route through the same permission, usage, deadline and result handling as model calls.
      if (call.name === "get_bill" && result.ok && tools.some((tool) => tool.name === "get_vote")) {
        for (const vote_id of billVoteIds(question, result.value)) {
          if (requestedVotes.has(vote_id)) continue;
          requestedVotes.add(vote_id);
          calls.push({ id: "vote_" + vote_id, name: "get_vote", args: { vote_id } });
        }
      }
      if (result.ok) {
        if (calls.length === 1) answer = emptyVoteAnswer(question, call.name, result.value) ?? "";
        if (calls.length === 1 && !source.length && call.name === "get_vote" && args.bill_id) {
          answer = voterAnswer(question, result.value) ?? answer;
        }
        if (call.name === "get_vote" && isObject(result.value) && Array.isArray(result.value.members)) members.push(...result.value.members.filter(isObject));
        rememberLabel(labels, call.name, result.value);
        activity.remember(result.value);
      }
      else stepRefused = true;
      const run = await presentResult(call.name, result, store, urls, source);
      failures.record(call.name, args, run.ok, run.message);
      yield { type: "activity", activity: { ...activity.describe(call.name, args, call.id), status: run.ok ? "done" : "failed", reason: run.message } };
      messages.push({ role: "tool", callId: call.id, name: call.name, content: run.content });
      yield {
        type: "tool",
        name: call.name,
        ok: run.ok,
        ...(run.message ? { message: run.message } : {}),
        ...(run.handle ? { handle: run.handle } : {}),
        ...(run.row_count !== undefined ? { row_count: run.row_count } : {}),
      };
    }
    lastStepRefused = stepRefused;
    if (paused || answer) break;
  }

  if (!answer) answer = failures.stopped ? failures.finish("") : lastText;
  // A turn that ended on a refusal with no answer says what to try next instead of silence.
  if (!answer && lastStepRefused) answer = NEXT_STEP_COPY;
  // K-847: a key model copies record codes too ("Stage: in_second_chamber"). The finished answer
  // gets the same plain-words pass as an on-device one; links and code spans keep their text.
  answer = withTrueSeats(plainAnswer(answer), members);
  // K-852: a turn that proposed changes always sends the reader to the card; a small model often
  // only names the bill ("WA HB 1960: Renewable energy"), and nothing changes until Confirm.
  if (proposals.size && !/\b(?:confirm|review)/i.test(answer)) {
    answer = (answer.trim() ? answer.trim() + "\n\n" : "") + PROPOSAL_POINTER_COPY;
  }
  for (const card of proposals.values()) {
    yield { type: "proposal", id: card.id, workspace: card.workspace, items: card.items };
  }
  const checks = checkAssistantAnswer(answer, source.join("\n\n"), urls, deps.tools.origin);
  if (Object.keys(labels).length) checks.links.labels = labels;
  const msTotal = now() - deps.startedAt;
  yield { type: "done", answer, checks, ...(stopped ? { stopped } : {}) };
  return { status: "done", answer, checks, msTotal, inputTokens, outputTokens, model };
}
