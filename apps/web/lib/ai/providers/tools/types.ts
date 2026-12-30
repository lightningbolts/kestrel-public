// The provider tool-use path (K-735, decision 0718). A second interface beside the K-700 text
// stream: the same plain-fetch, server-sent-events adapters, but the model may ask for tools. The
// key arrives per call and goes only to the provider in its own header; nothing here logs it, stores
// it, or puts it in a message.
import type { AiProvider } from "@kestrel/schema/ai";
import { ProviderError, kindOfStatus, type KeyProvider, type ProviderErrorKind } from "../types";

export type { KeyProvider };

export class StepError extends ProviderError {
  constructor(readonly detail: "malformed" | "refused" | "interrupted" | "no_text" | "overloaded", status: number | null = null) {
    super("provider_error", status);
  }
}

/**
 * One call the model asked for: its provider id (or ours), the tool name, and the arguments.
 * `providerMeta` carries a provider value the call must send back, such as Gemini's
 * `thoughtSignature` (K-735).
 */
export type ToolCall = {
  id: string;
  name: string;
  args: Record<string, unknown>;
  providerMeta?: Record<string, unknown>;
};

/** A tool as each provider needs it: a name, a description, and a JSON Schema. */
export type ToolDef = {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
};

/**
 * One conversation turn, in our own shape. The adapters translate it to each provider's wire
 * format. A tool result's `content` is already fenced as untrusted by the caller.
 */
export type ToolMessage =
  | { role: "user"; text: string }
  | { role: "assistant"; text: string; toolCalls: ToolCall[] }
  | { role: "tool"; callId: string; name: string; content: string };

/** What one provider call came to: tool calls, or the written answer. */
export type ToolOutcome = { toolCalls: ToolCall[] } | { text: string };

export type ToolStreamArgs = {
  key: string;
  model: string;
  system: string;
  messages: readonly ToolMessage[];
  tools: readonly ToolDef[];
  maxTokens: number;
  /** Waits between retries of a busy provider; tests pass a stub (K-845). */
  sleep?: (ms: number) => Promise<void>;
  temperature: number;
  signal?: AbortSignal;
  /** Tests pass a fetch that answers with a recorded fixture. */
  fetch?: typeof fetch;
};

export type ToolStreamEnd = {
  outcome: ToolOutcome;
  /** The text that came before any tool call (often empty when the model calls a tool). */
  text: string;
  /** The exact model id the provider says answered. */
  model: string;
  inputTokens: number | null;
  outputTokens: number | null;
  finishReason: string | null;
};

/** Yields the answer's text in pieces and returns the call's outcome at the end. */
export type ToolStream = AsyncGenerator<string, ToolStreamEnd, void>;

export type ToolAdapter = (args: ToolStreamArgs) => ToolStream;

/** The provider ids that can call tools (every keyed provider; Chrome's model is the on-device loop). */
export type ToolProvider = Exclude<AiProvider, "on_device">;

/** The key for the one tool-use path of each provider. */
export type ToolAdapters = Record<KeyProvider, ToolAdapter>;

/**
 * POST `body` as JSON and return the response, or throw a ProviderError for a failed call. The
 * failed call's body is never kept; `classify` may match it to name the kind (Gemini's 400).
 */
export async function postTool(
  url: string,
  headers: Record<string, string>,
  body: unknown,
  args: ToolStreamArgs,
  classify?: (status: number, body: string) => ProviderErrorKind | null,
): Promise<Response> {
  const f = args.fetch ?? fetch;
  const wait = args.sleep ?? sleep;
  for (let attempt = 0; ; attempt += 1) {
    if (args.signal?.aborted) throw new ProviderError("aborted");
    let res: Response;
    try {
      res = await f(url, {
        method: "POST",
        headers: { "content-type": "application/json", accept: "text/event-stream", ...headers },
        body: JSON.stringify(body),
        signal: args.signal,
      });
    } catch {
      if (args.signal?.aborted) throw new ProviderError("aborted");
      throw new StepError("interrupted");
    }
    if (res.ok && res.body) return res;
    const text = res.ok ? "" : await res.text().catch(() => "");
    if (!res.ok) logProviderFailure(url, res.status, text, args.key);
    // K-852: a per-minute rate limit is waited out, as long as the provider asks (Retry-After, or
    // Gemini's retryDelay) up to a minute, else 2, 5, 10, 20 and 30 seconds. A many-step turn on a
    // free key hits it often, and the reader's work must not stop for it. A daily quota is not
    // waited for. Nothing has streamed yet, so a retry is safe.
    if (res.status === 429 && !args.signal?.aborted) {
      const ms = rateLimitWait(res, text, attempt);
      if (ms !== null) {
        await wait(ms);
        continue;
      }
    }
    // K-845: server failures are tried again twice, a second and then three seconds later.
    if (res.status >= 500 && attempt < RETRY_DELAYS_MS.length && !args.signal?.aborted) {
      await wait(RETRY_DELAYS_MS[attempt]!);
      continue;
    }
    if (res.status >= 500) throw new StepError("overloaded", res.status);
    if (res.ok) throw new StepError("no_text");
    if (res.status === 400 && /"code"\s*:\s*"(?:content_filter|content_policy_violation)"/i.test(text)) {
      throw new StepError("refused", res.status);
    }
    throw new ProviderError(classify?.(res.status, text) ?? kindOfStatus(res.status), res.status);
  }
}

export const RETRY_DELAYS_MS = [1_000, 3_000];
export const RATE_LIMIT_DELAYS_MS = [2_000, 5_000, 10_000, 20_000, 30_000];
const MAX_RATE_LIMIT_WAIT_MS = 60_000;

/** How long to wait before retrying a 429, or null when it should not be retried (K-852). */
export function rateLimitWait(res: Response, text: string, attempt: number): number | null {
  if (attempt >= RATE_LIMIT_DELAYS_MS.length || /PerDay|per day|daily/i.test(text)) return null;
  const header = res.headers.get("retry-after");
  const seconds = header && /^\d+(?:\.\d+)?$/.test(header.trim()) ? Number(header)
    : header && Number.isFinite(Date.parse(header)) ? (Date.parse(header) - Date.now()) / 1000
    : Number(/"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"/.exec(text)?.[1] ?? NaN);
  if (Number.isFinite(seconds) && seconds > 0) return Math.min(Math.ceil(seconds * 1000), MAX_RATE_LIMIT_WAIT_MS);
  return RATE_LIMIT_DELAYS_MS[attempt]!;
}
export const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * Providers echo a rejected key in their error ("Incorrect API key provided: sk-…"). The reader's
 * key, and anything shaped like a provider key, is masked before a message is logged.
 */
const KEY_SHAPES = /\b(?:sk-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{20,}|sk-ant-[A-Za-z0-9_-]{8,}|sk-or-[A-Za-z0-9_-]{8,})/g;
export function withoutKeys(text: string, key = ""): string {
  const own = key.trim();
  const masked = own.length >= 8 ? text.split(own).join("[key]") : text;
  return masked.replace(KEY_SHAPES, "[key]");
}

/**
 * K-845: a failed provider call is logged with its host, status, and the provider's own error
 * message, cut to 300 characters, so a failure can be diagnosed from the Workers logs. The
 * question is never logged, and any key in the message is masked first.
 */
export function logProviderFailure(url: string, status: number, body: string, key = ""): void {
  let message = body;
  try {
    const parsed = JSON.parse(body) as unknown;
    const first = Array.isArray(parsed) ? parsed[0] : parsed;
    const error = (first as { error?: { message?: unknown; status?: unknown } } | null)?.error;
    if (error && typeof error.message === "string") message = `${typeof error.status === "string" ? error.status + ": " : ""}${error.message}`;
  } catch { /* not JSON: keep the text */ }
  let host = "provider";
  try { host = new URL(url).host; } catch { /* keep the default */ }
  console.warn("provider call failed", { host, status, message: withoutKeys(message, key).replace(/\s+/g, " ").slice(0, 300) });
}

/** Parse a tool call's arguments; an empty string is no arguments, and bad JSON is a provider error. */
export function toolArgs(text: string | null | undefined): Record<string, unknown> {
  const trimmed = (text ?? "").trim();
  if (!trimmed) return {};
  try {
    const value = JSON.parse(trimmed) as unknown;
    return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
  } catch {
    throw new StepError("malformed");
  }
}

/** A stable id for a provider that sends none (Gemini). */
export function generatedCallId(provider: string, step: number, index: number): string {
  return `${provider}_${step}_${index}`;
}
