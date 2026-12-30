// Chrome's built-in model (the Prompt API, the `LanguageModel` global) for readers with no key
// (K-700, decision 0681). It runs the same prompt the server would, times it, and stores the answer
// in the reader's own private cache through POST /api/ai/private. Kestrel cannot check how such an
// answer was made, so it is never shared. A text longer than one call's window (ON_DEVICE_TEXT_CAP)
// is read in parts with notes on each, up to ON_DEVICE_READ_LIMIT, one part at a time (K-1028,
// decision 0899).
import { ON_DEVICE_TEXT_CAP, renderPrompt, type Preset, type PromptInput } from "../presets";
import { CHARS_PER_TOKEN, joinNotes, notesSystem, notesUser, ON_DEVICE_READ_LIMIT, splitText } from "../reading";

/** The model name stored with an on-device answer: the Prompt API names none. */
export const ON_DEVICE_MODEL = "chrome-built-in";

export type Availability = "unsupported" | "unavailable" | "downloadable" | "downloading" | "available";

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

const LANGUAGE_OPTIONS = (language: Preset["language"]) => ({
  expectedInputs: [{ type: "text", languages: ["en"] }],
  expectedOutputs: [{ type: "text", languages: [language] }],
});

/** Whether this browser has the built-in model, and whether it must download it first. */
export async function onDeviceAvailability(language: Preset["language"] = "en"): Promise<Availability> {
  const lm = api();
  if (!lm) return "unsupported";
  try {
    return await lm.availability(LANGUAGE_OPTIONS(language));
  } catch {
    return "unavailable";
  }
}

/** `text` cut to `cap` characters at the last paragraph break before it. */
export function capText(text: string, cap: number): { text: string; truncated: boolean } {
  if (text.length <= cap) return { text, truncated: false };
  const cut = text.lastIndexOf("\n", cap);
  return { text: text.slice(0, cut > cap / 2 ? cut : cap), truncated: true };
}

export type OnDeviceRun = {
  version: string;
  compare?: string | null;
  preset: Preset;
  /** The bill and its text (and facts, for Vote outlook) as the page has them. */
  input: PromptInput & { truncated?: boolean };
  signal?: AbortSignal;
  onDelta?: (text: string) => void;
  /** 0 to 1 while the browser downloads the model. */
  onDownload?: (loaded: number) => void;
  /** The step the run is on before its first words: starting the model, reading the text or its parts. */
  onStage?: (stage: OnDeviceStage) => void;
};

export type OnDeviceStage =
  | { step: "starting" }
  | { step: "reading"; words: number }
  | { step: "part"; part: number; parts: number }
  | { step: "writing"; parts: number };

/** At most how often a part's arriving notes are reported as progress. */
const ALIVE_MS = 5_000;

/** The room the final call leaves for every part's notes together, in characters. */
const NOTES_ROOM = Math.floor(ON_DEVICE_TEXT_CAP * 0.7);

/** Read one prompt to the end. */
async function collect(session: Session, input: string, signal?: AbortSignal, onPiece?: (piece: string) => void): Promise<string> {
  let body = "";
  for await (const chunk of session.promptStreaming(input, { signal }) as AsyncIterable<string>) {
    // Early Chrome builds sent the whole answer so far in each chunk; later ones send the new part.
    const piece = chunk.startsWith(body) && body ? chunk.slice(body.length) : chunk;
    body += piece;
    if (piece) onPiece?.(piece);
  }
  return body;
}

/** Words in `text`, as the reading line counts them. */
export function countWords(text: string): number {
  return text.split(/\s+/).filter(Boolean).length;
}

/**
 * One session started ahead of a click (K-715): Chrome loads its model and reads the preset's
 * instructions while the reader is still looking at the panel, so Generate does not wait on a cold
 * model. Only when the model is already on the device (never a download, which needs a click), one
 * at a time, keyed by the instructions it read. A run takes it, or starts its own.
 */
let warm: { system: string; session: Promise<Session | null> } | null = null;

function createSession(lm: LanguageModelApi, system: string, opts: { signal?: AbortSignal; monitor?: (m: Monitor) => void } = {}) {
  return lm.create({ initialPrompts: [{ role: "system", content: system }], ...opts });
}

/** Start the model with this preset's instructions, if Chrome has it on the device. */
export async function warmOnDevice(preset: Preset): Promise<void> {
  const lm = api();
  if (!lm) return;
  const system = renderPrompt(preset, { billLabel: "", versionLabel: "", text: "" }).system;
  if (warm?.system === system) return;
  if ((await onDeviceAvailability(preset.language)) !== "available") return;
  if (warm?.system === system) return;
  coolOnDevice();
  warm = { system, session: createSession(lm, system).catch(() => null) };
}

/** Let go of the warm session (the page is leaving, or the preset changed). */
export function coolOnDevice(): void {
  const w = warm;
  warm = null;
  void w?.session.then((s) => s?.destroy());
}

/** The warm session for these instructions, else null; it is the caller's from here. */
async function takeWarm(system: string): Promise<Session | null> {
  if (warm?.system !== system) return null;
  const w = warm;
  warm = null;
  return w.session;
}

export type OnDeviceResult =
  | { ok: true; id: string; body: string; msFirstToken: number | null; msTotal: number }
  | { ok: false; error: Availability | "aborted" | "failed" | "not_saved" };

/** Write one answer with the built-in model and save it to the reader's private cache. */
export async function runOnDevice(run: OnDeviceRun): Promise<OnDeviceResult> {
  const lm = api();
  if (!lm) return { ok: false, error: "unsupported" };
  const state = await onDeviceAvailability(run.preset.language);
  if (state === "unavailable" || state === "unsupported") return { ok: false, error: state };
  const half = Math.floor(ON_DEVICE_READ_LIMIT / 2);
  const main = capText(run.input.text, run.input.compare ? half : ON_DEVICE_READ_LIMIT);
  const earlier = run.input.compare ? capText(run.input.compare.text, half) : null;
  // Whole when it fits one call as before (half the window each for "What changed"), else in parts.
  const fits = run.input.compare
    ? main.text.length <= ON_DEVICE_TEXT_CAP / 2 && (earlier?.text.length ?? 0) <= ON_DEVICE_TEXT_CAP / 2
    : main.text.length <= ON_DEVICE_TEXT_CAP;
  const docs = [
    ...(earlier && run.input.compare ? [{ role: "earlier" as const, versionLabel: run.input.compare.versionLabel, text: earlier.text }] : []),
    { role: "current" as const, versionLabel: run.input.versionLabel, text: main.text },
  ];
  const pieces = fits ? [] : docs.flatMap((d) => splitText(d.text, ON_DEVICE_TEXT_CAP).map((text) => ({ ...d, text })));
  const started = performance.now();
  let first: number | null = null;
  let body = "";
  let session: Session | null = null;
  const aborted = () => {
    if (run.signal?.aborted) throw new DOMException("Aborted", "AbortError");
  };
  try {
    let input: PromptInput = {
      ...run.input,
      text: main.text,
      compare: run.input.compare && earlier ? { versionLabel: run.input.compare.versionLabel, text: earlier.text } : null,
    };
    if (pieces.length > 0) {
      // One part at a time, each in a fresh session (a session keeps what it read, so it would fill).
      const room = Math.floor(NOTES_ROOM / pieces.length);
      const noteTokens = Math.floor(room / CHARS_PER_TOKEN);
      const notes: string[] = [];
      for (const [i, p] of pieces.entries()) {
        aborted();
        run.onStage?.({ step: "part", part: i + 1, parts: pieces.length });
        const own = pieces.filter((q) => q.role === p.role);
        const s = await createSession(lm, notesSystem(run.preset), {
          signal: run.signal,
          monitor: (m) => m.addEventListener("downloadprogress", (e) => run.onDownload?.(e.loaded)),
        });
        try {
          aborted();
          const user = notesUser({ billLabel: run.input.billLabel, versionLabel: p.versionLabel, role: p.role, part: own.indexOf(p) + 1, parts: own.length, text: p.text, noteTokens });
          // The notes show nowhere, so their arrival is passed on as the same step (at most every
          // ALIVE_MS): the panel's no-progress stop then waits on a model that is still writing.
          let said = Date.now();
          const stage = { step: "part" as const, part: i + 1, parts: pieces.length };
          const note = await collect(s, user, run.signal, () => {
            if (Date.now() - said < ALIVE_MS) return;
            said = Date.now();
            run.onStage?.(stage);
          });
          // An empty note would drop its part without a word: fail rather than answer from less.
          if (!note.trim()) throw new Error("empty notes");
          notes.push(capText(note, room).text);
        } finally {
          s.destroy();
        }
      }
      aborted();
      const of = (role: "current" | "earlier") => joinNotes(notes.filter((_, i) => pieces[i]!.role === role));
      input = { ...input, text: of("current"), compare: input.compare ? { ...input.compare, text: of("earlier") } : null, notes: true };
      run.onStage?.({ step: "writing", parts: pieces.length });
    }
    const prompt = renderPrompt(run.preset, input);
    if (pieces.length === 0) run.onStage?.({ step: "starting" });
    session =
      (await takeWarm(prompt.system)) ??
      (await createSession(lm, prompt.system, {
        signal: run.signal,
        monitor: (m) => m.addEventListener("downloadprogress", (e) => run.onDownload?.(e.loaded)),
      }));
    aborted();
    if (pieces.length === 0) run.onStage?.({ step: "reading", words: countWords(main.text) + (earlier ? countWords(earlier.text) : 0) });
    body = await collect(session, prompt.user, run.signal, (piece) => {
      first ??= Math.round(performance.now() - started);
      run.onDelta?.(piece);
    });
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
        version: run.version,
        compare: run.compare ?? null,
        ...run.preset,
        model: ON_DEVICE_MODEL,
        body: body.slice(0, 20_000),
        msFirstToken: first,
        msTotal,
        inputChars: main.text.length + (earlier?.text.length ?? 0),
        truncated: run.input.truncated === true || main.truncated || (earlier?.truncated ?? false),
        parts: Math.max(1, pieces.length),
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
