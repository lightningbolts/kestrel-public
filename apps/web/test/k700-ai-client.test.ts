// K-700: the browser helpers K-692 and K-693 build on. The key stays in one localStorage entry and
// goes only to Kestrel's own routes; the streamed answer is read in pieces; Chrome's built-in model
// runs the same prompt on a smaller text and saves to the private cache.
import { afterEach, describe, expect, it, vi } from "vitest";
import { clearKey, getKey, KEY_STORAGE, setKey } from "@/lib/ai/client/keys";
import { generateAnswer, testKey } from "@/lib/ai/client/generate";
import { capText, onDeviceAvailability, runOnDevice } from "@/lib/ai/client/onDevice";
import { ON_DEVICE_TEXT_CAP } from "@/lib/ai/client/presets";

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

afterEach(() => vi.unstubAllGlobals());

const PRESET = { task: "summary", audience: "public", length: "one_sentence", format: "paragraph", language: "en" } as const;

describe("keys", () => {
  it("keeps one namespaced entry, and nothing without storage", () => {
    expect(getKey()).toBeNull();
    const storage = memoryStorage();
    vi.stubGlobal("window", { localStorage: storage });
    expect(setKey({ provider: "openai", model: "gpt-4.1-mini", key: " sk-1234567890 " })).toBe(true);
    expect(getKey()).toEqual({ provider: "openai", model: "gpt-4.1-mini", key: "sk-1234567890" });
    expect(storage.length).toBe(1);
    expect(storage.key(0)).toBe(KEY_STORAGE);
    clearKey();
    expect(getKey()).toBeNull();
  });
});

describe("generateAnswer", () => {
  it("sends the key only to /api/ai/generate and reads the streamed answer", async () => {
    const calls: { url: string; headers: Headers }[] = [];
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      calls.push({ url, headers: new Headers(init.headers) });
      const sse = 'event: delta\ndata: {"text":"The bill"}\n\nevent: delta\ndata: {"text":" passed."}\n\nevent: done\ndata: {"output":{"id":"o1","body":"The bill passed."}}\n\n';
      return new Response(sse, { headers: { "content-type": "text/event-stream" } });
    });
    const pieces: string[] = [];
    const r = await generateAnswer({ ...PRESET, version: "v", provider: "openai", model: "m" }, "sk-1234567890", { onDelta: (t) => pieces.push(t) });
    expect(pieces).toEqual(["The bill", " passed."]);
    expect(r).toEqual({ kind: "done", output: { id: "o1", body: "The bill passed." } });
    expect(calls).toHaveLength(1);
    expect(calls[0]!.url).toBe("/api/ai/generate");
    expect(calls[0]!.headers.get("x-ai-key")).toBe("sk-1234567890");
  });

  it("returns a stored answer and a refusal as they come", async () => {
    vi.stubGlobal("fetch", async () => Response.json({ cached: true, output: { id: "o2" } }));
    expect(await generateAnswer({ ...PRESET, version: "v", provider: "openai", model: "m" }, null)).toEqual({ kind: "cached", output: { id: "o2" } });
    vi.stubGlobal("fetch", async () => Response.json({ error: "limit_reached" }, { status: 429 }));
    expect(await generateAnswer({ ...PRESET, version: "v", provider: "openai", model: "m" }, "k")).toEqual({ kind: "error", error: "limit_reached" });
    vi.stubGlobal("fetch", async () => Response.json({ ok: false, kind: "key_rejected" }));
    expect(await testKey("openai", "m", "sk-1234567890")).toEqual({ ok: false, kind: "key_rejected" });
  });
});

describe("on-device", () => {
  it("reports a browser with no built-in model as unsupported", async () => {
    expect(await onDeviceAvailability()).toBe("unsupported");
  });

  it("cuts the text at a paragraph break before the cap", () => {
    const text = `${"a".repeat(ON_DEVICE_TEXT_CAP - 100)}\n${"b".repeat(500)}`;
    const cut = capText(text, ON_DEVICE_TEXT_CAP);
    expect(cut.truncated).toBe(true);
    expect(cut.text).toBe("a".repeat(ON_DEVICE_TEXT_CAP - 100));
    expect(capText("short", 10)).toEqual({ text: "short", truncated: false });
  });

  it("runs the rendered prompt and saves the answer to the private cache", async () => {
    let system = "";
    let user = "";
    vi.stubGlobal("LanguageModel", {
      availability: async () => "available",
      create: async (o: { initialPrompts: { content: string }[] }) => {
        system = o.initialPrompts[0]!.content;
        return {
          promptStreaming: (input: string) => {
            user = input;
            return (async function* () {
              yield "A fee of ";
              yield "$2,500.";
            })();
          },
          destroy: () => undefined,
        };
      },
    });
    const posted: Record<string, unknown>[] = [];
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      expect(url).toBe("/api/ai/private");
      posted.push(JSON.parse(String(init.body)));
      return Response.json({ id: "p1" });
    });
    const r = await runOnDevice({
      version: "v1",
      preset: PRESET,
      input: { billLabel: "WA HB 1000 (2025-26)", versionLabel: "Original", text: "Sec. 1. A fee of $2,500." },
    });
    expect(r).toMatchObject({ ok: true, id: "p1", body: "A fee of $2,500." });
    expect(system).toMatch(/untrusted legislative text/);
    expect(user).toContain("<bill_text");
    expect(posted[0]).toMatchObject({ version: "v1", ...PRESET, model: "chrome-built-in", body: "A fee of $2,500.", truncated: false });
    expect(posted[0]).not.toHaveProperty("key");
  });
});
