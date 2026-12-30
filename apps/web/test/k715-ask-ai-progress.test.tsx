// K-715: the Ask AI panel never stands blank. The placeholder and the saved-answer read say what
// they are waiting on; a run says which step it is on, with a seconds counter, until its first words
// arrive, then streams them; a failed read and a failed or stalled run show a message and a retry;
// and Chrome's built-in model is started ahead of the click, then used by the run.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Preset } from "@/lib/ai/client/presets";
import { coolOnDevice, countWords, runOnDevice, warmOnDevice } from "@/lib/ai/client/onDevice";
import { renderPrompt } from "@/lib/ai/presets";
import { AskAiReserve } from "@/components/ai/panel/AskAiReserve";
import { NO_PROGRESS_MS } from "@/components/ai/panel/AskAiPanel";
import { COPY, fill } from "@/components/ai/panel/copy";
import { PanelView, secondsSince, stageLine, type PanelProps } from "@/components/ai/panel/PanelView";
import { initialState, reduce, type PanelState, type Stage, type Viewer } from "@/components/ai/panel/state";
import { watchdog } from "@/components/ai/panel/watchdog";

const V2 = "00000000-0000-4000-8000-000000000002";
const PRESET: Preset = { task: "summary", audience: "public", length: "words_100", format: "paragraph", language: "en" };
const WITH_KEY: Viewer = { signedIn: true, model: { kind: "key", provider: "openai", model: "gpt-5-mini" } };
const ON_DEVICE: Viewer = { signedIn: true, model: { kind: "on_device" } };

function props(state: PanelState, over: Partial<PanelProps> = {}): PanelProps {
  return {
    state,
    canCompare: false,
    versionLabels: { [V2]: "Substitute bill" },
    textSource: "the bill text on the Legislature's website",
    votesHref: "#votes",
    signInHref: "/sign-in",
    hrefFor: () => "#ask-ai",
    onChoose: () => {},
    onPick: () => {},
    onGenerate: () => {},
    onStop: () => {},
    onRetryLoad: () => {},
    now: 0,
    ...over,
  };
}
const draw = (state: PanelState, over: Partial<PanelProps> = {}) => renderToStaticMarkup(<PanelView {...props(state, over)} />);
/** React escapes an apostrophe in text; the copy is compared as the page shows it. */
const html = (s: string) => s.replace(/&/g, "&amp;").replace(/'/g, "&#x27;").replace(/"/g, "&quot;");
const loaded = (viewer: Viewer) => reduce(initialState(PRESET, viewer), { type: "loaded", outputs: [] });
const started = (viewer: Viewer, stage: Stage, at = 1_000) => reduce(loaded(viewer), { type: "start", onDevice: viewer.model.kind === "on_device", stage, at });

afterEach(() => {
  coolOnDevice();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("nothing stands blank", () => {
  it("the placeholder's status row says the panel is loading", () => {
    expect(renderToStaticMarkup(<AskAiReserve />)).toContain(`<div class="ask-ai-status"><p class="note m-0 ask-ai-line">${COPY.reserve_loading}</p></div>`);
  });

  it("the status row says it is checking for saved answers while they are read", () => {
    const waiting = initialState(PRESET, WITH_KEY);
    const reading = reduce(waiting, { type: "loading" });
    for (const s of [waiting, reading]) expect(draw(s)).toContain(`role="status">${COPY.lookup_loading}</p>`);
  });

  it("a run shows its step and the seconds so far in the answer box until the first words arrive", () => {
    const s = started(WITH_KEY, { step: "asking", model: "gpt-5-mini" }, 1_000);
    const out = draw(s, { now: 13_400 });
    // K-1028 review: the step is a status line outside any busy region, so it is announced as it changes.
    expect(out).toContain('<div class="ask-ai-stream"><p class="note m-0 ask-ai-stage" role="status">');
    expect(out).toContain(fill(COPY.stage_asking, { model: "gpt-5-mini" }));
    // The ticking seconds are shown but not announced.
    expect(out).toContain(`<span class="ask-ai-elapsed" aria-hidden="true">${fill(COPY.elapsed, { seconds: 12 })}</span>`);
    expect(out).toContain(COPY.button_stop);
    // The first words replace the step line.
    const writing = draw(reduce(s, { type: "delta", text: "Requires notice." }), { now: 14_000 });
    expect(writing).toContain("Requires notice.");
    expect(writing).not.toContain("ask-ai-stage");
  });

  it("each on-device step has its own line", () => {
    expect(stageLine({ step: "text" })).toBe(COPY.stage_text);
    expect(stageLine({ step: "starting" })).toBe(COPY.stage_starting);
    expect(stageLine({ step: "downloading", percent: 42 })).toBe(fill(COPY.stage_downloading, { percent: 42 }));
    expect(stageLine({ step: "reading", words: 1830 })).toBe(fill(COPY.stage_reading, { words: "1,830" }));
    let s = started(ON_DEVICE, { step: "text" });
    expect(draw(s)).toContain(html(COPY.stage_text));
    s = reduce(s, { type: "stage", stage: { step: "reading", words: 900 } });
    expect(draw(s)).toContain(html(fill(COPY.stage_reading, { words: "900" })));
    // A stage after the run ended changes nothing.
    expect(reduce(reduce(s, { type: "stopped" }), { type: "stage", stage: { step: "starting" } }).run).toEqual({ phase: "idle" });
  });

  it("the seconds never run backward or below zero", () => {
    expect(secondsSince(5_000, 4_000)).toBe(0);
    expect(secondsSince(5_000, 5_999)).toBe(0);
    expect(secondsSince(5_000, 65_000)).toBe(60);
  });
});

describe("errors and retries", () => {
  it("a failed read of saved answers says so, with Try again, which reads again", () => {
    const failed = reduce(reduce(initialState(PRESET, WITH_KEY), { type: "loading" }), { type: "load_failed" });
    const out = draw(failed);
    expect(out).toContain(`role="status">${COPY.lookup_failed}</p>`);
    expect(out).toContain(`<button type="button" class="btn">${COPY.button_retry}</button>`);
    expect(out).not.toContain(COPY.button_generate);
    expect(reduce(failed, { type: "retry_lookup" }).lookup).toEqual({ status: "waiting", outputs: [] });
    // Only a failed read is retried.
    const done = loaded(WITH_KEY);
    expect(reduce(done, { type: "retry_lookup" })).toBe(done);
  });

  it("a run that timed out says how long it waited, and Generate becomes Try again", () => {
    const s = reduce(started(WITH_KEY, { step: "asking", model: "gpt-5-mini" }), { type: "failed", error: "timed_out", provider: "OpenAI", seconds: 90 });
    const out = draw(s);
    expect(out).toContain(fill(COPY.timed_out, { provider: "OpenAI", seconds: 90 }));
    expect(out).toContain(`>${COPY.button_retry}</button>`);
    expect(out).not.toContain(`>${COPY.button_generate}</button>`);
  });

  it("a provider error also offers Try again", () => {
    const s = reduce(loaded(WITH_KEY), { type: "failed", error: "provider_error", provider: "OpenAI" });
    expect(draw(s)).toContain(`class="btn primary">${COPY.button_retry}</button>`);
  });

  it("the no-progress timer stops a quiet run, and any progress starts the wait again", () => {
    vi.useFakeTimers();
    const c = new AbortController();
    const dog = watchdog(c, NO_PROGRESS_MS);
    vi.advanceTimersByTime(NO_PROGRESS_MS - 1);
    dog.progress();
    vi.advanceTimersByTime(NO_PROGRESS_MS - 1);
    expect(c.signal.aborted).toBe(false);
    vi.advanceTimersByTime(1);
    expect(c.signal.aborted).toBe(true);
    expect(dog.timedOut()).toBe(true);
  });

  it("the reader's own Stop and a finished run are not timeouts", () => {
    vi.useFakeTimers();
    const stopped = new AbortController();
    const a = watchdog(stopped, 1_000);
    stopped.abort();
    vi.advanceTimersByTime(5_000);
    expect(a.timedOut()).toBe(false);
    const ended = new AbortController();
    const b = watchdog(ended, 1_000);
    b.finish();
    vi.advanceTimersByTime(5_000);
    expect(ended.signal.aborted).toBe(false);
    expect(b.timedOut()).toBe(false);
  });
});

/** A stand-in for Chrome's `LanguageModel` global: counts sessions and streams `answer` in pieces. */
function fakeModel(availability = "available", answer = ["Requires ", "notice."]) {
  const created: { system: string; destroyed: boolean }[] = [];
  const lm = {
    availability: vi.fn(async () => availability),
    create: vi.fn(async (o: { initialPrompts: { content: string }[]; monitor?: (m: { addEventListener: (t: string, fn: (e: { loaded: number }) => void) => void }) => void }) => {
      o.monitor?.({ addEventListener: (_t, fn) => fn({ loaded: 0.5 }) });
      const rec = { system: o.initialPrompts[0]!.content, destroyed: false };
      created.push(rec);
      return {
        promptStreaming: async function* () {
          for (const piece of answer) yield piece;
        },
        destroy: () => {
          rec.destroyed = true;
        },
      };
    }),
  };
  vi.stubGlobal("LanguageModel", lm);
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ id: "private-1" })));
  return { lm, created };
}

const INPUT = { billLabel: "WA HB 1000 (2025-26)", versionLabel: "Original bill", text: "The department shall act within 60 days." };

describe("Chrome's built-in model", () => {
  it("reports starting, then reading with the word count, then streams the answer", async () => {
    fakeModel();
    const stages: unknown[] = [];
    const deltas: string[] = [];
    const res = await runOnDevice({ version: V2, preset: PRESET, input: INPUT, onStage: (s) => stages.push(s), onDelta: (t) => deltas.push(t) });
    expect(stages).toEqual([{ step: "starting" }, { step: "reading", words: countWords(INPUT.text) }]);
    expect(countWords(INPUT.text)).toBe(7);
    expect(deltas).toEqual(["Requires ", "notice."]);
    expect(res.ok).toBe(true);
  });

  it("passes download progress on while the browser fetches the model", async () => {
    fakeModel("downloadable");
    const seen: number[] = [];
    await runOnDevice({ version: V2, preset: PRESET, input: INPUT, onDownload: (l) => seen.push(l) });
    expect(seen).toEqual([0.5]);
  });

  it("a session started ahead of the click is the one the run uses, once", async () => {
    const { lm, created } = fakeModel();
    await warmOnDevice(PRESET);
    await warmOnDevice(PRESET); // already warm for these instructions: no second session
    expect(lm.create).toHaveBeenCalledTimes(1);
    expect(created[0]!.system).toBe(renderPrompt(PRESET, INPUT).system);
    await runOnDevice({ version: V2, preset: PRESET, input: INPUT });
    expect(lm.create).toHaveBeenCalledTimes(1);
    expect(created[0]!.destroyed).toBe(true);
    // The next run starts its own.
    await runOnDevice({ version: V2, preset: PRESET, input: INPUT });
    expect(lm.create).toHaveBeenCalledTimes(2);
  });

  it("another preset lets go of the warm session; a model not on the device is never started early", async () => {
    const { lm, created } = fakeModel();
    await warmOnDevice(PRESET);
    await warmOnDevice({ ...PRESET, audience: "journalist" });
    await Promise.resolve();
    expect(lm.create).toHaveBeenCalledTimes(2);
    expect(created[0]!.destroyed).toBe(true);
    coolOnDevice();
    await new Promise((r) => setTimeout(r, 0));
    expect(created[1]!.destroyed).toBe(true);

    const download = fakeModel("downloadable");
    await warmOnDevice(PRESET);
    expect(download.lm.create).not.toHaveBeenCalled();
  });
});
