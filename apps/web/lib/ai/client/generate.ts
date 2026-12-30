// The browser side of POST /api/ai/generate and /api/ai/test-key (K-700, decision 0681): sends the
// saved key in X-AI-Key to Kestrel's own routes only, and reads the streamed answer.
import type { Preset } from "../presets";
import type { SubjectPreset } from "../subjects/presets";
import { readSse } from "../providers/sse";
import type { KeyProvider } from "../providers/types";
import type { GenerateAnswer, RefusedAnswer, StreamDone, StreamError, StreamProgress } from "../server/generate";
import type { OutputView, SubjectOutputView } from "../server/store";

export type BillGenerateRequest = Preset & {
  version: string;
  compare?: string | null;
  provider: KeyProvider;
  model: string;
};

export type SubjectGenerateRequest = SubjectPreset & {
  /** `subject=<kind>:<id>` for anything but a bill version (K-725, decision 0702). */
  subject: string;
  ws?: string;
  provider: KeyProvider;
  model: string;
};

export type GenerateRequest = BillGenerateRequest | SubjectGenerateRequest;

export type GenerateOptions = {
  signal?: AbortSignal;
  onDelta?: (text: string) => void;
  /** A long bill read in parts (decision 0899): the part that has started, of how many; null once the answer is being written. */
  onProgress?: (p: { part: number | null; parts: number }) => void;
  /** A part's notes are still arriving: the run is working though no words show yet. */
  onAlive?: () => void;
};

export type GenerateResult<T = OutputView | SubjectOutputView> =
  | { kind: "cached"; output: T }
  | { kind: "done"; output: T }
  | { kind: "error"; error: RefusedAnswer["error"] | StreamError["kind"] };

/**
 * Ask for one answer. A stored answer comes back at once (cached); otherwise the text arrives in
 * pieces through onDelta and the stored answer at the end. Aborting `signal` stops the provider call.
 */
export function generateAnswer(
  req: BillGenerateRequest,
  key: string | null,
  opts?: GenerateOptions,
): Promise<GenerateResult<OutputView>>;
export function generateAnswer(
  req: SubjectGenerateRequest,
  key: string | null,
  opts?: GenerateOptions,
): Promise<GenerateResult<SubjectOutputView>>;
export async function generateAnswer(
  req: GenerateRequest,
  key: string | null,
  opts: GenerateOptions = {},
): Promise<GenerateResult> {
  let res: Response;
  try {
    res = await fetch("/api/ai/generate", {
      method: "POST",
      headers: { "content-type": "application/json", ...(key ? { "x-ai-key": key } : {}) },
      body: JSON.stringify("subject" in req ? req : { ...req, compare: req.compare ?? null }),
      signal: opts.signal,
    });
  } catch {
    return { kind: "error", error: opts.signal?.aborted ? "aborted" : "provider_error" };
  }
  const type = res.headers.get("content-type") ?? "";
  if (!type.startsWith("text/event-stream")) {
    const data = (await res.json().catch(() => ({}))) as Partial<GenerateAnswer & RefusedAnswer>;
    if (res.ok && data.output) return { kind: "cached", output: data.output };
    return { kind: "error", error: data.error ?? (res.status === 401 ? "unauthorized" : "internal") };
  }
  try {
    for await (const e of readSse(res.body!, opts.signal)) {
      const data = JSON.parse(e.data) as { text?: string } & Partial<StreamDone & StreamError & StreamProgress>;
      if (e.event === "delta" && data.text) opts.onDelta?.(data.text);
      else if (e.event === "progress" && data.part && data.parts) opts.onProgress?.({ part: data.part, parts: data.parts });
      else if (e.event === "writing" && data.parts) opts.onProgress?.({ part: null, parts: data.parts });
      else if (e.event === "alive") opts.onAlive?.();
      else if (e.event === "done" && data.output) return { kind: "done", output: data.output };
      else if (e.event === "error") return { kind: "error", error: data.kind ?? "internal" };
    }
  } catch {
    return { kind: "error", error: opts.signal?.aborted ? "aborted" : "provider_error" };
  }
  return { kind: "error", error: "internal" };
}

export type KeyTestResult = { ok: true; model: string } | { ok: false; kind: string };

/** Whether `key` works for this provider and model: the smallest call the provider takes. */
export async function testKey(provider: KeyProvider, model: string, key: string, signal?: AbortSignal): Promise<KeyTestResult> {
  try {
    const res = await fetch("/api/ai/test-key", {
      method: "POST",
      headers: { "content-type": "application/json", "x-ai-key": key },
      body: JSON.stringify({ provider, model }),
      signal,
    });
    const data = (await res.json().catch(() => ({}))) as Partial<KeyTestResult> & { error?: string };
    if (res.ok && data.ok === true) return { ok: true, model: (data as { model: string }).model };
    return { ok: false, kind: (data as { kind?: string }).kind ?? data.error ?? "internal" };
  } catch {
    return { ok: false, kind: "provider_error" };
  }
}
