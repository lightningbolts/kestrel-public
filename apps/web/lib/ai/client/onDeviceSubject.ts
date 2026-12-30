// Chrome's built-in model for a subject answer (K-727, decision 0706). This module is loaded only
// with the subject panel's chunk, so the bill's on-device runner (./onDevice.ts) stays exactly as it
// was. It runs the same session, streaming, timing, and private store as the bill, written from the
// subject's fenced facts instead of bill text.
import { ON_DEVICE_TEXT_CAP } from "../presets";
import { renderSubjectPrompt, type SubjectPreset, type SubjectPromptInput } from "../subjects/presets";
import { ON_DEVICE_MODEL, capText, countWords, onDeviceAvailability, type Availability, type OnDeviceResult } from "./onDevice";

type Session = {
  promptStreaming(input: string, options?: { signal?: AbortSignal }): ReadableStream<string> | AsyncIterable<string>;
  destroy(): void;
};

type Monitor = { addEventListener(type: "downloadprogress", fn: (e: { loaded: number }) => void): void };

type LanguageModelApi = {
  availability(options?: Record<string, unknown>): Promise<Exclude<Availability, "unsupported">>;
  create(options?: {
    initialPrompts?: { role: "system" | "user" | "assistant"; content: string }[];
    signal?: AbortSignal;
    monitor?: (m: Monitor) => void;
  }): Promise<Session>;
};

function api(): LanguageModelApi | null {
  const g = globalThis as { LanguageModel?: LanguageModelApi };
  return typeof g.LanguageModel?.availability === "function" ? g.LanguageModel : null;
}

function createSession(lm: LanguageModelApi, system: string, opts: { signal?: AbortSignal; monitor?: (m: Monitor) => void } = {}) {
  return lm.create({ initialPrompts: [{ role: "system", content: system }], ...opts });
}

/** One subject session started ahead of a click (K-715), kept apart from the bill's. */
let warm: { system: string; session: Promise<Session | null> } | null = null;

/** Start the model with a subject preset's instructions, if Chrome has it on the device. */
export async function warmSubjectOnDevice(preset: SubjectPreset): Promise<void> {
  const lm = api();
  if (!lm) return;
  const system = renderSubjectPrompt(preset, { label: "", facts: { text: "", facts: [], asOf: null } }).system;
  if (warm?.system === system) return;
  if ((await onDeviceAvailability(preset.language)) !== "available") return;
  if (warm?.system === system) return;
  coolSubjectOnDevice();
  warm = { system, session: createSession(lm, system).catch(() => null) };
}

/** Let go of the subject's warm session (the panel is leaving, or the preset changed). */
export function coolSubjectOnDevice(): void {
  const w = warm;
  warm = null;
  void w?.session.then((s) => s?.destroy());
}

/** The subject's warm session for these instructions, else null; it is the caller's from here. */
async function takeWarm(system: string): Promise<Session | null> {
  if (warm?.system !== system) return null;
  const w = warm;
  warm = null;
  return w.session;
}

/** A subject request's workspace: the mount's kind, id, and workspace slug. */
export type SubjectDeviceTarget = { kind: string; id: string; ws?: string };

export type SubjectOnDeviceRun = {
  target: SubjectDeviceTarget;
  preset: SubjectPreset;
  /** The subject's label and facts, from GET /api/ai/input. */
  input: SubjectPromptInput;
  signal?: AbortSignal;
  onDelta?: (text: string) => void;
  onDownload?: (loaded: number) => void;
  onStage?: (stage: { step: "starting" } | { step: "reading"; words: number }) => void;
};

/**
 * One subject answer with Chrome's built-in model: the same session, prompt, timing, and private
 * store as a bill, written from the subject's fenced facts instead of bill text. The facts the
 * browser was given go back with it, so the saved answer links exactly the lines the model saw.
 * Kestrel cannot check how the answer was made, so it goes only to the reader's own cache.
 */
export async function runSubjectOnDevice(run: SubjectOnDeviceRun): Promise<OnDeviceResult> {
  const lm = api();
  if (!lm) return { ok: false, error: "unsupported" };
  const state = await onDeviceAvailability(run.preset.language);
  if (state === "unavailable" || state === "unsupported") return { ok: false, error: state };
  const facts = capText(run.input.facts.text, ON_DEVICE_TEXT_CAP);
  const prompt = renderSubjectPrompt(run.preset, {
    label: run.input.label,
    facts: { ...run.input.facts, text: facts.text },
  });
  const started = performance.now();
  let first: number | null = null;
  let body = "";
  let session: Session | null = null;
  try {
    run.onStage?.({ step: "starting" });
    session =
      (await takeWarm(prompt.system)) ??
      (await createSession(lm, prompt.system, {
        signal: run.signal,
        monitor: (m) => m.addEventListener("downloadprogress", (e) => run.onDownload?.(e.loaded)),
      }));
    if (run.signal?.aborted) throw new DOMException("Aborted", "AbortError");
    run.onStage?.({ step: "reading", words: countWords(facts.text) });
    const stream = session.promptStreaming(prompt.user, { signal: run.signal });
    for await (const chunk of stream as AsyncIterable<string>) {
      first ??= Math.round(performance.now() - started);
      // Early Chrome builds sent the whole answer so far in each chunk; later ones send the new part.
      const piece = chunk.startsWith(body) && body ? chunk.slice(body.length) : chunk;
      body += piece;
      if (piece) run.onDelta?.(piece);
    }
  } catch {
    return { ok: false, error: run.signal?.aborted ? "aborted" : "failed" };
  } finally {
    session?.destroy();
  }
  const msTotal = Math.round(performance.now() - started);
  if (!body.trim()) return { ok: false, error: "failed" };
  try {
    const res = await fetch("/api/ai/private", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        subject: `${run.target.kind}:${run.target.id}`,
        ...(run.target.ws ? { ws: run.target.ws } : {}),
        ...run.preset,
        model: ON_DEVICE_MODEL,
        body: body.slice(0, 20_000),
        msFirstToken: first,
        msTotal,
        inputChars: facts.text.length,
        truncated: facts.truncated,
        facts: run.input.facts.facts.map((f) => (f.href ? { text: f.text, href: f.href } : { text: f.text })),
      }),
      signal: run.signal,
    });
    const data = (await res.json().catch(() => ({}))) as { id?: string };
    if (!res.ok || !data.id) return { ok: false, error: "not_saved" };
    return { ok: true, id: data.id, body, msFirstToken: first, msTotal };
  } catch {
    return { ok: false, error: run.signal?.aborted ? "aborted" : "not_saved" };
  }
}
