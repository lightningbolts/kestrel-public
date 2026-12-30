// K-701: the Ask AI panel (decision 0682). Each state is drawn from the panel's own state on the
// server, the stream comes from a mocked server-sent events body through K-700's own reader, the
// placeholder and the closed panel share one frame of fixed heights, and no provider adapter or
// server module is in the panel's imports.
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { generateAnswer } from "@/lib/ai/client/generate";
import type { Preset } from "@/lib/ai/client/presets";
import { isAuthCookie } from "@/lib/edgeCache";
import { Answer, isRollCallFact, outlookFacts, presetWords, unlink } from "@/components/ai/panel/Answer";
import { AskAiReserve } from "@/components/ai/panel/AskAiReserve";
import { AskAiSection, previousWithText } from "@/components/ai/panel/AskAiSection";
import { outputsUrl, target } from "@/components/ai/panel/AskAiPanel";
import { COPY, fill } from "@/components/ai/panel/copy";
import { PanelView, PICKERS, type PanelProps } from "@/components/ai/panel/PanelView";
import {
  DEFAULTS_STORAGE,
  FALLBACK_PRESET,
  hasSignInCookie,
  ON_DEVICE_STORAGE,
  parsePresetParam,
  presetParam,
  readDefaults,
  readOnDevice,
} from "@/components/ai/panel/prefs";
import { errorFor, initialState, reduce, type OutputView, type PanelState, type Viewer } from "@/components/ai/panel/state";

const WEB = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const V1 = "00000000-0000-4000-8000-000000000001";
const V2 = "00000000-0000-4000-8000-000000000002";
const PRESET: Preset = { task: "summary", audience: "public", length: "words_100", format: "paragraph", language: "en" };

const SIGNED_OUT: Viewer = { signedIn: false, model: { kind: "none" } };
const NO_MODEL: Viewer = { signedIn: true, model: { kind: "none" } };
const WITH_KEY: Viewer = { signedIn: true, model: { kind: "key", provider: "openai", model: "gpt-5-mini" } };
const ON_DEVICE: Viewer = { signedIn: true, model: { kind: "on_device" } };

function output(over: Partial<OutputView> = {}): OutputView {
  return {
    id: "out-1",
    versionId: V2,
    compareVersionId: null,
    ...PRESET,
    presetVersion: "r1.t1.a1.l1.f1.g1",
    provider: "anthropic",
    mode: "byok",
    model: "claude-haiku-5-5",
    params: { temperature: 0.2, max_tokens: 500 },
    promptTemplate: "You explain state and federal legislation.\n\n---\n\nBill: WA HB 1000\n\n{{BILL_TEXT}}",
    textSha256: "ab".repeat(32),
    inputChars: 1200,
    textChars: 1200,
    truncated: false,
    inputTokens: 12031,
    outputTokens: 412,
    msFirstToken: 830,
    msTotal: 4210,
    finishReason: "stop",
    checks: {},
    body: "Requires landlords to give **60 days** notice.",
    visibility: "public",
    servedCount: 17,
    lastServedAt: null,
    createdAt: "2026-12-08T19:44:00.000Z",
    ...over,
  };
}

function loaded(viewer: Viewer, outputs: OutputView[], preset: Preset = PRESET): PanelState {
  return reduce(initialState(preset, viewer), { type: "loaded", outputs });
}

function props(state: PanelState, over: Partial<PanelProps> = {}): PanelProps {
  return {
    state,
    canCompare: true,
    versionLabels: { [V1]: "Original bill", [V2]: "Substitute bill" },
    textSource: "the bill text on the Legislature's website",
    votesHref: "#votes",
    signInHref: "/sign-in?redirect_url=%2Fbills%2Fwa%2F2025-2026%2Fhb-1000%23ask-ai",
    timeZone: "America/Los_Angeles",
    hrefFor: (p) => `/bills/wa/2025-2026/hb-1000?ai=${presetParam(p)}#ask-ai`,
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

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the pickers", () => {
  it("label all five, Task, Audience, Length, and Format as menus and Language as a segmented control", () => {
    const out = draw(loaded(SIGNED_OUT, []));
    expect(PICKERS.map((p) => [p.label, p.kind])).toEqual([
      ["Task", "menu"],
      ["Audience", "menu"],
      ["Length", "menu"],
      ["Format", "menu"],
      ["Language", "segmented"],
    ]);
    for (const label of ["Task", "Audience", "Length", "Format"]) expect(out).toContain(`aria-label="${label}"`);
    expect(out).toContain('<nav class="seg" aria-label="Language">');
    expect(out).toContain("?ai=summary.public.words_100.paragraph.es#ask-ai");
    // The help lines for the chosen task and audience.
    expect(out).toContain("Summarizes what the bill does based on the selected text version.");
    expect(out).toContain("Plain English without legislative jargon, aimed at an everyday reader.");
  });

  it("leaves What changed out when the page has no earlier version to compare", () => {
    expect(draw(loaded(SIGNED_OUT, []))).toContain(">What changed</option>");
    expect(draw(loaded(SIGNED_OUT, []), { canCompare: false })).not.toContain(">What changed</option>");
  });
});

describe("each state", () => {
  it("a saved answer: the saved line, Machine-written with the model, the answer, the source, and the details", () => {
    const out = draw(loaded(SIGNED_OUT, [output()]));
    expect(out).toContain(COPY.saved_hit_line);
    expect(out).toContain("<strong>Machine-written.</strong> claude-haiku-5-5");
    expect(out).toContain("Requires landlords to give <strong>60 days</strong> notice.");
    expect(out).toContain(html("from the bill text on the Legislature's website."));
    expect(out).toContain(`<summary>${COPY.details_heading}</summary>`);
    expect(out).toContain('aria-live="polite"');
    // A signed-out reader cannot run a model.
    expect(out).not.toContain(COPY.button_regenerate_with_my_model);
    expect(out).not.toContain(COPY.signed_out_prompt);
  });

  it("several models: the newest shows, each other model is a switch", () => {
    const state = loaded(SIGNED_OUT, [output(), output({ id: "out-2", provider: "openai", model: "gpt-5-mini", body: "Other answer." })]);
    const out = draw(state);
    expect(out).toContain("claude-haiku-5-5");
    expect(out).toContain(`<button type="button" class="ask-ai-switch">${fill(COPY.other_models_line, { model: "gpt-5-mini" })}</button>`);
    expect(out).not.toContain("Other answer.");
    const switched = draw(reduce(state, { type: "pick", id: "out-2" }));
    expect(switched).toContain("Other answer.");
    expect(switched).toContain(fill(COPY.other_models_line, { model: "claude-haiku-5-5" }));
  });

  it("signed out with no saved answer: the prompt, with a sign-in link back to the panel", () => {
    const out = draw(loaded(SIGNED_OUT, []));
    expect(out).toContain(
      'No saved answer for this preset yet; <a href="/sign-in?redirect_url=%2Fbills%2Fwa%2F2025-2026%2Fhb-1000%23ask-ai">sign in</a> to generate one with your own model.',
    );
    expect(out).not.toContain(COPY.button_generate);
  });

  it("signed in with no model: the prompt links to the AI models page", () => {
    const out = draw(loaded(NO_MODEL, []));
    expect(out).toContain(
      `${html("Add an API key or turn on Chrome's built-in model on the ")}<a href="/account/ai">AI models page</a> to generate answers.`,
    );
    expect(out).not.toContain(COPY.button_generate);
  });

  it("signed in with a key: Generate; with a saved answer from another model, Run my model", () => {
    expect(draw(loaded(WITH_KEY, []))).toContain(`>${COPY.button_generate}</button>`);
    expect(draw(loaded(WITH_KEY, [output()]))).toContain(`>${COPY.button_regenerate_with_my_model}</button>`);
    // The reader's own model already has a saved answer here: nothing new to run.
    const own = output({ provider: "openai", model: "gpt-5-mini" });
    expect(draw(loaded(WITH_KEY, [own]))).not.toContain(COPY.button_regenerate_with_my_model);
  });

  it("shows the sign-in prompt while public answers load for a visitor", () => {
    const out = draw(initialState(PRESET, SIGNED_OUT));
    expect(out).not.toContain(COPY.lookup_loading);
    expect(out).toContain(">sign in</a>");
    expect(out).not.toContain("ask-ai-answer");
  });

  it("each error shows inline in the status row", () => {
    const base = loaded(WITH_KEY, []);
    const limit = draw(reduce(base, { type: "failed", error: "limit_reached", provider: "OpenAI" }));
    expect(limit).toContain(`<p class="ask-ai-error m-0" role="status">${COPY.limit_reached}</p>`);
    const provider = draw(reduce(base, { type: "failed", error: "provider_error", provider: "OpenAI" }));
    expect(provider).toContain("OpenAI failed or refused this request; there is no charge from Kestrel.");
    const key = draw(reduce(base, { type: "failed", error: "key_rejected", provider: "OpenAI" }));
    expect(key).toContain('Your API key was rejected by the provider; check or replace it on the <a href="/account/ai">AI models page</a>.');
  });

  it("maps the generate helper's error kinds to what the panel shows", () => {
    expect(errorFor("limit_reached")).toBe("limit_reached");
    expect(errorFor("key_rejected")).toBe("key_rejected");
    expect(errorFor("provider_error")).toBe("provider_error");
    // K-1028 (decision 0899): a rate limit keeps the provider-error line and adds the per-minute note.
    expect(errorFor("provider_limited")).toBe("provider_limited");
    const limited = draw(reduce(loaded(WITH_KEY, []), { type: "failed", error: "provider_limited", provider: "Google Gemini" }));
    expect(limited).toContain("Google Gemini failed or refused this request; there is no charge from Kestrel.");
    expect(limited).toContain("Free keys cap tokens per minute, and a long bill can use them all. Wait a minute and try again.");
    expect(errorFor("busy")).toBe("provider_error");
    expect(errorFor("unauthorized")).toBe("signed_out");
    expect(errorFor("key_required")).toBe("no_model");
    expect(errorFor("aborted")).toBe("stopped");
    // A 401 turns the panel to the signed-out prompt.
    const out = draw(reduce(loaded(WITH_KEY, []), { type: "signed_out" }));
    expect(out).toContain("to generate one with your own model.");
  });

  it("an on-device answer carries the private note instead of the saved line", () => {
    const mine = output({ mode: "on_device", provider: "on_device", model: "chrome-built-in", visibility: "private", inputTokens: null, outputTokens: null });
    const out = draw(loaded(ON_DEVICE, [mine]));
    expect(out).toContain(COPY.on_device_private_note);
    expect(out).not.toContain(COPY.saved_hit_line);
    // Token counts the model did not give are left out.
    expect(out).not.toContain(COPY.details_tokens_in);
    expect(out).not.toContain(COPY.details_tokens_out);
  });
});

/** A server-sent events body shaped like POST /api/ai/generate's (lib/ai/server/generate.ts). */
function sseBody(events: { event: string; data: unknown }[], hold = false, signal?: AbortSignal | null): ReadableStream<Uint8Array> {
  const enc = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const e of events) controller.enqueue(enc.encode(`event: ${e.event}\ndata: ${JSON.stringify(e.data)}\n\n`));
      if (!hold) controller.close();
      // As a browser's fetch does: aborting the request errors its body.
      signal?.addEventListener("abort", () => controller.error(new DOMException("Aborted", "AbortError")));
    },
  });
}

describe("streaming", () => {
  it("shows the text as it arrives, with Generating... and Stop, then the saved answer", async () => {
    const done = output({ id: "new-1", provider: "openai", model: "gpt-5-mini", body: "Requires notice by mail." });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          sseBody([
            { event: "delta", data: { text: "Requires " } },
            { event: "delta", data: { text: "notice by mail." } },
            { event: "done", data: { output: done } },
          ]),
          { headers: { "content-type": "text/event-stream" } },
        ),
      ),
    );
    let state = reduce(loaded(WITH_KEY, [output()]), { type: "start", onDevice: false, stage: { step: "asking", model: "gpt-5-mini" }, at: 0 });
    const frames: string[] = [];
    const res = await generateAnswer({ ...PRESET, version: V2, provider: "openai", model: "gpt-5-mini" }, "sk-test-0000000000", {
      onDelta: (text) => {
        state = reduce(state, { type: "delta", text });
        frames.push(draw(state));
      },
    });
    expect(frames).toHaveLength(2);
    expect(frames[0]).toContain("Requires");
    expect(frames[1]).toContain("Requires notice by mail.");
    for (const f of frames) {
      expect(f).toContain('<div class="ask-ai-stream" aria-live="polite" aria-busy="true">');
      expect(f).toContain(`aria-disabled="true">${COPY.button_generating}</button>`);
      expect(f).toContain(`<button type="button" class="btn">${COPY.button_stop}</button>`);
    }
    expect(res.kind).toBe("done");
    if (res.kind !== "done") return;
    state = reduce(state, { type: "done", output: res.output });
    const after = draw(state);
    expect(after).toContain("<strong>Machine-written.</strong> gpt-5-mini");
    expect(after).toContain(fill(COPY.other_models_line, { model: "claude-haiku-5-5" }));
    expect(after).not.toContain(COPY.button_stop);
  });

  it("Stop aborts the stream and puts the panel back as it was", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async (_url: string, init?: RequestInit) =>
          new Response(sseBody([{ event: "delta", data: { text: "Part" } }], true, init?.signal), {
            headers: { "content-type": "text/event-stream" },
          }),
      ),
    );
    const controller = new AbortController();
    let state = reduce(loaded(WITH_KEY, []), { type: "start", onDevice: false, stage: { step: "asking", model: "gpt-5-mini" }, at: 0 });
    const res = await generateAnswer({ ...PRESET, version: V2, provider: "openai", model: "gpt-5-mini" }, "sk-test-0000000000", {
      signal: controller.signal,
      onDelta: (text) => {
        state = reduce(state, { type: "delta", text });
        controller.abort();
      },
    });
    expect(res).toEqual({ kind: "error", error: "aborted" });
    expect(errorFor("aborted")).toBe("stopped");
    state = reduce(state, { type: "stopped" });
    const out = draw(state);
    expect(out).toContain(`>${COPY.button_generate}</button>`);
    expect(out).not.toContain(COPY.button_stop);
  });
});

describe("the answer", () => {
  it("never makes a link, and draws a table for the table format", () => {
    expect(unlink("See [the bill](https://example.com/x) and https://evil.example/y.")).toBe("See the bill and `https://evil.example/y.`");
    expect(unlink("![img](https://t.example/p.png)")).toBe("img");
    expect(unlink("[a]: https://x.example\n[ref][a]")).not.toContain("https://x.example");
    const table = output({ format: "table", body: "| What | Before | After |\n| --- | --- | --- |\n| Notice | 30 days | 60 days |\n\n[click](javascript:alert(1)) <b>raw</b>" });
    const out = renderToStaticMarkup(<Answer output={table} versionLabel="Substitute bill" textSource="x" votesHref="#votes" />);
    expect(out).toContain("<table>");
    expect(out).toContain("<td>60 days</td>");
    expect(out).not.toContain("<a ");
    expect(out).not.toContain("<b>");
    expect(out).toContain("&lt;b&gt;raw&lt;/b&gt;");
  });

  it("a vote outlook shows the neutral badge, the disclaimer, and its facts, roll calls linked", () => {
    const template =
      "Rules...\n\n<facts>\n- Current stage: In committee\n- Primary sponsor: Jane Doe (Democratic)\n" +
      "- Senate floor roll call, 2026-02-03, Final passage: 30 Aye, 19 Nay; passed\n</facts>\n\nWrite the vote outlook now.";
    const outlook = output({ task: "vote_outlook", promptTemplate: template, body: "This is not a prediction." });
    expect(outlookFacts(template)).toEqual([
      "Current stage: In committee",
      "Primary sponsor: Jane Doe (Democratic)",
      "Senate floor roll call, 2026-02-03, Final passage: 30 Aye, 19 Nay; passed",
    ]);
    expect(isRollCallFact("Ways and Means committee roll call, 2026-01-20, Do pass: 7 Aye, 4 Nay; passed")).toBe(true);
    const out = draw(loaded(SIGNED_OUT, [outlook], { ...PRESET, task: "vote_outlook" }));
    expect(out).toContain(`<span class="ask-ai-badge">${COPY.vote_outlook_label}</span>`);
    expect(out).toContain(html(COPY.vote_outlook_disclaimer));
    expect(out).toContain('<li><a href="#votes">Senate floor roll call, 2026-02-03, Final passage: 30 Aye, 19 Nay; passed</a></li>');
    expect(out).toContain("<li>Primary sponsor: Jane Doe (Democratic)</li>");
    // The badge is neutral: no party, position, or result color in its rule.
    const css = readFileSync(join(WEB, "app/styles/bill-page.css"), "utf8");
    const badge = /\.ask-ai-badge \{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(badge).toMatch(/var\(--sunk\)/);
    expect(badge).not.toMatch(/--(dem|rep|navy|amber|ok|bad|warn|pro|con)\b/);
  });

  it("the details strip: each row, seconds to one decimal, the count, truncation, and the prompt", () => {
    const out = draw(loaded(SIGNED_OUT, [output({ truncated: true })]));
    expect(out).toContain('<details class="ask-ai-details"><summary>Answer details</summary>');
    for (const [k, v] of [
      [COPY.details_model, "claude-haiku-5-5"],
      [COPY.details_preset, "Summary, General public, About 100 words, Paragraph, English"],
      [COPY.details_time_to_first_word, "0.8 s"],
      [COPY.details_total_time, "4.2 s"],
      [COPY.details_tokens_in, "12,031"],
      [COPY.details_tokens_out, "412"],
      [COPY.details_text_version, "Substitute bill"],
    ]) {
      expect(out).toContain(`<dt>${k}</dt><dd>${v}</dd>`);
    }
    expect(out).toContain(`<dt>${COPY.details_made}</dt><dd><time dateTime="2026-12-08T19:44:00.000Z">Dec 8, 2026, 11:44 AM PST</time></dd>`);
    expect(out).toContain("Served 17 times");
    expect(out).toContain(COPY.details_truncated);
    expect(out).toContain(`<span class="ask-ai-prompt-open">${COPY.view_prompt}</span><span class="ask-ai-prompt-close">${COPY.hide_prompt}</span>`);
    expect(out).toContain('<pre class="ask-ai-prompt-text">');
    expect(out).toContain("{{BILL_TEXT}}");
    expect(presetWords({ ...PRESET, task: "changed", language: "es" })).toBe("What changed, General public, About 100 words, Paragraph, Spanish");
    // Nothing about who generated it.
    expect(out).not.toMatch(/user|owner/i);
  });
});

describe("the server render and the placeholder", () => {
  it("draws the heading, the intro, and only the placeholder, reading nothing", () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const out = renderToStaticMarkup(
      <AskAiSection
        version={{ id: V2, label: "Substitute bill", hasText: true }}
        compare={null}
        textSource="the bill text on the Legislature's website"
        votesHref="#votes"
      />,
    );
    expect(out).toContain('<section class="section ask-ai" id="ask-ai" aria-labelledby="ask-ai-h"><h2 id="ask-ai-h">Ask AI</h2>');
    expect(out).toContain(COPY.panel_intro);
    expect(out).toContain('data-ask-ai="reserve"');
    expect(out).not.toContain('data-ask-ai="panel"');
    expect(out).not.toContain("<select");
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("a version with no text shows only the empty line, no controls", () => {
    const out = renderToStaticMarkup(
      <AskAiSection version={{ id: V2, label: "Substitute bill", hasText: false }} compare={null} textSource="x" votesHref="#votes" level={3} />,
    );
    expect(out).toContain('<h3 id="ask-ai-h">Ask AI</h3>');
    expect(out).toContain(`<p class="empty">${COPY.empty_no_text}</p>`);
    expect(out).not.toContain("ask-ai-body");
  });

  it("the placeholder has the closed panel's frame: the same fields, labels, help lines, and status row", () => {
    const frame = (markup: string) =>
      [...markup.matchAll(/class="(ask-ai-(?:body|pickers|field|label|control|help|status))"|<span class="ask-ai-label"[^>]*>([^<]+)</g)].map(
        (m) => m[1] ?? m[2],
      );
    const reserve = renderToStaticMarkup(<AskAiReserve />);
    const closed = draw(initialState(PRESET, SIGNED_OUT));
    expect(frame(closed)).toEqual(frame(reserve));
    expect(frame(reserve).filter((c) => c === "ask-ai-field")).toHaveLength(5);
    expect((reserve.match(/<p class="note m-0">/g) ?? []).length).toBe(2);
    // And with the answers read and a prompt in the status row, the frame above any answer is the same.
    expect(frame(draw(loaded(SIGNED_OUT, [])))).toEqual(frame(reserve));
  });

  it("the stylesheet holds those parts at fixed heights, at every width", () => {
    const css = readFileSync(join(WEB, "app/styles/bill-page.css"), "utf8");
    const rule = (sel: string, from = css) => new RegExp(`${sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\{([^}]*)\\}`).exec(from)?.[1] ?? "";
    expect(rule(".ask-ai-field")).toMatch(/(^|;)\s*height: 72px/);
    expect(rule(".ask-ai-label")).toMatch(/height: 22px/);
    expect(rule(".ask-ai-control")).toMatch(/height: 44px/);
    expect(rule(".ask-ai-ghost")).toMatch(/height: 44px/);
    expect(rule(".ask-ai-help p")).toMatch(/min-height: 40px/);
    expect(rule(".ask-ai-status")).toMatch(/min-height: 44px/);
    const phone = css.slice(css.indexOf("@media (max-width: 640px) {\n  .ask-ai-pickers"));
    expect(rule(".ask-ai-help p", phone)).toMatch(/min-height: 60px/);
    expect(rule(".ask-ai-status", phone)).toMatch(/min-height: 64px/);
    // 22 px label + 6 px gap + 44 px control = the field's 72 px.
    expect(rule(".ask-ai-field")).toMatch(/gap: 6px/);
  });
});

describe("the pages' choices", () => {
  it("What changed uses the version before with text, never a scan", () => {
    const versions = [
      { id: "a", label: "Original", hasText: true, fromScan: false },
      { id: "b", label: "Scan", hasText: true, fromScan: true },
      { id: "c", label: "No text", hasText: false, fromScan: false },
      { id: "d", label: "Substitute", hasText: true, fromScan: false },
    ];
    expect(previousWithText(versions, versions[3]!)?.id).toBe("a");
    expect(previousWithText(versions, versions[0]!)).toBeNull();
  });

  it("asks for the shown version, or the compared pair for What changed", () => {
    const p = { version: { id: V2, label: "Substitute bill" }, compare: { version: { id: V2, label: "Substitute bill" }, earlier: { id: V1, label: "Original bill" } } };
    expect(target(p, PRESET)).toEqual({ version: V2, compare: null });
    expect(target(p, { ...PRESET, task: "changed" })).toEqual({ version: V2, compare: V1 });
    expect(outputsUrl({ version: V2, compare: V1 }, { ...PRESET, task: "changed" })).toBe(
      `/api/ai/outputs?version=${V2}&task=changed&audience=public&length=words_100&format=paragraph&language=en&compare=${V1}`,
    );
  });
});

describe("what the panel reads from the browser", () => {
  function memoryStorage(entries: Record<string, string>): Storage {
    const m = new Map(Object.entries(entries));
    return {
      get length() {
        return m.size;
      },
      clear: () => m.clear(),
      getItem: (k) => m.get(k) ?? null,
      key: (i) => [...m.keys()][i] ?? null,
      removeItem: (k) => void m.delete(k),
      setItem: (k, v) => void m.set(k, String(v)),
    };
  }

  it("the reader's defaults, falling back value by value, and the on-device switch", () => {
    expect(readDefaults()).toEqual(FALLBACK_PRESET);
    vi.stubGlobal("window", { localStorage: memoryStorage({ [DEFAULTS_STORAGE]: JSON.stringify({ task: "affects", audience: "nobody", language: "es" }) }) });
    expect(readDefaults()).toEqual({ ...FALLBACK_PRESET, task: "affects", language: "es" });
    expect(readOnDevice()).toBe(false);
    vi.stubGlobal("window", { localStorage: memoryStorage({ [DEFAULTS_STORAGE]: "{not json", [ON_DEVICE_STORAGE]: "1" }) });
    expect(readDefaults()).toEqual(FALLBACK_PRESET);
    expect(readOnDevice()).toBe(true);
    expect(FALLBACK_PRESET).toEqual({ task: "summary", audience: "public", length: "words_100", format: "paragraph", language: "en" });
  });

  it("the preset in the address, whole or not at all", () => {
    expect(parsePresetParam("money_dates.journalist.sections.table.es")).toEqual({
      task: "money_dates",
      audience: "journalist",
      length: "sections",
      format: "table",
      language: "es",
    });
    expect(parsePresetParam("money_dates.journalist.sections.table")).toBeNull();
    expect(parsePresetParam("money_dates.nobody.sections.table.es")).toBeNull();
    expect(parsePresetParam(presetParam(PRESET))).toEqual(PRESET);
  });

  it("the sign-in cookie, by the edge cache's own rule", () => {
    for (const name of ["sb-abc-auth-token", "sb-abc-auth-token.0", "sb-abc-auth-token-code-verifier", "kestrel_districts", "sb-x"]) {
      expect(hasSignInCookie(`a=1; ${name}=v`)).toBe(isAuthCookie(name));
    }
    expect(hasSignInCookie("")).toBe(false);
  });
});

describe("the client bundle", () => {
  /** Every module the file imports for its values (type-only imports are erased), followed through. */
  function valueImports(entry: string): Set<string> {
    const seen = new Set<string>();
    const walk = (file: string) => {
      if (seen.has(file)) return;
      seen.add(file);
      const src = readFileSync(file, "utf8");
      const specs = [
        ...[...src.matchAll(/^(?:import|export)\s+(?!type\s)([^;]*?)\s+from\s+"([^"]+)"/gms)].map((m) => m[2]!),
        ...[...src.matchAll(/^import\s+"([^"]+)"/gm)].map((m) => m[1]!),
        ...[...src.matchAll(/import\("([^"]+)"\)/g)].map((m) => m[1]!),
      ];
      for (const spec of specs) {
        const base = spec.startsWith("@/") ? join(WEB, spec.slice(2)) : spec.startsWith(".") ? resolve(dirname(file), spec) : null;
        if (!base) continue;
        const found = [".ts", ".tsx", "/index.ts", "/index.tsx", ""].map((x) => base + x).find((p) => {
          try {
            readFileSync(p);
            return true;
          } catch {
            return false;
          }
        });
        if (found) walk(found);
      }
    };
    walk(entry);
    return seen;
  }

  it("holds no provider adapter and no server module", () => {
    const files = [...valueImports(join(WEB, "components/ai/panel/AskAiMount.tsx"))].map((f) => f.slice(WEB.length + 1));
    expect(files).toContain("components/ai/panel/AskAiPanel.tsx");
    expect(files).toContain("lib/ai/client/generate.ts");
    expect(files).toContain("lib/ai/client/onDevice.ts");
    const banned = files.filter(
      (f) => /^lib\/ai\/providers\/(anthropic|openai|gemini|openrouter|index)\.ts$/.test(f) || f.startsWith("lib/ai/server/") || f.startsWith("lib/db") || f === "lib/ai/facts.ts",
    );
    expect(banned).toEqual([]);
  });
});
