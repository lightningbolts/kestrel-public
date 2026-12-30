import { expect, it, vi } from "vitest";
import { TOOL_ADAPTERS } from "@/lib/ai/providers/tools";
import { errorKind, runAssistantTurn } from "@/lib/assistant/client/turn";

const request = { provider: "gemini" as const, model: "test", messages: [] };
const client = { request, key: "test", checkpointId: "turn", sleep: async () => {} };
const done = 'event: done\ndata: {"answer":"done","checks":{}}\n\n';

it("reconnects the same code stage without rerunning code", async () => {
  const bodies: string[] = [];
  const events: string[] = [];
  const runCode = vi.fn(async () => 3);
  const replies = ['event: code\ndata: {"code":"1+2"}\n\nevent: resume\ndata: {"state":{}}\n\n', "event: text\ndata: {\"text\":\"old\"}\n\n", done];
  expect(await runAssistantTurn({ ...client, runCode, onEvent: e => events.push(e.type),
    fetch: async (_, init) => { bodies.push(String(init?.body)); return new Response(replies.shift()); },
  })).toEqual({ status: "done" });
  expect(runCode).toHaveBeenCalledTimes(1);
  expect(bodies[2]).toBe(bodies[1]);
  expect(events).toContain("reconnecting");
});

it("stops after two reconnects and distinguishes a dropped connection", async () => {
  const fetch = vi.fn(async () => { throw new TypeError(); });
  expect(await runAssistantTurn({ ...client, fetch })).toEqual({ status: "error", error: "interrupted" });
  expect(fetch).toHaveBeenCalledTimes(3);
});

it.each(["provider_limited", "overloaded", "refused", "key_rejected", "interrupted", "provider_error"])("keeps %s", kind => {
  expect(errorKind(kind)).toBe(kind);
});

const candidate = (finishReason: string, text = "") => ({ candidates: [{ finishReason, content: { parts: [{ text }] } }] });
function model(...responses: unknown[]) {
  const bodies: string[] = [];
  const sleep = vi.fn(async () => {});
  const stream = TOOL_ADAPTERS.gemini({ ...client, ...request, system: "rules", tools: [], temperature: 0, maxTokens: 100, sleep,
    fetch: async (_, init) => {
      bodies.push(String(init?.body));
      const value = responses.shift();
      return typeof value === "number" ? new Response("", { status: value }) : new Response("data: " + JSON.stringify(value) + "\n\n");
    },
  });
  return { bodies, sleep, async run() {
    let next = await stream.next();
    while (!next.done) next = await stream.next();
    return next.value.text;
  } };
}

it("corrects a malformed function call once", async () => {
  const bad = candidate("MALFORMED_FUNCTION_CALL");
  const m = model(bad, bad, candidate("STOP", "no"));
  await expect(m.run()).rejects.toMatchObject({ kind: "provider_error" });
  expect(m.bodies).toHaveLength(2);
  expect(m.bodies[1]).toMatch(/malformed/i);
});

it.each([429, 502, { candidates: [] }, { error: { code: 503 } }, candidate("", "partial")])("backs off for %j", async bad => {
  const m = model(bad, candidate("STOP", "ok"));
  expect(await m.run()).toBe("ok");
  expect(m.sleep).toHaveBeenCalledTimes(1);
});

it("does not retry a safety block", async () => {
  const m = model(candidate("SAFETY"));
  await expect(m.run()).rejects.toMatchObject({ detail: "refused" });
  expect(m.bodies).toHaveLength(1);
});

it("does not reconnect an explicit failure or a stopped request", async () => {
  const fetch = vi.fn(async () => new Response('event: error\ndata: {"kind":"key_rejected"}\n\n'));
  expect(await runAssistantTurn({ ...client, fetch })).toEqual({ status: "error", error: "key_rejected" });
  expect(await runAssistantTurn({ ...client, fetch, signal: AbortSignal.abort() })).toEqual({ status: "stopped" });
  expect(fetch).toHaveBeenCalledOnce();
});

it("retries a broken second model step without repeating its completed tool", async () => {
  const { runTurn } = await import("@/lib/assistant/turn");
  const { Journal } = await import("@/lib/assistant/journal");
  const journal = new Journal();
  const runTool = vi.fn(async () => ({ ok: true as const, value: { count: 1 } }));
  const replies = [
    { candidates: [{ finishReason: "STOP", content: { parts: [{ functionCall: { name: "count_bills", args: {} } }] } }] },
    candidate("", "partial"), candidate("STOP", "One bill."),
  ];
  const fetch = vi.fn(async () => new Response("data: " + JSON.stringify(replies.shift()) + "\n\n"));
  const turn = runTurn({ ...request, messages: [{ role: "user", text: "How many?" }] }, {
    ...request, key: "test", generationId: "row", startedAt: Date.now(), journal, fetch, runTool,
    tools: { userId: "test", origin: "https://kestrel.test", tier: "advocate" } as import("@/lib/assistant/tools").AssistantToolDeps,
  });
  const events = [];
  for await (const event of turn) events.push(event);
  expect(runTool).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(journal.entries.map(e => e.kind)).toEqual(["model", "tool", "model"]);
  expect(events.slice(-4).map(e => e.type)).toEqual(["text", "reset", "text", "done"]);
  expect(events.at(-1)).toMatchObject({ answer: "One bill." });
});

it.each(["openai", "openrouter", "anthropic"] as const)("recognizes %s safety stops", async provider => {
  const event = provider === "anthropic" ? { type: "message_delta", delta: { stop_reason: "refusal" } }
    : { choices: [{ finish_reason: "content_filter" }] };
  const stream = TOOL_ADAPTERS[provider]({ ...client, ...request, tools: [], system: "rules", maxTokens: 100, temperature: 0,
    fetch: async () => new Response("data: " + JSON.stringify(event) + "\n\n") });
  await expect(stream.next()).rejects.toMatchObject({ detail: "refused" });
});
