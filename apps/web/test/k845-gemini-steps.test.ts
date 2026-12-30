// K-845: on a Gemini key, 11 of 25 harness turns failed with "The model provider failed to
// answer", some on the first step and some after five to nine tool steps.
import { afterEach, describe, expect, it, vi } from "vitest";
import { TOOL_ADAPTERS, type ToolStreamArgs, type ToolStreamEnd } from "@/lib/ai/providers/tools";
import { geminiContents } from "@/lib/ai/providers/tools/gemini";
import { ProviderError } from "@/lib/ai/providers/types";

const KEY = "AIza-SENTINEL-do-not-log";
const sse = (...chunks: unknown[]) => chunks.map((c) => `data: ${JSON.stringify(c)}\n\n`).join("");

function fetchSeq(responses: (() => Response)[]) {
  const bodies: string[] = [];
  const f = (async (_url: RequestInfo | URL, init?: RequestInit) => {
    bodies.push(String(init?.body ?? ""));
    const next = responses.shift();
    if (!next) throw new Error("no more responses");
    return next();
  }) as typeof fetch;
  return Object.assign(f, { bodies });
}
const ok = (body: string) => () => new Response(body, { headers: { "content-type": "text/event-stream" } });
const fail = (status: number, message: string) => () => Response.json([{ error: { code: status, status: "UNAVAILABLE", message } }], { status });

async function run(f: typeof fetch, sleep = vi.fn(async () => {})) {
  const args: ToolStreamArgs = {
    key: KEY, model: "gemini-test", system: "s", messages: [{ role: "user", text: "Who is Chris Corry?" }],
    tools: [{ name: "get_person", description: "A person.", inputSchema: { type: "object", properties: {} } }],
    maxTokens: 100, temperature: 0, fetch: f, sleep,
  };
  const stream = TOOL_ADAPTERS.gemini(args);
  let step = await stream.next();
  while (!step.done) step = await stream.next();
  return { end: step.value as ToolStreamEnd, sleep };
}

afterEach(() => vi.restoreAllMocks());

describe("a busy Gemini model", () => {
  it("is tried again after a 503 and answers", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const f = fetchSeq([fail(503, "The model is overloaded."), ok(sse({ candidates: [{ content: { parts: [{ text: "Hi." }] }, finishReason: "STOP" }] }))]);
    const { end, sleep } = await run(f);
    expect(end.outcome).toEqual({ text: "Hi." });
    expect(sleep).toHaveBeenCalledTimes(1);
    expect(warn).toHaveBeenCalledWith("provider call failed", expect.objectContaining({ status: 503, message: "UNAVAILABLE: The model is overloaded." }));
    expect(JSON.stringify(warn.mock.calls)).not.toContain(KEY);
    expect(JSON.stringify(warn.mock.calls)).not.toContain("Chris Corry");
  });

  it("gives up after two retries", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    const f = fetchSeq([fail(503, "busy"), fail(503, "busy"), fail(503, "busy")]);
    await expect(run(f)).rejects.toBeInstanceOf(ProviderError);
    expect(f.bodies).toHaveLength(3);
  });

  it("does not retry a refused request, and logs Google's reason", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const f = fetchSeq([fail(400, "Function call is missing a thought_signature.")]);
    await expect(run(f)).rejects.toMatchObject({ kind: "provider_error" });
    expect(f.bodies).toHaveLength(1);
    expect(warn.mock.calls[0]![1]).toMatchObject({ host: "generativelanguage.googleapis.com", status: 400 });
  });
});

describe("thought signatures", () => {
  it("keeps a signature streamed on a part of its own for the step's first call", async () => {
    const f = fetchSeq([ok(sse(
      { candidates: [{ content: { parts: [{ functionCall: { name: "get_person", args: { name: "Chris Corry" } } }] } }] },
      { candidates: [{ content: { parts: [{ text: "", thoughtSignature: "sig-loose" }] }, finishReason: "STOP" }] },
    ))]);
    const { end } = await run(f);
    if (!("toolCalls" in end.outcome)) throw new Error("no calls");
    expect(end.outcome.toolCalls[0]!.providerMeta).toEqual({ thoughtSignature: "sig-loose" });
    const wire = geminiContents("s", [{ role: "assistant", text: "", toolCalls: end.outcome.toolCalls }]);
    expect(wire.contents[0]!.parts[0]).toMatchObject({ thoughtSignature: "sig-loose" });
  });

  it("leaves a call's own signature alone", async () => {
    const f = fetchSeq([ok(sse(
      { candidates: [{ content: { parts: [{ functionCall: { name: "get_person", args: {} }, thoughtSignature: "own" }, { text: "", thoughtSignature: "other" }] } }] },
    ))]);
    const { end } = await run(f);
    if (!("toolCalls" in end.outcome)) throw new Error("no calls");
    expect(end.outcome.toolCalls[0]!.providerMeta).toEqual({ thoughtSignature: "own" });
  });
});

describe("an earlier turn with no answer", () => {
  it("is sent as a short note, never as an empty content", () => {
    const wire = geminiContents("s", [
      { role: "user", text: "Ask about Sharon Tomiko Santos" },
      { role: "assistant", text: "", toolCalls: [] },
      { role: "user", text: "What has she supported?" },
    ]);
    expect(wire.contents.every((c) => c.parts.length > 0)).toBe(true);
  });
});

describe("a provider error that repeats the key", () => {
  it("logs the message with the key masked", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const f = fetchSeq([() => Response.json({ error: { code: 400, message: `API key not valid: ${KEY}. Also sk-abcdefgh12345678 and AIza${"x".repeat(30)}.` } }, { status: 400 })]);
    await expect(run(f)).rejects.toBeInstanceOf(ProviderError);
    const logged = JSON.stringify(warn.mock.calls);
    expect(logged).not.toContain(KEY);
    expect(logged).not.toContain("sk-abcdefgh12345678");
    expect(logged).not.toContain("AIza" + "x".repeat(30));
    expect(logged).toContain("[key]");
  });
});
