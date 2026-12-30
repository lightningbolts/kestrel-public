// The on-device assistant turn (K-736, decision 0722). Chrome's built-in model runs the loop in the
// reader's browser: up to 500 steps (K-769), one JSON tool call a step. The browser calls the same tool
// route the server loop uses, keeps big row results in a browser-side handle store, and fences every
// result as untrusted. The loop sends arguments to the tool route. The client saves completed turns.
import { firstRead, followup, listProposal, readSubject, scopeRead, type ChatSubject } from "./followup";
import type { Proposal } from "../proposals";
import { summarize } from "./digest";
import { Journal, type JournalEntry } from "../journal";
import { ON_DEVICE_MODEL, type Availability } from "@/lib/ai/client/onDevice";
import { checkAssistantAnswer, answerSources, rememberLabel, type AssistantChecks } from "../checks";
import { NEXT_STEP_COPY } from "../client/copy";
import { ASSISTANT_MAX_STEPS } from "../client/limits";
import { ON_DEVICE_LANGUAGE_OPTIONS } from "../client/onDeviceProbe";
import { HandleError, HandleStore } from "../handles";
import type { AssistantSubject } from "../rules";
import { billVoteIds, contextVoteBill, emptyVoteAnswer, voteLookup, voterAnswer, voterPosition, withTrueSeats, withVoteNames } from "../votes";
import { callKey, FailedCalls } from "../failures";
import { bareNumber, plainAnswer } from "./plain";
import { ToolActivity } from "../activity";
import { dropContradictions, dropGuessedFilters, dropGuessedStates, dropUnseenIds, fillBillFromQuestion, fillCommitteeFromQuestion, fillPersonFromQuestion, idsIn, repairToolArgs } from "../subjectArgs";
import { handleArgumentNames } from "../resolve";
import { withStageLabels } from "../labels";
import { renameArgs } from "../coerce";
import type { TurnEvent } from "../turn";
import { collectUrls, fenceToolResult } from "../untrusted";
import {
  onDeviceResponseConstraint,
  onDeviceSystemPrompt,
  parseStep,
  type OnDeviceTool,
} from "./protocol";

/** Model steps in one on-device turn (plan 3.1; 500 since K-769, matching the key path). */
export const ON_DEVICE_MAX_STEPS = ASSISTANT_MAX_STEPS;

/**
 * K-826: "What does the text of Washington HB 1960 say about its effective date?" read the first
 * 4,000 of 60,193 characters and said the date was not given: "This act takes effect January 1,
 * 2028" is the last section, where a bill's effective date clause usually sits. For a question
 * about when a bill takes effect, a first page without that clause is followed by the text's end,
 * and the model is shown the end instead.
 */
const TAKES_EFFECT = /\b(effective date|take[sn]? effect|taking effect|in effect|goes? into effect|become[s]? effective|effective on)\b/i;
const CLAUSE = /\b(takes effect|take effect|is effective|are effective|effective date of this act)\b/i;
const END_CHARS = 3_000;
async function textEnd(question: string, value: unknown, post: (body: Record<string, unknown>) => Promise<Response>): Promise<unknown> {
  if (!TAKES_EFFECT.test(question) || !value || typeof value !== "object") return value;
  const page = value as { bill_id?: unknown; version_id?: unknown; text?: unknown; next_start?: unknown; total_chars?: unknown };
  const total = Number(page.total_chars);
  if (typeof page.next_start !== "number" || !Number.isFinite(total) || CLAUSE.test(String(page.text ?? ""))) return value;
  try {
    const response = await post({ name: "get_bill_text", args: {
      bill_id: page.bill_id, version_id: page.version_id, start: Math.max(page.next_start, total - END_CHARS), max_chars: END_CHARS,
    } });
    if (!response.ok) return value;
    const body = (await response.json()) as { result?: unknown; isError?: unknown };
    if (body.isError === true || !body.result || typeof body.result !== "object") return value;
    return { ...(body.result as object), note: "Kestrel read the end of the text, where a bill says when it takes effect. The first page did not say." };
  } catch {
    return value;
  }
}

/** How many pages of one call the model may read in a turn (K-824). */
export const MAX_PAGES = 2;
/**
 * K-838: a question about recent votes is answered by the first page, which lists the newest
 * first. "How has Chris Corry voted recently?" followed the cursor until the turn timed out.
 */
const RECENT = /\b(recent(?:ly)?|lately|latest|newest|last (?:few|week|month))\b/i;
const ID_LIKE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The ids a call named by name, as the record it returned spells them (K-838). */
function resolvedIds(args: Record<string, unknown>, result: unknown): [string, string][] {
  if (!result || typeof result !== "object") return [];
  const row = result as Record<string, unknown>;
  const out: [string, string][] = [];
  for (const [key, value] of Object.entries(args)) {
    if (!key.endsWith("_id") || typeof value !== "string" || !value.trim() || ID_LIKE.test(value)) continue;
    const nested = row[key.slice(0, -3)];
    const found = row[key] ?? (nested && typeof nested === "object" ? (nested as Record<string, unknown>)[key] : undefined);
    if (typeof found === "string" && ID_LIKE.test(found)) out.push([value, found]);
  }
  return out;
}

/** Tools whose summary is itself a list of bills a reader can be given (K-840). */
const LIST_TOOLS = new Set(["find_bills", "search_bills", "get_list"]);
/** K-840: "How has Chris Corry voted recently?" asked for 100 votes in one page and timed out. */
const RECENT_VOTES_PAGE = 25;

/** The arguments that only choose a page or its size. */
const PAGING_ARGS = new Set(["cursor", "start", "offset", "page", "limit", "max_chars"]);
function withoutPaging(args: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(args).filter(([key]) => !PAGING_ARGS.has(key)));
}

/** Characters one fenced tool result may carry on device; a longer one is cut with a note. */
export const ON_DEVICE_RESULT_CHARS = 6_000;

// COPY: Neon
export const TOO_LARGE = "Too large for the on-device model. Use your own key for this question.";

/** The most recent history messages a turn carries, and how long each may be. */
const MAX_HISTORY = 6;
const MAX_HISTORY_CHARS = 2_000;

/**
 * The inputs and outputs both calls request, shared with the drawer's probe so the state checked is
 * always the state created (K-769).
 */
const LANGUAGE_OPTIONS = ON_DEVICE_LANGUAGE_OPTIONS;

export type OnDeviceHistoryMessage = { role: "user" | "assistant"; content: string };

export type OnDeviceTurnInput = {
  question: string;
  checkpointId?: string;
  checkpoint?: JournalEntry[];
  onCheckpoint?: (entries: JournalEntry[]) => void;
  /** The last few messages, newest last; the loop keeps only the most recent few. */
  history?: readonly OnDeviceHistoryMessage[];
  previous?: ChatSubject;
  page?: string | null;
  /** The page's subject, until the reader removes the context chip (K-796). */
  subject?: AssistantSubject | null;
  signal?: AbortSignal;
  /** Chrome starts a download only in a user click, so the caller says it had one. */
  allowDownload?: boolean;
};

type DownloadMonitor = {
  addEventListener(type: "downloadprogress", fn: (event: { loaded: number }) => void): void;
};

export type LanguageModelSession = {
  prompt(input: string, options?: { signal?: AbortSignal; responseConstraint?: unknown }): Promise<string>;
  destroy(): void;
  /** Chrome reports the session's input budget; all three are optional and may be absent. */
  inputQuota?: number;
  inputUsage?: number;
  measureInputUsage?(text: string): Promise<number> | number;
};

export type LanguageModelApi = {
  availability(options?: Record<string, unknown>): Promise<Exclude<Availability, "unsupported">>;
  create(options?: {
    initialPrompts?: { role: "system" | "user" | "assistant"; content: string }[];
    signal?: AbortSignal;
    monitor?: (monitor: DownloadMonitor) => void;
    expectedInputs?: { type: "text"; languages: string[] }[];
    expectedOutputs?: { type: "text"; languages: string[] }[];
  }): Promise<LanguageModelSession>;
};

/** A stop that ended the turn without an answer. */
export type OnDeviceStop =
  | "steps"
  | "invalid"
  | "context"
  | "rate"
  | "cap"
  | "free"
  | "budget"
  | "signed_out"
  | "downloadable"
  | "downloading";

export type OnDeviceResult = {
  status: "done" | "stopped" | "failed" | "aborted";
  answer?: string;
  checks?: AssistantChecks;
  /** One plain line for each tool step, such as "Searched bills". */
  steps: string[];
  /** The Kestrel addresses this turn's tool results carried. */
  sources: string[];
  stopped?: OnDeviceStop;
  model: typeof ON_DEVICE_MODEL;
  mode: "on_device";
  /** The on-device model is always labelled as limited (plan 2). */
  limited: true;
  /** What the browser reported at the start: unsupported, unavailable, downloadable, downloading, or available. */
  availability: Availability;
};

/** One download-progress event beside the turn's usual events. */
export type OnDeviceDownloadEvent = { type: "download"; loaded: number; availability?: Availability };

/** The events the drawer already renders, plus the download's progress. */
export type OnDeviceEvent = TurnEvent | OnDeviceDownloadEvent;

export type OnDeviceDeps = {
  /** The `LanguageModel` global; tests inject a stub. `null` means the browser has none. */
  languageModel?: LanguageModelApi | null;
  fetch?: typeof fetch;
  now?: () => number;
  /** The page origin for the answer's link check; the browser's own by default. */
  origin?: string;
  onEvent?: (event: OnDeviceEvent) => void;
  /** 0 to 1 while Chrome downloads the model. */
  onDownload?: (loaded: number) => void;
};

function globalLanguageModel(): LanguageModelApi | null {
  const g = globalThis as { LanguageModel?: LanguageModelApi };
  return typeof g.LanguageModel?.availability === "function" ? g.LanguageModel : null;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function textOf(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

/** Chrome's small input quota; older builds throw a plain Error that carries only the name. */
function isQuotaExceeded(error: unknown): boolean {
  return isObject(error) && error.name === "QuotaExceededError";
}

function base(
  state: Availability,
  steps: string[] = [],
  sources: string[] = [],
): Pick<OnDeviceResult, "steps" | "sources" | "model" | "mode" | "limited" | "availability"> {
  return {
    steps,
    sources,
    model: ON_DEVICE_MODEL,
    mode: "on_device" as const,
    limited: true as const,
    availability: state,
  };
}

function originOf(deps: OnDeviceDeps): string {
  if (deps.origin !== undefined) return deps.origin;
  return typeof globalThis.location?.origin === "string" ? globalThis.location.origin : "";
}

// COPY: Neon
const TOOL_LABELS: Record<string, string> = {
  find_bills: "Searched bills",
  count_bills: "Counted bills",
  compare_votes: "Compared votes",
  get_bill: "Read a bill",
  get_bill_text: "Read bill text",
  get_vote: "Read a roll call",
  get_person: "Read a legislator",
  get_person_votes: "Read a legislator's votes",
  get_committee: "Read a committee",
  get_hearings: "Read hearings",
  get_dashboard: "Read a dashboard",
  get_trends: "Read trends",
  get_district: "Read a district",
  get_ai_answers: "Read saved answers",
  get_list: "Read a list",
  propose_add_to_list: "Proposed adding a bill to a list",
  // COPY: Neon
  query: "Ran a query",
};

/** One plain line for a tool step, as the drawer shows it. */
export function stepLine(name: string, args: Record<string, unknown>, value?: unknown): string {
  if (name === "get_bill" && isObject(value)) {
    const identifier = textOf(value.identifier);
    if (identifier) return `Read ${identifier}`;
  }
  // COPY: Neon
  const label = TOOL_LABELS[name] ?? `Called ${name}`;
  const bits: string[] = [];
  const query = textOf(args.query)?.trim();
  if (query) bits.push(query);
  if (Array.isArray(args.states)) {
    const states = args.states.filter((state): state is string => typeof state === "string");
    if (states.length) bits.push(states.join(", "));
  }
  const identifier = textOf(args.identifier)?.trim();
  if (identifier) bits.push(identifier);
  return bits.length ? `${label}: ${bits.join(", ")}` : label;
}

/** `text` cut to the on-device cap, with the cut stated where the model reads it. */
function cutResult(text: string, limit = ON_DEVICE_RESULT_CHARS): string {
  if (text.length <= limit) return text;
  // COPY: Neon
  const note = `\n[The result was cut to ${limit.toLocaleString("en-US")} characters to fit the on-device model.]`;
  return `${text.slice(0, Math.max(0, limit - note.length))}${note}`;
}

/** A question about what a bill's text says (K-832). */
const ASKS_TEXT = /\b(?:the )?(?:bill )?text\b|\bwording\b|\bwhat does (?:the bill|it|[A-Z.]+\s?\d+) say\b/i;

/** An answer that asks the reader for details instead of reading (K-831). */
const ASKS_BACK = /\b(I need to know|please (?:provide|specify|tell me|clarify)|could you (?:provide|specify|clarify)|which (?:bills?|list|workspace|state) (?:are you|do you)|can you (?:provide|specify))\b/i;

/** An answer that says the records do not hold what was asked (K-806). */
const NOT_COVERED = /\b(does not say|do(?:es)? not (?:cover|say|mention|include|contain|provide)|no (?:information|records?|data)|not (?:available|provided|mentioned)|cannot (?:answer|find|determine|tell)|(?:don['’]t|do not) know)\b/i;

function argumentNames(tool: OnDeviceTool): string[] {
  const properties = tool.inputSchema.properties;
  return isObject(properties) ? Object.keys(properties) : [];
}

// COPY: Neon
/** An answer that says nothing was found or that it cannot answer (K-828). */
const EMPTY_ANSWER = /\b((?:sufficient|enough) information|could not retrieve|did not return|returned no|no (?:results?|records?|matches|information|data)|not enough information|unable to (?:answer|find|determine)|cannot (?:answer|find|determine)|could not find|does not (?:contain|say|include|provide))\b/i;

/**
 * K-828: after a tool result the small model answered only the part of the question that result
 * covered: "Who sponsored Washington HB 1960, and how did the House vote on it?" gave the vote and
 * no sponsor. Each tool result ends with the question again.
 */
function questionReminder(question: string): string {
  return `\nThe question: ${question.slice(0, 300)}\nAnswer every part of it from the records read so far, or call the next tool it needs.`;
}

function correctionPrompt(reason: string): string {
  return (
    `Your last reply was not valid for this protocol (${reason}). ` +
    'Reply again with exactly one JSON object and nothing else: {"tool": "<name>", "args": {...}} or {"answer": "<markdown>"}.'
  );
}

type ToolPresentation = {
  ok: boolean;
  content: string;
  message?: string;
  handle?: string;
  row_count?: number;
  line?: string;
};

type RunState = {
  store: HandleStore;
  urls: Set<string>;
  source: string[];
  lines: string[];
};

async function presentToolResult(
  name: string,
  value: unknown,
  args: Record<string, unknown>,
  run: RunState,
): Promise<ToolPresentation> {
  collectUrls(value, run.urls);
  run.source.push(typeof value === "string" ? value : JSON.stringify(value));
  let presented: unknown;
  try {
    // Stage codes reach the model with the site's own labels (K-805); the tool output stays as MCP returns it.
    presented = withStageLabels(withVoteNames(name, value, run.store.present(value, name)));
  } catch (error) {
    if (error instanceof HandleError) {
      return { ok: false, content: fenceToolResult(name, error.message), message: error.message };
    }
    throw error;
  }
  const shown = isObject(presented) ? presented : {};
  const summary = summarize(name, value);
  run.lines.push(stepLine(name, args, value));
  return {
    ok: true,
    // A plain summary of a bill or vote comes first, and the record follows it (K-822).
    // The summary's length comes out of the record's share, so the whole result keeps its cap.
    content: fenceToolResult(name, summary
      ? `${summary}\n\nThe record:\n${cutResult(JSON.stringify(presented ?? null), Math.max(2_000, ON_DEVICE_RESULT_CHARS - summary.length))}`
      : cutResult(JSON.stringify(presented ?? null))),
    ...(typeof shown.handle === "string" ? { handle: shown.handle } : {}),
    ...(typeof shown.row_count === "number" ? { row_count: shown.row_count } : {}),
  };
}

/**
 * Run one on-device turn. The browser's model answers steps until it gives the answer or the
 * 500-step limit. Injected instructions in a result are fenced as untrusted; the loop's next call
 * is only what the model itself chose.
 */
export async function runOnDeviceTurn(input: OnDeviceTurnInput, deps: OnDeviceDeps = {}): Promise<OnDeviceResult> {
  const now = deps.now ?? Date.now;
  const started = now();
  const fetcher = deps.fetch ?? fetch;
  const emit = (event: OnDeviceEvent) => { if (!journal.replaying) deps.onEvent?.(event); };
  const origin = originOf(deps);
  const signal = input.signal;
  const entries = structuredClone(input.checkpoint ?? []);
  const journal = new Journal(entries, (entry) => input.onCheckpoint?.([...entries, entry]));

  const languageModel = deps.languageModel === undefined ? globalLanguageModel() : deps.languageModel;
  if (!languageModel) {
    emit({ type: "error", kind: "internal" });
    return { status: "failed", ...base("unsupported") };
  }

  let availability: Availability;
  try {
    availability = await languageModel.availability(LANGUAGE_OPTIONS);
  } catch {
    availability = "unavailable";
  }
  if (availability === "unavailable") {
    emit({ type: "error", kind: "internal" });
    return { status: "failed", ...base(availability) };
  }
  if (availability === "downloadable" && !input.allowDownload || availability === "downloading" && !input.allowDownload && !input.checkpoint?.length) {
    return { status: "stopped", ...base(availability), stopped: availability };
  }
  const downloading = availability === "downloadable" || availability === "downloading";

  const post = async (body: Record<string, unknown>) => {
    const result = await journal.run("http", body, async () => {
      const response = await fetcher("/api/assistant/tool", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
      return { status: response.status, body: await response.json() };
    });
    return Response.json(result.body, { status: result.status });
  };

  let start: { turn?: unknown; tools?: unknown };
  try {
    const response = await post({ start: true, ...(input.checkpointId ? { checkpointId: input.checkpointId } : {}) });
    if (response.status === 401) {
      return { status: "stopped", ...base(availability), stopped: "signed_out" };
    }
    if (!response.ok) {
      emit({ type: "error", kind: "internal" });
      return { status: "failed", ...base(availability) };
    }
    start = (await response.json().catch(() => ({}))) as { turn?: unknown; tools?: unknown };
  } catch {
    if (signal?.aborted) {
      emit({ type: "error", kind: "aborted" });
      return { status: "aborted", ...base(availability) };
    }
    emit({ type: "error", kind: "internal" });
    return { status: "failed", ...base(availability) };
  }

  const turn = textOf(start.turn);
  const tools = Array.isArray(start.tools)
    ? start.tools.filter((tool): tool is OnDeviceTool => {
        if (!isObject(tool)) return false;
        return typeof tool.name === "string" && typeof tool.description === "string" && isObject(tool.inputSchema);
      })
    : [];
  if (!turn) {
    emit({ type: "error", kind: "internal" });
    return { status: "failed", ...base(availability) };
  }

  // The model cannot request a card. Only an explicit follow-up with both records resolved can.
  const reads = tools.filter(tool => tool.name !== "propose_add_to_list");
  const toolNames = reads.map((tool) => tool.name);
  const carried = followup(input.question, input.previous);
  const subject = carried ?? input.subject;
  let primary = carried;
  let planned = firstRead(input.question, carried, toolNames);
  const question = carried ? input.question + " " + carried.title + " " + (carried.state ?? "") : input.question;
  const context = question + " " + (input.page ?? "") + " " + JSON.stringify(subject ?? "");
  const constraint = onDeviceResponseConstraint(toolNames);
  const system = onDeviceSystemPrompt(reads, input.page, subject);
  const history = (input.history ?? [])
    .slice(-MAX_HISTORY)
    .map((message) => ({ role: message.role, content: message.content.slice(0, MAX_HISTORY_CHARS) }));

  const run: RunState = { store: new HandleStore(), urls: new Set<string>(), source: [], lines: [] };
  let session: LanguageModelSession | null = null;
  let stepCount = 0;
  let corrected = false;
  let groundingNudged = false;
  // K-828: results that held records, so an answer of "no results" after a later empty call is
  // sent back to them once.
  const goodReads: { name: string; content: string; summary: string }[] = [];
  let recalled = false;
  // K-832: tools that returned a record this turn, and whether the text nudge was used.
  const okTools = new Set<string>();
  let textNudged = false;
  let sentenceNudged = false;
  const readCalls = new Set<string>();
  // Reads of one call's pages, keyed without its paging arguments (K-824).
  const pageReads = new Map<string, number>();
  // K-838: a name the server resolved, so the same record read again by its id is a repeat.
  const aliases = new Map<string, string>();
  const unaliased = (args: Record<string, unknown>) =>
    Object.fromEntries(Object.entries(args).map(([k, v]) => [k, typeof v === "string" && aliases.has(v) ? aliases.get(v) : v]));
  let repeats = 0;
  let answer: string | null = null;
  let stopped: OnDeviceStop | null = null;
  let lastStepRefused = false;
  let prompt = input.question;
  const labels: Record<string, string> = {};
  const contextBill = contextVoteBill(input.question, subject);
  const votes: string[] = [];
  const requestedVotes = new Set<unknown>();
  // Every member a roll call named this turn, so the answer keeps the seats on record (K-1180).
  const members: Record<string, unknown>[] = [];
  const failures = new FailedCalls();
  const activity = new ToolActivity(subject);
  // Only the active subject and records read this turn can supply ids.
  const seenIds = new Set<string>(idsIn(subject));

  // A prompt too large for the model is not a failure: say so plainly and stop.
  const stopForContext = (): OnDeviceResult => {
    const checks = checkAssistantAnswer(TOO_LARGE, run.source.join("\n\n"), run.urls, origin);
    emit({ type: "done", answer: TOO_LARGE, checks });
    return { status: "stopped", answer: TOO_LARGE, checks, ...base(availability, run.lines, [...run.urls]), stopped: "context" };
  };

  try {
    try {
      session = await languageModel.create({
        ...LANGUAGE_OPTIONS,
        initialPrompts: [{ role: "system", content: system }, ...history,
          ...entries.filter((entry) => entry.kind === "model").flatMap((entry) => [
            { role: "user" as const, content: String(entry.input) }, { role: "assistant" as const, content: String(entry.value) },
          ])],
        signal,
        monitor: (monitor) =>
          monitor.addEventListener("downloadprogress", (event) => {
            // Chrome fires `downloadprogress` 0 and 1 even when the model is already on disk. A
            // turn that started "available" has nothing to download, so it shows no line (K-769).
            if (!downloading) return;
            deps.onDownload?.(event.loaded);
            emit({ type: "download", loaded: event.loaded, availability });
          }),
      });
    } catch {
      if (signal?.aborted) {
        emit({ type: "error", kind: "aborted" });
        return { status: "aborted", ...base(availability) };
      }
      emit({ type: "error", kind: "internal" });
      return { status: "failed", ...base(availability) };
    }
    const active = session;

    while (stepCount < ON_DEVICE_MAX_STEPS) {
      if (signal?.aborted) {
        emit({ type: "error", kind: "aborted" });
        return { status: "aborted", ...base(availability, run.lines, [...run.urls]) };
      }
      // Keep the context bounded across many steps: when the session reports its budget and can
      // measure the next prompt, stop before it would overflow (K-769 keeps the K-736 rule).
      if (
        !planned && !journal.replaying && !failures.stopped && typeof active.inputQuota === "number" &&
        typeof active.inputUsage === "number" &&
        typeof active.measureInputUsage === "function"
      ) {
        let measured: number | null = null;
        try {
          measured = await active.measureInputUsage(prompt);
        } catch {
          measured = null;
        }
        if (measured !== null && active.inputUsage + measured > active.inputQuota) {
          return stopForContext();
        }
      }
      stepCount += 1;
      emit({ type: "step", step: stepCount, maxSteps: ON_DEVICE_MAX_STEPS, elapsedMs: now() - started });

      const vote = failures.stopped ? undefined : votes.shift();
      const direct = planned;
      planned = undefined;
      let reply: string;
      try {
        const nextPrompt = failures.stopped ? prompt + "\n" + failures.instruction : prompt;
        reply = vote || direct ? "" : await journal.run("model", nextPrompt, () => active.prompt(nextPrompt, { signal, responseConstraint: constraint }));
      } catch (error) {
        if (signal?.aborted) {
          emit({ type: "error", kind: "aborted" });
          return { status: "aborted", ...base(availability, run.lines, [...run.urls]) };
        }
        if (failures.stopped) { answer = failures.finish(""); break; }
        if (isQuotaExceeded(error)) return stopForContext();
        emit({ type: "error", kind: "internal" });
        return { status: "failed", ...base(availability, run.lines, [...run.urls]) };
      }

      let step = direct ? { kind: "tool" as const, ...direct } : vote
        ? { kind: "tool" as const, name: "get_vote", args: { vote_id: vote } }
        : parseStep(reply, toolNames);
      if (!failures.stopped && stepCount === 1 && step.kind === "answer" && contextBill && toolNames.includes("get_bill")) {
        step = { kind: "tool", name: "get_bill", args: { bill_id: contextBill } };
      }
      if (failures.stopped) {
        answer = failures.finish(step.kind === "answer" ? withTrueSeats(plainAnswer(step.text, toolNames), members) : "");
        break;
      }
      if (step.kind === "answer") {
        const nudge = failures.nudge(step.text) ?? (stepCount < ON_DEVICE_MAX_STEPS ? failures.retry() : undefined);
        if (nudge) {
          prompt = nudge;
          continue;
        }
        // K-806: "How many bills has New York enacted?" answered "The text does not say." before
        // reading anything. A first answer that says the records do not cover the question, when
        // no record has been read, gets one more turn to call a tool.
        // K-831: "What changed on my bills this week?" asked the reader which bills, before reading
        // the workspace's own changes. A first answer that asks for details is treated the same way.
        if (!run.lines.length && !groundingNudged && (NOT_COVERED.test(step.text) || ASKS_BACK.test(step.text)) && stepCount < ON_DEVICE_MAX_STEPS) {
          groundingNudged = true;
          prompt = "You have not read any Kestrel records yet. Call the tool that answers the question, then answer from its result.";
          continue;
        }
        // K-832: "What does the text of Washington HB 1960 say about its effective date?" was
        // answered from a search result. A question about a bill's text, answered before any text
        // was read, gets one more turn to read it.
        if (!textNudged && ASKS_TEXT.test(input.question) && toolNames.includes("get_bill_text") && !okTools.has("get_bill_text") && stepCount < ON_DEVICE_MAX_STEPS) {
          textNudged = true;
          prompt = `The question asks what the bill's text says, and no text has been read. Call get_bill_text with the bill_id, then answer from the text.${questionReminder(input.question)}`;
          continue;
        }
        // K-828: "Compare how Chris Corry and Drew Stokesbary voted" read the comparison, called a
        // tool that found nothing, and answered "The query did not return any results". An answer
        // that finds nothing after a result that held records is sent back to that result once.
        // K-834: the first good read is the one the question asked for ("compare" read
        // compare_votes, then wandered into get_vote); the last is sent too when it differs.
        const first = goodReads[0];
        const last = goodReads[goodReads.length - 1];
        if (!recalled && first && last && EMPTY_ANSWER.test(step.text) && stepCount < ON_DEVICE_MAX_STEPS) {
          recalled = true;
          const reads = first === last ? [first] : [first, last];
          prompt = `Kestrel's earlier results have records for this question. Answer from them, not from a later empty or failed result.\n${reads.map((r) => `From ${r.name}:\n${r.content}`).join("\n")}${questionReminder(input.question)}`;
          continue;
        }
        // K-840: "What bills has Chris Corry sponsored this session?" found 213 bills, was sent back
        // to them, and still answered "The record does not contain information about bills
        // sponsored by Chris Corry." A second empty answer after a bill list is answered from that
        // list, in Kestrel's own words.
        const listed = goodReads.find((r) => LIST_TOOLS.has(r.name));
        if (recalled && listed && EMPTY_ANSWER.test(step.text)) {
          answer = listed.summary.replace(/^Summary of this record, in plain words:\n/, "");
          break;
        }
        // K-836: "How many bills has New York passed this session?" was answered "264". A bare
        // number is sent back once for a full sentence; if it comes back bare again, Kestrel words it.
        const bare = bareNumber(step.text);
        if (bare && !sentenceNudged && stepCount < ON_DEVICE_MAX_STEPS) {
          sentenceNudged = true;
          prompt = `The question: ${input.question.slice(0, 300)}\nYour answer was only "${bare}". Answer again in one full sentence that says what ${bare} counts, using the words of the question. Do not call a tool.`;
          continue;
        }
        // Only the model's own words are put in plain words (K-827); Kestrel's messages stay as written.
        answer = bare && okTools.has("count_bills") ? `Kestrel's records count ${bare} bills for this question.` : withTrueSeats(plainAnswer(step.text, toolNames), members);
        break;
      }
      if (step.kind === "invalid") {
        if (!corrected && stepCount < ON_DEVICE_MAX_STEPS) {
          corrected = true;
          prompt = correctionPrompt(step.reason);
          continue;
        }
        stopped = "invalid";
        break;
      }

      corrected = false;
      if (stepCount === 1 && toolNames.includes("get_bill")) {
        step = { kind: "tool", ...voteLookup(input.question, step.name, step.args) };
      }
      // search_bills cannot filter by sponsor. Keep the person constraint on subsequent searches.
      if (carried?.type === "person" && step.name === "search_bills" && toolNames.includes("find_bills")) {
        step = { ...step, name: "find_bills" };
      }
      const tool = tools.find((item) => item.name === step.name);
      // Seed the page subject's real id into a call that named the page instead (K-797).
      const filtered = dropContradictions(step.name, dropGuessedFilters(dropGuessedStates(step.args, context), context, now()), input.question, now());
      const knownArgs = dropUnseenIds(step.name, repairToolArgs(step.name, filtered, subject), seenIds, question);
      const billArgs = fillBillFromQuestion(step.name, knownArgs, question);
      const personArgs = fillPersonFromQuestion(step.name, billArgs, question);
      const filled = fillCommitteeFromQuestion(step.name, personArgs, question);
      const args = activity.args(step.name, scopeRead(step.name, filled, carried));
      if (step.name === "get_vote" && args.bill_id && voterPosition(input.question) === "Aye") args.include_aye = true;
      if (step.name === "get_person_votes" && RECENT.test(input.question)) args.limit = Math.min(Number(args.limit) || RECENT_VOTES_PAGE, RECENT_VOTES_PAGE);
      if (step.name === "get_bill_text") args.max_chars = Math.min(Number(args.max_chars) || 4000, 4000);
      const row = activity.describe(step.name, args, "step-" + stepCount);
      const repeated = failures.repeat(step.name, args);
      if (repeated) {
        emit({ type: "activity", activity: { ...row, status: "failed", reason: failures.reason } });
        run.lines.push("Refused: " + row.label + " — " + failures.reason);
        prompt = repeated;
        continue;
      }
      // K-812: the same successful call again reads nothing new. "Add HB 1960 to my first list" has
      // no action tool on device, and the model read the bill seven times until it was stopped.
      // The first repeat asks for an answer, the second insists, and the third ends the turn.
      const readKey = callKey(step.name, unaliased(args));
      // K-824: the next page is a new call, so the check above let "How has Chris Corry voted
      // recently?" follow get_person_votes' cursor thirteen times until the turn timed out. A call
      // read MAX_PAGES times with only its paging arguments changed counts as a repeat too.
      const pageKey = callKey(step.name, withoutPaging(unaliased(args)));
      const pageLimit = step.name === "get_person_votes" && RECENT.test(input.question) ? 1 : MAX_PAGES;
      const paged = (pageReads.get(pageKey) ?? 0) >= pageLimit;
      if (readCalls.has(readKey) || paged) {
        repeats += 1;
        if (repeats >= 3) break;
        prompt = repeats === 1
          ? paged
            ? "You already read enough pages of this result. Answer from the records you have, or call a different tool."
            : "You already read this result. Answer from the records you have, or call a different tool."
          : "Stop calling tools. Answer now using the records already read.";
        continue;
      }
      emit({ type: "activity", activity: row });
      // "state" where the tool takes a "states" list becomes that list (K-807). The server reads a
      // bill number, a name and a state for the lookups (K-803, K-804); any other name the tool does
      // not take is dropped below.
      if (tool) {
        const renamed = renameArgs(tool.inputSchema as Parameters<typeof renameArgs>[0], args);
        for (const key of Object.keys(args)) if (!(key in renamed)) delete args[key];
        Object.assign(args, renamed);
      }
      const known = tool ? [...argumentNames(tool), ...handleArgumentNames(tool.name)] : [];
      const unknown = tool ? Object.keys(args).filter((key) => !known.includes(key)) : [];
      let presented: ToolPresentation;
      let lastResult: unknown;
      if (!tool) {
        // COPY: Neon
        const message = `Unknown tool: ${step.name}.`;
        presented = { ok: false, content: fenceToolResult(step.name, message), message };
        run.lines.push(stepLine(step.name, args));
      } else {
        // K-807: a small model adds arguments a tool does not take ("limit" on get_bill). Refusing
        // the whole call ended the turn on the refusal; the extra names are dropped instead, and
        // the result says so.
        for (const key of unknown) delete args[key];
        let response: Response;
        try {
          response = await post({ turn, name: step.name, args, ...(input.checkpointId ? { callId: "step-" + stepCount } : {}) });
        } catch {
          if (signal?.aborted) {
            emit({ type: "error", kind: "aborted" });
            return { status: "aborted", ...base(availability, run.lines, [...run.urls]) };
          }
          emit({ type: "error", kind: "internal" });
          return { status: "failed", ...base(availability, run.lines, [...run.urls]) };
        }

        if (response.status === 401) {
          stopped = "signed_out";
          break;
        }
        if (!response.ok) {
          // COPY: Neon
          const body = await response.json().catch(() => ({})) as { message?: string };
          const message = body.message ?? "Kestrel could not read that record (HTTP " + response.status + ").";
          presented = { ok: false, content: fenceToolResult(step.name, message), message };
          run.lines.push(stepLine(step.name, args));
        } else {
          const body = (await response.json().catch(() => ({}))) as { result?: unknown; isError?: unknown; message?: unknown };
          if (body.isError === true) {
            // COPY: Neon
            const message = textOf(body.message) ?? "Kestrel could not read that record. Try another.";
            presented = { ok: false, content: fenceToolResult(step.name, message), message };
            run.lines.push(stepLine(step.name, args));
          } else {
            lastResult = body.result;
            answer = emptyVoteAnswer(input.question, step.name, body.result) ?? null;
            const found = readSubject(step.name, body.result, input.question);
            primary ??= found;
            if (step.name === "get_bill" && tools.some(t => t.name === "propose_add_to_list")) {
              planned = listProposal(input.question, carried, found);
            }
            if (step.name === "propose_add_to_list") {
              const card = body.result as Proposal;
              emit({ type: "proposal", id: card.id, workspace: card.workspace, items: card.items });
              // COPY: Neon
              answer = "Review the proposed change below. Nothing has been added yet.";
            }
            activity.remember(body.result);
            for (const id of idsIn(body.result)) seenIds.add(id);
            if (!run.source.length && step.name === "get_vote" && args.bill_id) {
              answer = voterAnswer(input.question, body.result) ?? answer;
            }
            rememberLabel(labels, step.name, body.result);
            if (step.name === "get_vote") {
              requestedVotes.add(args.vote_id);
              const cast = (body.result as { members?: unknown } | null)?.members;
              if (Array.isArray(cast)) members.push(...cast.filter((m): m is Record<string, unknown> => !!m && typeof m === "object"));
            }
            if (step.name === "get_bill" && toolNames.includes("get_vote")) {
              votes.push(...billVoteIds(input.question, body.result).filter((id) => !requestedVotes.has(id)));
            }
            const result = step.name === "get_bill_text" ? await textEnd(input.question, body.result, (more) => post({ turn, ...more, ...(input.checkpointId ? { callId: "step-" + stepCount + "-end" } : {}) })) : body.result;
            presented = await presentToolResult(step.name, result, args, run);
            if (presented.ok) okTools.add(step.name);
            const summary = presented.ok ? summarize(step.name, result) : null;
            if (summary && !/\bNo recorded votes\b/.test(summary)) goodReads.push({ name: step.name, content: presented.content, summary });
          }
        }
      }

      if (tool && unknown.length && presented.ok) {
        presented = { ...presented, content: presented.content + `\nKestrel ignored ${unknown.join(", ")}, which ${tool.name} does not take.` };
      }
      failures.record(step.name, args, presented.ok, presented.message);
      if (presented.ok) {
        for (const [name, id] of resolvedIds(args, lastResult)) aliases.set(name, id);
        const keyed = unaliased(args);
        readCalls.add(readKey).add(callKey(step.name, keyed));
        const pages = (pageReads.get(pageKey) ?? 0) + 1;
        pageReads.set(pageKey, pages);
        pageReads.set(callKey(step.name, withoutPaging(keyed)), pages);
      }
      const finished = { ...activity.describe(step.name, args, row.id), status: presented.ok ? "done" as const : "failed" as const, reason: presented.message };
      emit({ type: "activity", activity: finished });
      run.lines[run.lines.length - 1] = (presented.ok ? "" : "Refused: ") + finished.label + (finished.reason ? " — " + finished.reason : "");
      emit({
        type: "tool",
        name: step.name,
        ok: presented.ok,
        ...(presented.message ? { message: presented.message } : {}),
        ...(presented.handle ? { handle: presented.handle } : {}),
        ...(presented.row_count !== undefined ? { row_count: presented.row_count } : {}),
      });
      if (step.name === "propose_add_to_list" && !presented.ok) {
        // COPY: Neon
        answer = "Kestrel couldn't prepare the list change. Nothing was added.";
      }
      if (answer) break;
      lastStepRefused = !presented.ok;
      prompt = (vote ? prompt + "\n" + presented.content : presented.content) + questionReminder(input.question);
      if (step.name === "get_person_votes" && carried?.type === "person") {
        prompt += "\nUse recent bill titles and the member's Aye and Nay votes. Distinguish procedural votes from final passage.";
      }
      if (step.name === "get_person") {
        prompt += "\nFor a profile, briefly name committees, the sponsored bill count and two recent bills when available. Leave out internal IDs.";
      }
    }

    if (answer !== null) {
      // COPY: Neon
      if (!answer.trim()) answer = "I couldn't find enough detail to answer that question.";
      const checks = checkAssistantAnswer(answer, run.source.join("\n\n"), run.urls, origin);
      if (primary) checks.subject = primary;
      const sources = answerSources(answer, checks, run.urls, labels, origin);
      emit({ type: "done", answer, checks });
      return { status: "done", answer, checks, ...base(availability, run.lines, sources) };
    }

    if (stopped !== null) {
      if (stopped === "invalid") emit({ type: "error", kind: "internal" });
      return { status: "stopped", ...base(availability, run.lines, [...run.urls]), stopped };
    }

    // The step limit without an answer: a turn whose last step was a refusal says what to try
    // next; any other says plainly that it ran out of steps (K-797).
    const finalAnswer = failures.stopped ? failures.finish("") : lastStepRefused ? NEXT_STEP_COPY : TOO_LARGE;
    const checks = checkAssistantAnswer(finalAnswer, run.source.join("\n\n"), run.urls, origin);
    emit({ type: "done", answer: finalAnswer, checks, stopped: "steps" });
    return { status: "stopped", answer: finalAnswer, checks, ...base(availability, run.lines, [...run.urls]), stopped: "steps" };
  } finally {
    session?.destroy();
  }
}
