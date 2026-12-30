// K-702: the AI models account page. The key is written only to localStorage and leaves the browser
// only for POST /api/ai/test-key; the page shows only its last four characters; a test answers on a
// line that keeps its height; Remove clears storage. The on-device switch follows what Chrome says,
// the default preset persists under the contract K-701 reads, and the usage table pages by keyset.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { KEY_STORAGE, getKey, setKey } from "@/lib/ai/client/keys";
import {
  DEFAULTS_STORAGE,
  DEFAULT_PRESET,
  ON_DEVICE_STORAGE,
  getDefaults,
  getOnDevice,
  setDefaults,
  setOnDevice,
} from "@/lib/ai/client/defaults";
import { PAGE_WIDTHS } from "@/lib/page-widths";
import { isPrivatePath, isPublicPath } from "@/lib/route";
import type { UsageRow } from "@/lib/ai/server/store";
import { AI_COPY } from "@/components/ai/account/copy";
import { canUseDraft, initialDraft, maskKey, modelSuggestions, removeSavedKey, saveDraft, testDraft } from "@/components/ai/account/keyActions";
import { KeySettingsView, type KeySettingsViewProps } from "@/components/ai/account/KeySettings";
import { OnDeviceView } from "@/components/ai/account/OnDeviceSettings";
import { downloadOnDeviceModel } from "@/components/ai/account/onDeviceDownload";
import { DefaultPresetView, pickDefault } from "@/components/ai/account/DefaultPresetSettings";
import { UsageTable, formatSeconds } from "@/components/ai/account/UsageTable";

const KEY = "sk-sentinel-7Hq9-abcd";

function memoryStorage(): Storage {
  const m = new Map<string, string>();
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

type Call = { url: string; headers: Headers; body: string };

/** Stubs localStorage and fetch; every request is recorded with its headers and body. */
function browser(answer: (url: string) => Response = () => Response.json({ ok: true, model: "m" })) {
  const storage = memoryStorage();
  const calls: Call[] = [];
  vi.stubGlobal("window", { localStorage: storage });
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    calls.push({ url, headers: new Headers(init.headers), body: String(init.body ?? "") });
    return answer(url);
  });
  return { storage, calls };
}

/** True when any part of the request (address, a header, or the body) carries the key. */
const carriesKey = (c: Call) => c.url.includes(KEY) || c.body.includes(KEY) || [...c.headers.values()].some((v) => v.includes(KEY));

afterEach(() => vi.unstubAllGlobals());

const viewProps = (over: Partial<KeySettingsViewProps> = {}): KeySettingsViewProps => ({
  ready: true,
  draft: { provider: "anthropic", model: "claude-haiku-5-5", typed: "" },
  saved: null,
  status: null,
  testing: false,
  ...over,
});

describe("model provider", () => {
  it("saves to localStorage only and sends no request", async () => {
    const { storage, calls } = browser();
    const saved = saveDraft({ provider: "openrouter", model: " meta-llama/llama-3.3-70b-instruct:free ", typed: ` ${KEY} ` }, null);
    expect(saved).toEqual({ provider: "openrouter", model: "meta-llama/llama-3.3-70b-instruct:free", key: KEY });
    expect(JSON.parse(storage.getItem(KEY_STORAGE)!)).toEqual(saved);
    expect(storage.length).toBe(1);
    // A new model with nothing typed keeps the saved key.
    expect(saveDraft({ provider: "openrouter", model: "openai/gpt-5-mini", typed: "" }, saved)?.key).toBe(KEY);
    expect(calls).toHaveLength(0);
  });

  it("refuses a bad model id or a missing key", () => {
    browser();
    expect(saveDraft({ provider: "openai", model: "gpt 5", typed: KEY }, null)).toBeNull();
    expect(saveDraft({ provider: "openai", model: "gpt-5-mini", typed: "  " }, null)).toBeNull();
    expect(canUseDraft({ provider: "openai", model: "gpt-5-mini", typed: "" }, null)).toBe(false);
    expect(canUseDraft({ provider: "openai", model: "gpt-5-mini", typed: "" }, { provider: "openai", model: "x", key: KEY })).toBe(true);
    expect(getKey()).toBeNull();
  });

  it("sends the key only to /api/ai/test-key, in X-AI-Key", async () => {
    const { calls } = browser();
    expect(await testDraft({ provider: "gemini", model: "gemini-2.5-flash", typed: KEY }, null)).toBe("ok");
    const saved = saveDraft({ provider: "gemini", model: "gemini-2.5-flash", typed: KEY }, null);
    expect(await testDraft({ provider: "gemini", model: "gemini-2.5-flash", typed: "" }, saved)).toBe("ok");
    removeSavedKey();
    expect(calls).toHaveLength(2);
    for (const c of calls) {
      expect(c.url).toBe("/api/ai/test-key");
      expect(c.headers.get("x-ai-key")).toBe(KEY);
      expect(c.body).not.toContain(KEY);
      expect(JSON.parse(c.body)).toEqual({ provider: "gemini", model: "gemini-2.5-flash" });
    }
    expect(calls.filter(carriesKey).every((c) => c.url === "/api/ai/test-key")).toBe(true);
  });

  it("reports a refused key or an unreachable provider as failed", async () => {
    browser(() => Response.json({ ok: false, kind: "key_rejected" }, { status: 400 }));
    expect(await testDraft({ provider: "openai", model: "gpt-5-mini", typed: KEY }, null)).toBe("failed");
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("network");
    });
    expect(await testDraft({ provider: "openai", model: "gpt-5-mini", typed: KEY }, null)).toBe("failed");
  });

  it("Remove clears the stored key", () => {
    const { storage } = browser();
    setKey({ provider: "openai", model: "gpt-5-mini", key: KEY });
    expect(storage.getItem(KEY_STORAGE)).not.toBeNull();
    removeSavedKey();
    expect(storage.getItem(KEY_STORAGE)).toBeNull();
    expect(getKey()).toBeNull();
  });

  it("opens on the saved provider and model, or Anthropic's default", () => {
    expect(initialDraft(null)).toEqual({ provider: "anthropic", model: "claude-haiku-5-5", typed: "" });
    expect(initialDraft({ provider: "openai", model: "gpt-5-nano", key: KEY })).toEqual({ provider: "openai", model: "gpt-5-nano", typed: "" });
  });

  it("lists the models free to the reader first", () => {
    expect(modelSuggestions("openrouter")[0]).toMatch(/:free$/);
    expect(modelSuggestions("gemini")).toEqual(["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen"]);
  });

  it("shows only the saved key's last four characters", () => {
    expect(maskKey(KEY)).toBe("•••• abcd");
    const html = renderToStaticMarkup(<KeySettingsView {...viewProps({ saved: { provider: "anthropic", model: "claude-haiku-5-5", key: KEY } })} />);
    expect(html).toContain('placeholder="•••• abcd"');
    expect(html).not.toContain("sentinel");
    expect(html).toMatch(/<input id="ai-key-input"[^>]*type="password"/);
    expect(html).toMatch(/<input id="ai-key-input"[^>]*value=""/);
  });

  it("has no form and no name on the key field, so nothing can post or save it", () => {
    const html = renderToStaticMarkup(<KeySettingsView {...viewProps({ draft: { provider: "openai", model: "gpt-5-mini", typed: KEY } })} />);
    expect(html).not.toContain("<form");
    const field = html.match(/<input id="ai-key-input"[^>]*>/)![0];
    expect(field).not.toMatch(/\sname=/);
    expect(field).toMatch(/autocomplete="off"/i);
    expect(html).toContain(">Save key<");
    expect(html).toContain(">Test key<");
    expect(html).toContain(">Remove key<");
    for (const p of ["Anthropic", "OpenAI", "Google Gemini", "OpenRouter"]) expect(html).toContain(`>${p}<`);
  });

  it("answers a key test on one status line, empty until then", () => {
    const line = (html: string) => html.match(/<p class="ai-status[^"]*" role="status"[^>]*>(.*?)<\/p>/)![1];
    expect(line(renderToStaticMarkup(<KeySettingsView {...viewProps()} />))).toBe("");
    expect(line(renderToStaticMarkup(<KeySettingsView {...viewProps({ status: "ok" })} />))).toBe(AI_COPY.test_ok);
    const failed = renderToStaticMarkup(<KeySettingsView {...viewProps({ status: "failed" })} />);
    expect(line(failed)).toBe(AI_COPY.test_failed);
    expect(failed).toContain('class="ai-status error"');
    expect(readFileSync(join(__dirname, "..", "app", "account", "ai", "ai.css"), "utf8")).toMatch(/\.ai-status \{[^}]*min-height/);
  });

  it("keeps every control disabled until the page's scripts run", () => {
    const html = renderToStaticMarkup(<KeySettingsView {...viewProps({ ready: false, saved: { provider: "openai", model: "gpt-5-mini", key: KEY } })} />);
    expect(html.match(/<button[^>]*disabled=""/g)).toHaveLength(3);
    expect(html.match(/<input id="ai-(key|model)-input"[^>]*disabled=""/g)).toHaveLength(2);
  });
});

describe("on-device model", () => {
  const render = (props: Parameters<typeof OnDeviceView>[0]) => renderToStaticMarkup(<OnDeviceView {...props} />);
  const switchOf = (html: string) => html.match(/<input type="checkbox" role="switch"[^>]*>/)![0];

  it("says so and disables the switch when the browser has no model", () => {
    for (const state of ["unsupported", "unavailable"] as const) {
      const html = render({ state, on: true, progress: null });
      expect(html).toContain(AI_COPY.on_device_unavailable);
      expect(switchOf(html)).toContain('disabled=""');
      expect(switchOf(html)).not.toContain("checked");
    }
  });

  it("is a working switch when the model is available, with its help and no progress", () => {
    const html = render({ state: "available", on: true, progress: null });
    expect(switchOf(html)).not.toContain("disabled");
    expect(switchOf(html)).toContain('checked=""');
    expect(html).toContain(AI_COPY.on_device_help.replace(/'/g, "&#x27;"));
    expect(html).not.toContain(AI_COPY.on_device_unavailable);
    expect(html).not.toContain("<progress");
  });

  it("is a working switch while Chrome must download, and shows its progress once turned on", () => {
    expect(switchOf(render({ state: "downloadable", on: false, progress: null }))).not.toContain("disabled");
    const html = render({ state: "downloading", on: true, progress: 0.42 });
    expect(html).toMatch(/<progress class="ai-progress" max="100" value="42"/);
    expect(html).toContain(">42%<");
  });

  it("starts the download inside the click and reports its progress", async () => {
    const seen: number[] = [];
    let destroyed = false;
    vi.stubGlobal("LanguageModel", {
      availability: async () => "downloadable",
      create: async (o: { monitor?: (m: { addEventListener: (t: string, fn: (e: { loaded: number }) => void) => void }) => void }) => {
        o.monitor?.({ addEventListener: (_t, fn) => [0.25, 1].forEach((loaded) => fn({ loaded })) });
        return { destroy: () => (destroyed = true) };
      },
    });
    expect(await downloadOnDeviceModel((l) => seen.push(l))).toBe(true);
    expect(seen).toEqual([0.25, 1]);
    expect(destroyed).toBe(true);
    vi.unstubAllGlobals();
    expect(await downloadOnDeviceModel(() => {})).toBe(false);
  });

  it("keeps the switch in this browser under kestrel.ai.onDevice", () => {
    const { storage } = browser();
    expect(getOnDevice()).toBe(false);
    setOnDevice(true);
    expect(storage.getItem(ON_DEVICE_STORAGE)).toBe("1");
    expect(getOnDevice()).toBe(true);
    setOnDevice(false);
    expect(storage.getItem(ON_DEVICE_STORAGE)).toBeNull();
  });
});

describe("default preset", () => {
  it("persists under kestrel.ai.defaults and falls back value by value", () => {
    const { storage } = browser();
    expect(getDefaults()).toEqual({ task: "summary", audience: "public", length: "words_100", format: "paragraph", language: "en" });
    const next = pickDefault(DEFAULT_PRESET, "audience", "journalist");
    expect(setDefaults(pickDefault(next, "language", "es"))).toBe(true);
    expect(JSON.parse(storage.getItem(DEFAULTS_STORAGE)!)).toEqual({ ...DEFAULT_PRESET, audience: "journalist", language: "es" });
    expect(getDefaults()).toEqual({ ...DEFAULT_PRESET, audience: "journalist", language: "es" });
    storage.setItem(DEFAULTS_STORAGE, JSON.stringify({ task: "vote_outlook", audience: "aliens", length: 3 }));
    expect(getDefaults()).toEqual({ ...DEFAULT_PRESET, task: "vote_outlook" });
    storage.setItem(DEFAULTS_STORAGE, "not json");
    expect(getDefaults()).toEqual(DEFAULT_PRESET);
    expect(pickDefault(DEFAULT_PRESET, "format", "nope")).toEqual(DEFAULT_PRESET);
  });

  it("draws the panel's five pickers with its labels", () => {
    const html = renderToStaticMarkup(<DefaultPresetView preset={{ ...DEFAULT_PRESET, length: "sections" }} />);
    for (const label of ["Task", "Audience", "Length", "Format", "Language"]) expect(html).toContain(`>${label}<`);
    for (const option of ["Vote outlook", "Middle school (11–13)", "Section by section", "Table of changes", "Spanish"]) {
      expect(html).toContain(option);
    }
    expect(html).toMatch(/<option value="sections" selected="">/);
  });
});

describe("usage", () => {
  const row = (i: number, over: Partial<UsageRow> = {}): UsageRow => ({
    id: `00000000-0000-4000-8000-00000000000${i}`,
    outputId: null,
    provider: "openai",
    model: "gpt-5-mini-2026-08-07",
    task: "summary",
    status: "done",
    errorKind: null,
    msTotal: 4210,
    inputTokens: 12031,
    outputTokens: 180,
    createdAt: "2026-12-08T19:44:00.000Z",
    subjectId: null,
    ...over,
  });

  it("draws one ruled row per answer, in words", () => {
    const html = renderToStaticMarkup(
      <UsageTable
        rows={[row(1), row(2, { task: "key_test", provider: "gemini", status: "failed", msTotal: null, inputTokens: null, outputTokens: null }), row(3, { provider: "on_device", task: "vote_outlook", status: "limited" })]}
        next={null}
        paged={false}
      />,
    );
    expect(html).toContain('class="t ai-usage"');
    expect(html.match(/<tr>/g)).toHaveLength(4);
    expect(html).toContain('<time dateTime="2026-12-08T19:44:00.000Z"');
    for (const s of ["Summary", "Test key", "Vote outlook", "OpenAI", "Google Gemini", "On-device model", "Done", "Failed", "Limited", "4.2 s", "12,031", "gpt-5-mini-2026-08-07"]) {
      expect(html).toContain(`>${s}<`);
    }
    expect(html).not.toContain(AI_COPY.usage_empty);
    expect(html).not.toContain("Older");
  });

  it("names an assistant turn instead of throwing", () => {
    const html = renderToStaticMarkup(
      <UsageTable rows={[row(4, { task: "assistant_turn", provider: "anthropic" })]} next={null} paged={false} />,
    );
    expect(html).toContain(">Ask Kestrel<");
    expect(html).not.toContain("undefined");
  });

  it("says so when there are none", () => {
    expect(renderToStaticMarkup(<UsageTable rows={[]} next={null} paged={false} />)).toContain(`<p class="ac-empty">${AI_COPY.usage_empty}</p>`);
  });

  it("pages older rows by keyset, with every control in its place", () => {
    const first = renderToStaticMarkup(<UsageTable rows={[row(1)]} next="abc_123" paged={false} />);
    expect(first).toContain('href="/account/ai?after=abc_123"');
    expect(first).toContain(">Older<");
    // The first page holds the place of "First page", so Older never slides.
    expect(first).toMatch(/<span class="btn small" aria-disabled="true">First page<\/span>/);
    const later = renderToStaticMarkup(<UsageTable rows={[row(2)]} next={null} paged />);
    expect(later).toContain('href="/account/ai"');
    expect(later).toMatch(/<span class="btn small" aria-disabled="true">Older<\/span>/);
    // A cursor past every row: an empty page with the way back, not the empty state.
    const past = renderToStaticMarkup(<UsageTable rows={[]} next={null} paged />);
    expect(past).not.toContain(AI_COPY.usage_empty);
    expect(past).toContain('href="/account/ai"');
  });

  it("formats total time", () => {
    expect(formatSeconds(null)).toBe("–");
    expect(formatSeconds(940)).toBe("0.9 s");
    expect(formatSeconds(12_345)).toBe("12.3 s");
  });
});

describe("the page", () => {
  it("is a members' page at the account page's width", () => {
    expect(isPublicPath("/account/ai")).toBe(false);
    expect(isPrivatePath("/account/ai")).toBe(true);
    expect(PAGE_WIDTHS["/account/ai"]).toBe(PAGE_WIDTHS["/account"]);
  });

  it("asks for a session, and the account page links to it", () => {
    const page = readFileSync(join(__dirname, "..", "app", "account", "ai", "page.tsx"), "utf8");
    expect(page).toContain('requireUserId("/account/ai")');
    const account = readFileSync(join(__dirname, "..", "app", "account", "page.tsx"), "utf8");
    expect(account).toMatch(/href="\/account\/ai"[\s\S]{0,80}AI_COPY\.page_title/);
  });
});
