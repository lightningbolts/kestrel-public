// The browser's side of POST /api/assistant/turn (K-737, decision 0718). A turn streams server-sent
// events: a line per step, the tools it read, the answer and its checks, and, for run_code, the code
// and a resume token. The code runs in K-742's sandbox on this machine, then the same route is
// posted the resume with the code's result. Stop aborts the request, never the provider directly.
import type { JournalEntry } from "../journal";
import type { Activity } from "../activity";
import { chartOf, type ChatChart } from "../chart";
import { readSse } from "@/lib/ai/providers/sse";
import type { KeyProvider } from "@/lib/ai/providers/types";
import type { AssistantSubject } from "../rules";
import { ASSISTANT_MAX_STEPS } from "./limits";

export type AssistantMessage = { role: "user" | "assistant"; text: string };

export type AssistantRequest = {
  provider: KeyProvider;
  model: string;
  messages: AssistantMessage[];
  page?: string | null;
  /** The page's subject, until the reader removes the context chip (K-796). */
  subject?: AssistantSubject | null;
};

export type AssistantChecksView = {
  subject?: import("../onDevice/followup").ChatSubject;
  ok: boolean;
  nonEmpty: boolean;
  links: { checked: number; unverified: string[]; labels?: Record<string, string> };
  numbers: { checked: number; missing: string[] };
  voteWords: boolean;
  /** The charts drawn with the answer, kept with it when the chat is saved (K-1071). */
  charts?: ChatChart[];
};

/** One row on an action card (K-739): what will change, and the server action's own arguments. */
export type ProposalItemView = {
  kind: string;
  label: string;
  args: Record<string, unknown>;
};

/** The card the model proposed; Confirm calls the existing server action, never the model. */
export type ProposalView = {
  id: string;
  workspace: { id: string; name: string };
  items: ProposalItemView[];
};

export type ClientTurnEvent =
  | { type: "reset" | "reconnecting" }
  | { type: "checkpoint"; entry: JournalEntry; index: number; stage: string }
  | { type: "activity"; activity: Activity }
  | { type: "step"; step: number; maxSteps: number; elapsedMs: number }
  | { type: "tool"; name: string; ok: boolean; message?: string; handle?: string; row_count?: number }
  | { type: "text"; text: string }
  | { type: "code"; code: string; handles: Record<string, unknown[]> }
  | { type: "resume"; state: unknown }
  | { type: "proposal"; id: string; workspace: { id: string; name: string }; items: ProposalItemView[] }
  | { type: "chart"; chart: ChatChart }
  | { type: "done"; answer: string; checks: AssistantChecksView; stopped?: "steps" | "time" }
  | { type: "error"; kind: string };

export type TurnErrorKind =
  | "signed_out"
  | "no_model"
  | "daily_limit"
  | "tool_cap"
  | "provider_limited"
  | "overloaded"
  | "refused"
  | "key_rejected"
  | "interrupted"
  | "no_text"
  | "provider_error"
  | "too_large"
  | "internal";

export type TurnOutcome =
  | { status: "done" }
  | { status: "stopped" }
  | { status: "error"; error: TurnErrorKind };

export type RunAssistantTurnOptions = {
  sleep?: (ms: number) => Promise<void>;
  checkpointId?: string;
  checkpointBody?: Record<string, unknown>;
  onCheckpointBody?: (body: Record<string, unknown>) => void;
  request: AssistantRequest;
  key: string;
  signal?: AbortSignal;
  onEvent?: (event: ClientTurnEvent) => void;
  fetch?: typeof fetch;
  /** Runs the model's code in the K-742 sandbox. Tests pass a stub. */
  runCode?: (code: string, handles: Record<string, unknown[]>) => Promise<unknown>;
};

type CodePayload = { code: string; handles: Record<string, unknown[]> };

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function textOf(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

/** The route's HTTP refusal, as the drawer's one plain state. */
async function errorFrom(res: Response): Promise<TurnErrorKind> {
  const body = (await res.json().catch(() => ({}))) as { error?: string };
  if (res.status === 401) return "signed_out";
  if (res.status === 429) return "daily_limit";
  if (res.status === 413) return "too_large";
  if (res.status === 400 && body.error === "key_required") return "no_model";
  if (res.status === 404 || body.error === "checkpoint_mismatch") return "interrupted";
  if (res.status === 400) return "internal";
  return "provider_error";
}

/** A provider's event kind, as the drawer's one plain state. */
export function errorKind(kind: string): TurnErrorKind {
  if (kind === "aborted") return "interrupted";
  if (kind === "bad_request") return "internal";
  if (kind === "resume_limit") return "too_large";
  if (kind === "provider_limited" || kind === "overloaded" || kind === "refused" ||
      kind === "key_rejected" || kind === "interrupted" || kind === "internal" || kind === "no_text") return kind;
  return "provider_error";
}

function proposalItemOf(value: unknown): ProposalItemView | null {
  if (!isObject(value)) return null;
  const kind = textOf(value.kind);
  const label = textOf(value.label);
  if (!kind || !label || !isObject(value.args)) return null;
  return { kind, label, args: value.args };
}

function proposalOf(data: Record<string, unknown>): ClientTurnEvent | null {
  const id = textOf(data.id);
  const workspace = isObject(data.workspace) ? data.workspace : null;
  const workspaceId = workspace ? textOf(workspace.id) : null;
  const workspaceName = workspace ? textOf(workspace.name) : null;
  if (!id || !workspaceId || !workspaceName || !Array.isArray(data.items)) return null;
  const items = data.items.map(proposalItemOf);
  if (items.length === 0 || items.some((item) => item === null)) return null;
  return {
    type: "proposal",
    id,
    workspace: { id: workspaceId, name: workspaceName },
    items: items as ProposalItemView[],
  };
}

function eventOf(name: string, data: Record<string, unknown>): ClientTurnEvent | null {
  switch (name) {
    case "reset": return { type: "reset" };
    case "checkpoint":
      return { type: "checkpoint", entry: data.entry as JournalEntry, index: Number(data.index), stage: String(data.stage) };
    case "activity":
      return isObject(data.activity) ? { type: "activity", activity: data.activity as Activity } : null;
    case "step":
      return {
        type: "step",
        step: typeof data.step === "number" ? data.step : 0,
        maxSteps: typeof data.maxSteps === "number" ? data.maxSteps : ASSISTANT_MAX_STEPS,
        elapsedMs: typeof data.elapsedMs === "number" ? data.elapsedMs : 0,
      };
    case "tool":
      return {
        type: "tool",
        name: textOf(data.name) ?? "tool",
        ok: data.ok === true,
        ...(textOf(data.message) ? { message: textOf(data.message)! } : {}),
        ...(textOf(data.handle) ? { handle: textOf(data.handle)! } : {}),
        ...(typeof data.row_count === "number" ? { row_count: data.row_count } : {}),
      };
    case "text":
      return { type: "text", text: textOf(data.text) ?? "" };
    case "code": {
      const handles = isObject(data.handles) ? (data.handles as Record<string, unknown[]>) : {};
      return { type: "code", code: textOf(data.code) ?? "", handles };
    }
    case "resume":
      return { type: "resume", state: data.state };
    case "proposal":
      return proposalOf(data);
    case "chart": {
      const chart = chartOf(data.chart);
      return chart ? { type: "chart", chart } : null;
    }
    case "done": {
      const checks = isObject(data.checks) ? (data.checks as AssistantChecksView) : null;
      if (!checks) return null;
      return {
        type: "done",
        answer: textOf(data.answer) ?? "",
        checks,
        ...(data.stopped === "steps" || data.stopped === "time" ? { stopped: data.stopped } : {}),
      };
    }
    case "error":
      return { type: "error", kind: textOf(data.kind) ?? "internal" };
    default:
      return null;
  }
}

/** The K-742 sandbox, loaded only when the model asks to run code. */
async function defaultRunCode(code: string, handles: Record<string, unknown[]>): Promise<unknown> {
  const { runInWorker } = await import("@/lib/assistant/sandbox/client");
  return runInWorker({ code, inputs: handles });
}

/**
 * Run one question to its answer. A run_code pause is resumed in this same call, so the caller sees
 * one continuous turn. The key goes only in X-AI-Key to Kestrel's own route.
 */
export async function runAssistantTurn(options: RunAssistantTurnOptions): Promise<TurnOutcome> {
  const send = options.fetch ?? fetch;
  const runCode = options.runCode ?? defaultRunCode;
  const base = {
    provider: options.request.provider,
    model: options.request.model,
    messages: options.request.messages,
    page: options.request.page ?? null,
    subject: options.request.subject ?? null,
  };
  let body: Record<string, unknown> = options.checkpointBody ?? { ...base, ...(options.checkpointId ? { checkpointId: options.checkpointId } : {}) };

  let retries = 0;
  const reconnect = async () => {
    if (!body.checkpointId || retries >= 2 || options.signal?.aborted) return false;
    options.onEvent?.({ type: "reconnecting" });
    const delay = ++retries * 1000;
    await (options.sleep?.(delay) ?? new Promise(resolve => setTimeout(resolve, delay)));
    return true;
  };
  for (;;) {
    if (options.signal?.aborted) return { status: "stopped" };
    options.onCheckpointBody?.(body);
    let code: CodePayload | null = null;
    let resume: unknown = null;
    let finished = false;
    try {
      const res = await send("/api/assistant/turn", {
        method: "POST",
        headers: { "content-type": "application/json", "x-ai-key": options.key, ...(retries ? { "x-ask-reconnect": "1" } : {}) },
        body: JSON.stringify(body),
        signal: options.signal,
      });
      if (!res.ok) {
        if ((res.status >= 500 || (retries && res.status === 404)) && await reconnect()) continue;
        const error = await errorFrom(res);
        return { status: "error", error: retries && error === "provider_error" ? "interrupted" : error };
      }
      if (!res.body) throw new Error("Missing turn stream");
      for await (const event of readSse(res.body, options.signal)) {
        let data: unknown;
        try {
          data = JSON.parse(event.data);
        } catch {
          continue;
        }
        if (!isObject(data)) continue;
        const parsed = eventOf(event.event, data);
        if (!parsed) continue;
        if (parsed.type === "code") code = { code: parsed.code, handles: parsed.handles };
        else if (parsed.type === "resume") resume = parsed.state;
        else if (parsed.type === "done") finished = true;
        else if (parsed.type === "error") {
          options.onEvent?.(parsed);
          return options.signal?.aborted ? { status: "stopped" } : { status: "error", error: parsed.kind === "bad_request" && body.resume ? "interrupted" : errorKind(parsed.kind) };
        }
        options.onEvent?.(parsed);
      }
    } catch {
      if (options.signal?.aborted) return { status: "stopped" };
      // A broken stream and a clean EOF without a terminal event resume identically.
    }

    if (finished) return { status: "done" };
    if (!code || resume == null) {
      if (await reconnect()) continue;
      return options.signal?.aborted ? { status: "stopped" } : { status: "error", error: "interrupted" };
    }
    if (options.signal?.aborted) return { status: "stopped" };

    let result: unknown;
    try {
      result = await runCode(code.code, code.handles);
    } catch {
      result = { ok: false, error: "code_error" };
    }
    if (options.signal?.aborted) return { status: "stopped" };
    body = { ...base, ...(options.checkpointId ? { checkpointId: options.checkpointId } : {}), resume, code_result: result };
    options.onCheckpointBody?.(body);
  }
}
