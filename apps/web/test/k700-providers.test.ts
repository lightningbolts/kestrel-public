// K-700: each provider adapter parses its recorded stream into the right text, model, token counts,
// and finish reason, sends the key only in its own header (never in the address), and maps each
// recorded error to the right kind. No real provider is called (rule 14).
import { describe, expect, it } from "vitest";
import { ADAPTERS, ProviderError, type KeyProvider, type StreamEnd } from "@/lib/ai/providers";
import { readSse } from "@/lib/ai/providers/sse";
import { chunked, fakeFetch } from "./ai-fixtures";

const KEY = "sk-test-K691-0123456789";

async function run(provider: KeyProvider, f: typeof fetch, model: string) {
  const stream = ADAPTERS[provider]({ key: KEY, model, system: "S", user: "U", maxTokens: 300, temperature: 0.2, fetch: f });
  const deltas: string[] = [];
  let step = await stream.next();
  while (!step.done) {
    deltas.push(step.value);
    step = await stream.next();
  }
  return { deltas, end: step.value as StreamEnd };
}

async function kindOf(p: Promise<unknown>): Promise<string> {
  try {
    await p;
    return "no error";
  } catch (e) {
    expect(e).toBeInstanceOf(ProviderError);
    // Our message only: never the provider's body, which can echo part of the key.
    expect((e as Error).message).not.toMatch(/Incorrect|invalid x-api-key|API key not valid/);
    return (e as ProviderError).kind;
  }
}

const CASES: {
  provider: KeyProvider;
  model: string;
  end: StreamEnd;
  url: RegExp;
  keyHeader: [string, string];
  errors: [number, string, string][];
}[] = [
  {
    provider: "anthropic",
    model: "claude-haiku-5-5",
    end: { model: "claude-haiku-5-5-20261101", inputTokens: 1234, outputTokens: 12, finishReason: "end_turn" },
    url: /^https:\/\/api\.anthropic\.com\/v1\/messages$/,
    keyHeader: ["x-api-key", KEY],
    errors: [
      [401, "anthropic-error-401.json", "key_rejected"],
      [429, "anthropic-error-401.json", "provider_limited"],
      [500, "anthropic-error-401.json", "provider_error"],
    ],
  },
  {
    provider: "openai",
    model: "gpt-4.1-mini",
    end: { model: "gpt-5-mini-2025-08-07", inputTokens: 1200, outputTokens: 14, finishReason: "stop" },
    url: /^https:\/\/api\.openai\.com\/v1\/chat\/completions$/,
    keyHeader: ["authorization", `Bearer ${KEY}`],
    errors: [
      [401, "openai-error-401.json", "key_rejected"],
      [429, "openai-error-429.json", "provider_limited"],
      [503, "openai-error-429.json", "provider_error"],
    ],
  },
  {
    provider: "gemini",
    model: "gemini-3.5-flash-lite",
    end: { model: "gemini-3.5-flash-lite", inputTokens: 1100, outputTokens: 9, finishReason: "STOP" },
    url: /^https:\/\/generativelanguage\.googleapis\.com\/v1beta\/models\/gemini-3\.5-flash-lite:streamGenerateContent\?alt=sse$/,
    keyHeader: ["x-goog-api-key", KEY],
    errors: [
      [400, "gemini-error-400.json", "key_rejected"],
      [403, "gemini-error-400.json", "key_rejected"],
      [429, "gemini-error-429.json", "provider_limited"],
    ],
  },
  {
    provider: "openrouter",
    model: "meta-llama/llama-3.3-70b-instruct:free",
    end: { model: "meta-llama/llama-3.3-70b-instruct:free", inputTokens: 1300, outputTokens: 11, finishReason: "stop" },
    url: /^https:\/\/openrouter\.ai\/api\/v1\/chat\/completions$/,
    keyHeader: ["authorization", `Bearer ${KEY}`],
    errors: [
      [401, "openrouter-error-401.json", "key_rejected"],
      [402, "openrouter-error-402.json", "provider_error"],
    ],
  },
];

describe.each(CASES)("$provider adapter", (c) => {
  it("parses its recorded stream into deltas, model, tokens, and finish reason", async () => {
    const f = fakeFetch({ file: `${c.provider}-stream.sse` });
    const { deltas, end } = await run(c.provider, f, c.model);
    expect(deltas.join("")).toBe("The bill sets a $2,500 fee.");
    expect(deltas.length).toBeGreaterThanOrEqual(2);
    expect(end).toEqual(c.end);
  });

  it("sends the key only in its header, never in the address or the body", async () => {
    const f = fakeFetch({ file: `${c.provider}-stream.sse` });
    await run(c.provider, f, c.model);
    expect(f.calls).toHaveLength(1);
    const call = f.calls[0]!;
    expect(call.url).toMatch(c.url);
    expect(call.url).not.toContain(KEY);
    expect(call.headers[c.keyHeader[0]]).toBe(c.keyHeader[1]);
    expect(JSON.stringify(call.body)).not.toContain(KEY);
  });

  it.each(c.errors)("maps %i (%s) to %s", async (status, file, kind) => {
    const f = fakeFetch({ status, file });
    expect(await kindOf(run(c.provider, f, c.model))).toBe(kind);
  });
});

describe("request bodies", () => {
  it("Anthropic: versioned Messages API with the system prompt apart", async () => {
    const f = fakeFetch({ file: "anthropic-stream.sse" });
    await run("anthropic", f, "claude-haiku-5-5");
    expect(f.calls[0]!.headers["anthropic-version"]).toBe("2023-06-01");
    expect(f.calls[0]!.body).toMatchObject({ model: "claude-haiku-5-5", max_tokens: 300, system: "S", stream: true });
  });

  it("OpenAI: asks for usage in the stream, and gives a reasoning model room and no temperature", async () => {
    const f = fakeFetch({ file: "openai-stream.sse" });
    await run("openai", f, "gpt-4.1-mini");
    expect(f.calls[0]!.body).toMatchObject({ stream: true, stream_options: { include_usage: true }, max_completion_tokens: 300, temperature: 0.2 });
    await run("openai", f, "gpt-5-mini");
    expect(f.calls[1]!.body.temperature).toBeUndefined();
    expect(f.calls[1]!.body.max_completion_tokens).toBeGreaterThan(300);
  });

  it("OpenRouter: names the site in HTTP-Referer", async () => {
    const f = fakeFetch({ file: "openrouter-stream.sse" });
    await run("openrouter", f, "meta-llama/llama-3.3-70b-instruct:free");
    expect(f.calls[0]!.headers["http-referer"]).toBe("https://kestrel.joinclick.co");
    expect(f.calls[0]!.body).toMatchObject({ max_tokens: 300, stream_options: { include_usage: true } });
  });

  it("Gemini: system instruction and output cap in the body", async () => {
    const f = fakeFetch({ file: "gemini-stream.sse" });
    await run("gemini", f, "gemini-3.5-flash-lite");
    expect(f.calls[0]!.body).toMatchObject({
      systemInstruction: { parts: [{ text: "S" }] },
      generationConfig: { maxOutputTokens: 300, temperature: 0.2 },
    });
  });
});

describe("stream failures", () => {
  it("an error event in the middle of an Anthropic stream fails the call", async () => {
    const f = fakeFetch({ file: "anthropic-error-midstream.sse" });
    expect(await kindOf(run("anthropic", f, "claude-haiku-5-5"))).toBe("provider_error");
  });

  it("an aborted call is an abort, not a provider error", async () => {
    const ac = new AbortController();
    ac.abort();
    const f = (async () => {
      throw new DOMException("aborted", "AbortError");
    }) as unknown as typeof fetch;
    const stream = ADAPTERS.openai({ key: KEY, model: "m", system: "S", user: "U", maxTokens: 5, temperature: 0, fetch: f, signal: ac.signal });
    expect(await kindOf(stream.next())).toBe("aborted");
  });

  it("the event reader joins data lines and handles CRLF and split chunks", async () => {
    const events = [];
    for await (const e of readSse(chunked("event: a\r\ndata: 1\r\ndata: 2\r\n\r\n: comment\n\ndata: x", 3))) events.push(e);
    expect(events).toEqual([
      { event: "a", data: "1\n2" },
      { event: "message", data: "x" },
    ]);
  });
});
