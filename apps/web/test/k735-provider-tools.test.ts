// K-735: the provider tool-use adapters. Each of the four wire formats answers a two-tool turn,
// with the arguments joined across streamed chunks, and streams text where the provider streams.
// The key goes only in the provider's own header, never in the URL or the body.
import { describe, expect, it, vi } from "vitest";
import { ANTHROPIC_TOOLS_URL, anthropicMessages } from "@/lib/ai/providers/tools/anthropic";
import { OPENAI_TOOLS_URL, OPENROUTER_TOOLS_URL } from "@/lib/ai/providers/tools/openai";
import { GEMINI_BASE } from "@/lib/ai/providers/gemini";
import { geminiContents } from "@/lib/ai/providers/tools/gemini";
import { TOOL_ADAPTERS, type ToolDef, type ToolStreamArgs, type ToolStreamEnd } from "@/lib/ai/providers/tools";
import { fakeFetch } from "./ai-fixtures";

const SENTINEL = "sk-SENTINEL-provider-tools-do-not-log";
const TOOLS: ToolDef[] = [
  {
    name: "find_bills",
    description: "Find bills.",
    inputSchema: { type: "object", properties: { states: { type: "array", items: { type: "string" } } }, required: ["states"] },
  },
  { name: "count_bills", description: "Count bills.", inputSchema: { type: "object", properties: { group_by: { type: "string" } }, required: [] } },
];

type Call = { url: string; headers: Record<string, string>; body: Record<string, unknown> };

/** A fetch that answers every call with one recorded event stream. */
function streamFetch(events: string[]): typeof fetch & { calls: Call[] } {
  const calls: Call[] = [];
  const f = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const headers: Record<string, string> = {};
    new Headers(init?.headers).forEach((value, key) => (headers[key] = value));
    calls.push({ url: String(input), headers, body: JSON.parse(String(init?.body ?? "{}")) });
    const text = events.map((event) => (event === "[DONE]" ? "data: [DONE]\n\n" : `data: ${event}\n\n`)).join("");
    const stream = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(new TextEncoder().encode(text));
        c.close();
      },
    });
    return new Response(stream, { status: 200, headers: { "content-type": "text/event-stream" } });
  }) as typeof fetch & { calls: Call[] };
  f.calls = calls;
  return f;
}

function anthropicEvents(): string[] {
  return [
    JSON.stringify({ type: "message_start", message: { model: "claude-tools", usage: { input_tokens: 11 } } }),
    JSON.stringify({ type: "content_block_start", index: 0, content_block: { type: "tool_use", id: "toolu_1", name: "find_bills" } }),
    JSON.stringify({ type: "content_block_delta", index: 0, delta: { type: "input_json_delta", partial_json: '{"states":' } }),
    JSON.stringify({ type: "content_block_delta", index: 0, delta: { type: "input_json_delta", partial_json: '["wa"]}' } }),
    JSON.stringify({ type: "content_block_stop", index: 0 }),
    JSON.stringify({ type: "content_block_start", index: 1, content_block: { type: "tool_use", id: "toolu_2", name: "count_bills" } }),
    JSON.stringify({ type: "content_block_delta", index: 1, delta: { type: "input_json_delta", partial_json: '{"group_by":"state"}' } }),
    JSON.stringify({ type: "content_block_stop", index: 1 }),
    JSON.stringify({ type: "message_delta", delta: { stop_reason: "tool_use" }, usage: { output_tokens: 22 } }),
  ];
}

function openaiEvents(): string[] {
  return [
    JSON.stringify({ model: "gpt-tools", choices: [{ delta: { tool_calls: [{ index: 0, id: "call_1", function: { name: "find_bills", arguments: '{"states":' } }] } }] }),
    JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, function: { arguments: '["wa"]}' } }] } }] }),
    JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 1, id: "call_2", function: { name: "count_bills", arguments: '{"group_by":"state"}' } }] } }] }),
    JSON.stringify({ choices: [{ delta: {}, finish_reason: "tool_calls" }] }),
    JSON.stringify({ choices: [], usage: { prompt_tokens: 12, completion_tokens: 34 } }),
    "[DONE]",
  ];
}

function geminiEvents(signature?: string): string[] {
  return [
    JSON.stringify({
      modelVersion: "gemini-tools",
      candidates: [
        {
          content: {
            parts: [
              { functionCall: { name: "find_bills", args: { states: ["wa"] } }, ...(signature ? { thoughtSignature: signature } : {}) },
              { functionCall: { name: "count_bills", args: { group_by: "state" } }, ...(signature ? { thoughtSignature: signature } : {}) },
            ],
          },
          finishReason: "STOP",
        },
      ],
      usageMetadata: { promptTokenCount: 13, candidatesTokenCount: 35 },
    }),
  ];
}

async function run(provider: "anthropic" | "openai" | "openrouter" | "gemini", f: typeof fetch): Promise<{ text: string; end: ToolStreamEnd }> {
  const args: ToolStreamArgs = {
    key: SENTINEL,
    model: "model-x",
    system: "system",
    messages: [{ role: "user", text: "Which bills?" }],
    tools: TOOLS,
    maxTokens: 100,
    temperature: 0,
    fetch: f,
  };
  const stream = TOOL_ADAPTERS[provider](args);
  let text = "";
  let step = await stream.next();
  while (!step.done) {
    text += step.value;
    step = await stream.next();
  }
  return { text, end: step.value };
}

describe("provider tool use", () => {
  it("reads Anthropic's two tool calls and joins their arguments", async () => {
    const f = streamFetch(anthropicEvents());
    const { end } = await run("anthropic", f);
    expect(end.outcome).toEqual({
      toolCalls: [
        { id: "toolu_1", name: "find_bills", args: { states: ["wa"] } },
        { id: "toolu_2", name: "count_bills", args: { group_by: "state" } },
      ],
    });
    expect(end.model).toBe("claude-tools");
    expect(end.inputTokens).toBe(11);
    expect(end.outputTokens).toBe(22);
    expect(f.calls[0]!.url).toBe(ANTHROPIC_TOOLS_URL);
    expect(f.calls[0]!.headers["x-api-key"]).toBe(SENTINEL);
    expect(JSON.stringify(f.calls[0]!.body)).not.toContain(SENTINEL);
    expect(JSON.stringify(f.calls[0]!.body)).toContain("input_schema");
  });

  it("reads OpenAI's two function calls across chunks", async () => {
    const f = streamFetch(openaiEvents());
    const { end } = await run("openai", f);
    expect(end.outcome).toEqual({
      toolCalls: [
        { id: "call_1", name: "find_bills", args: { states: ["wa"] } },
        { id: "call_2", name: "count_bills", args: { group_by: "state" } },
      ],
    });
    expect(f.calls[0]!.url).toBe(OPENAI_TOOLS_URL);
    expect(f.calls[0]!.headers.authorization).toBe(`Bearer ${SENTINEL}`);
    expect(JSON.stringify(f.calls[0]!.body)).toContain('"type":"function"');
  });

  it("reads OpenRouter's function calls in the same format", async () => {
    const f = streamFetch(openaiEvents());
    const { end } = await run("openrouter", f);
    expect(end.outcome).toMatchObject({ toolCalls: [{ name: "find_bills" }, { name: "count_bills" }] });
    expect(f.calls[0]!.url).toBe(OPENROUTER_TOOLS_URL);
    expect(f.calls[0]!.headers["http-referer"]).toBe("https://kestrel.joinclick.co");
  });

  it("reads Gemini's two function declarations and calls", async () => {
    const f = streamFetch(geminiEvents());
    const { end } = await run("gemini", f);
    expect(end.outcome).toMatchObject({
      toolCalls: [
        { name: "find_bills", args: { states: ["wa"] } },
        { name: "count_bills", args: { group_by: "state" } },
      ],
    });
    if (!("toolCalls" in end.outcome)) throw new Error("no calls");
    // A fresh id per call, so calls from one step never collide with another step's.
    expect(new Set(end.outcome.toolCalls.map((c) => c.id)).size).toBe(2);
    expect(f.calls[0]!.url.startsWith(GEMINI_BASE)).toBe(true);
    expect(f.calls[0]!.url).not.toContain(SENTINEL);
    expect(f.calls[0]!.headers["x-goog-api-key"]).toBe(SENTINEL);
    expect(JSON.stringify(f.calls[0]!.body)).toContain("functionDeclarations");
  });

  it("sends Gemini's thoughtSignature back on the next request", async () => {
    const f = streamFetch(geminiEvents("sig-abc"));
    const { end } = await run("gemini", f);
    if (!("toolCalls" in end.outcome)) throw new Error("no calls");
    expect(end.outcome.toolCalls[0]).toMatchObject({ providerMeta: { thoughtSignature: "sig-abc" } });

    const next = geminiContents("system", [
      { role: "user", text: "Which bills?" },
      { role: "assistant", text: "", toolCalls: end.outcome.toolCalls },
      { role: "tool", callId: end.outcome.toolCalls[0]!.id, name: "find_bills", content: "rows" },
      { role: "tool", callId: end.outcome.toolCalls[1]!.id, name: "count_bills", content: "counts" },
    ]);
    const model = next.contents.find((c) => c.role === "model")!;
    expect(model.parts[0]).toMatchObject({ functionCall: { name: "find_bills" }, thoughtSignature: "sig-abc" });
    expect(model.parts[1]).toMatchObject({ functionCall: { name: "count_bills" }, thoughtSignature: "sig-abc" });
    // One user content holds both function responses, as Gemini expects for one model turn.
    const results = next.contents.filter((c) => c.role === "user" && c.parts.some((p) => "functionResponse" in p));
    expect(results).toHaveLength(1);
    expect(results[0]!.parts).toHaveLength(2);
  });

  it("does not double an OpenAI tool name repeated in each chunk", async () => {
    const f = streamFetch([
      JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, id: "call_1", function: { name: "find_bills", arguments: "{" } }] } }] }),
      JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, function: { name: "find_bills", arguments: "}" } }] } }] }),
      "[DONE]",
    ]);
    const { end } = await run("openai", f);
    expect(end.outcome).toMatchObject({ toolCalls: [{ name: "find_bills" }] });
  });

  it("keeps a plain user turn before an Anthropic tool result", async () => {
    const messages = anthropicMessages([
      { role: "assistant", text: "", toolCalls: [{ id: "c1", name: "find_bills", args: {} }] },
      { role: "user", text: "And this?" },
      { role: "tool", callId: "c1", name: "find_bills", content: "rows" },
    ]);
    expect(messages).toHaveLength(3);
    expect(messages[1]).toEqual({ role: "user", content: [{ type: "text", text: "And this?" }] });
    expect(messages[2]).toEqual({ role: "user", content: [{ type: "tool_result", tool_use_id: "c1", content: "rows" }] });
  });

  it("streams the text answer when a provider writes instead of calling a tool", async () => {
    const f = fakeFetch({ file: "openai-stream.sse" });
    const args: ToolStreamArgs = {
      key: SENTINEL,
      model: "gpt-5",
      system: "system",
      messages: [{ role: "user", text: "Summarize" }],
      tools: TOOLS,
      maxTokens: 100,
      temperature: 0,
      fetch: f,
    };
    const stream = TOOL_ADAPTERS.openai(args);
    let text = "";
    let step = await stream.next();
    const pieces: string[] = [];
    while (!step.done) {
      pieces.push(step.value);
      text += step.value;
      step = await stream.next();
    }
    expect(pieces.length).toBeGreaterThan(1);
    expect(text.length).toBeGreaterThan(0);
    expect(step.value.outcome).toEqual({ text });
  });

  it("never logs or puts the key in a failed call's error", async () => {
    const lines: string[] = [];
    const spies = (["log", "error", "warn", "info", "debug"] as const).map((method) =>
      vi.spyOn(console, method).mockImplementation((...args: unknown[]) => {
        lines.push(args.map(String).join(" "));
      }),
    );
    try {
      const f = (async () => new Response(JSON.stringify({ error: { message: `bad key ${SENTINEL}` } }), { status: 401 })) as typeof fetch;
      await expect(run("openai", f)).rejects.toMatchObject({ kind: "key_rejected" });
      expect(lines.join("\n")).not.toContain(SENTINEL);
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });
});
