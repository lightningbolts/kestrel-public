// One interface for every model provider a reader brings a key for (K-700, decision 0681). Each
// adapter is plain fetch and a server-sent events reader: no SDK. The key arrives per call and is
// sent only to the provider in its own header, never logged, never stored, never in a URL.
import type { AiProvider } from "@kestrel/schema/ai";

export type KeyProvider = Exclude<AiProvider, "on_device">;

export type StreamArgs = {
  key: string;
  model: string;
  system: string;
  user: string;
  maxTokens: number;
  temperature: number;
  signal?: AbortSignal;
  /** Tests pass a fetch that answers with a recorded fixture. */
  fetch?: typeof fetch;
};

export type StreamEnd = {
  /** The exact model id the provider says answered. */
  model: string;
  inputTokens: number | null;
  outputTokens: number | null;
  finishReason: string | null;
};

/** Yields the answer's text in pieces and returns the call's details at the end. */
export type Stream = AsyncGenerator<string, StreamEnd, void>;

export type Adapter = (args: StreamArgs) => Stream;

/** What went wrong, in the words the routes answer with. */
export type ProviderErrorKind = "key_rejected" | "provider_limited" | "provider_error" | "aborted";

/**
 * A refusal for an input over the window, as the providers word it: Anthropic "prompt is too
 * long", OpenAI "context_length_exceeded" / "maximum context length", Gemini "input token count
 * ... exceeds the maximum", OpenRouter "maximum context length". A 429 is never read this way: a
 * per-minute token limit is a rate limit, whatever its words.
 */
const TOO_LONG =
  /prompt is too long|context[_ ]length|context window|maximum context|input token count|exceeds the maximum number of tokens|too many (input )?tokens|input is too long|request too large/i;

/** Whether a failed call's status and body say the input is too long for the model. */
export function isTooLong(status: number, body: string): boolean {
  if (status === 413) return true;
  return (status === 400 || status === 422) && TOO_LONG.test(body);
}

/**
 * A failed provider call. The message is always one of ours: a provider's error body can echo part
 * of the key (OpenAI's "Incorrect API key provided: sk-...ab12"), so it is never kept or logged.
 */
export class ProviderError extends Error {
  constructor(
    readonly kind: ProviderErrorKind,
    readonly status: number | null = null,
    /**
     * The provider said the input does not fit its window (decision 0899): a provider_error to
     * the reader, but a bill answer falls back once to smaller parts first.
     */
    readonly tooLong = false,
  ) {
    super(`provider call failed: ${kind}${status ? ` (${status})` : ""}`);
    this.name = "ProviderError";
  }
}

/** The kind for an HTTP status that is not 200. */
export function kindOfStatus(status: number): ProviderErrorKind {
  if (status === 401 || status === 403) return "key_rejected";
  if (status === 429) return "provider_limited";
  return "provider_error";
}

/**
 * POST `body` as JSON and return the response, or throw a ProviderError for a failed call.
 * `classify` may read a failed call's body to name its kind (Gemini answers a bad key with 400); the
 * body is only matched, never kept.
 */
export async function post(
  url: string,
  headers: Record<string, string>,
  body: unknown,
  args: StreamArgs,
  classify?: (status: number, body: string) => ProviderErrorKind | null,
): Promise<Response> {
  const f = args.fetch ?? fetch;
  let res: Response;
  try {
    res = await f(url, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "text/event-stream", ...headers },
      body: JSON.stringify(body),
      signal: args.signal,
    });
  } catch {
    throw new ProviderError(args.signal?.aborted ? "aborted" : "provider_error");
  }
  if (!res.ok || !res.body) {
    // The body is never put in a message (see ProviderError): matched by `classify` at most, then dropped.
    let kind: ProviderErrorKind | null = null;
    let tooLong = false;
    if (!res.ok && (classify || res.status === 400 || res.status === 413 || res.status === 422)) {
      const text = await res.text().catch(() => "");
      kind = classify?.(res.status, text) ?? null;
      tooLong = kind === null && isTooLong(res.status, text);
    } else await res.body?.cancel().catch(() => undefined);
    throw new ProviderError(kind ?? (res.ok ? "provider_error" : kindOfStatus(res.status)), res.status, tooLong);
  }
  return res;
}
