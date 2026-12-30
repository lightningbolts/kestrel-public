// K-796: the key path's turn carries the subject into the provider's system prompt. The subject is
// optional, and without one the prompt is exactly today's.
import { describe, expect, it } from "vitest";
import type { ToolAdapter, ToolStreamArgs } from "@/lib/ai/providers/tools";
import { keyPathSystemPrompt, type AssistantSubject } from "@/lib/assistant/rules";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { kvUsage } from "@/lib/mcp/usage";
import type { SharedRead } from "@/lib/mcp/tools";
import type { AssistantToolDeps } from "@/lib/assistant/tools";
import { runTurn, type TurnRequestBody } from "@/lib/assistant/turn";

const SUBJECT: AssistantSubject = { type: "bill", id: "us/2025-2026/HR1520", title: "H.R. 1520" };

function tools(): AssistantToolDeps {
  const kv = memoryKV();
  return {
    userId: "user-1",
    tier: "advocate",
    origin: "https://kestrel.test",
    shared: (async () => {
      throw new Error("no database in this unit test");
    }) as unknown as SharedRead,
    kv,
    usage: kvUsage(kv),
    limiter: memoryMcpLimiter(),
    dbBusy: async () => false,
  };
}

/** An adapter that answers in one text step and records the system prompt it was sent. */
function recording(): ToolAdapter & { calls: ToolStreamArgs[] } {
  const calls: ToolStreamArgs[] = [];
  const adapter = ((args: ToolStreamArgs) => {
    calls.push(args);
    return (async function* () {
      return {
        outcome: { text: "It passed." },
        text: "It passed.",
        model: "stub-model",
        inputTokens: 1,
        outputTokens: 2,
        finishReason: "stop",
      };
    })();
  }) as ToolAdapter & { calls: ToolStreamArgs[] };
  adapter.calls = calls;
  return adapter;
}

async function run(input: TurnRequestBody): Promise<ToolStreamArgs[]> {
  const adapter = recording();
  const generator = runTurn(input, {
    tools: tools(),
    provider: "anthropic",
    model: "model",
    key: "sk-test",
    generationId: "gen-1",
    startedAt: Date.now(),
    adapter,
  });
  while (!(await generator.next()).done) {
    // Drain the events; this test only reads the provider's system prompt.
  }
  return adapter.calls;
}

const question = (over: Partial<TurnRequestBody> = {}): TurnRequestBody => ({
  provider: "anthropic",
  model: "model",
  messages: [{ role: "user", text: "How did H.R. 1520 vote?" }],
  ...over,
});

describe("the key path's system prompt", () => {
  it("includes the subject's one line when it is given", async () => {
    const calls = await run(question({ page: "/bills/us/2025-2026/HR1520", subject: SUBJECT }));
    expect(calls[0]!.system).toContain("The reader is looking at this bill: H.R. 1520 (us/2025-2026/HR1520).");
  });

  it("is exactly today's when the subject is removed and the page is dropped", async () => {
    const calls = await run(question({ page: null, subject: null }));
    expect(calls[0]!.system).toBe(keyPathSystemPrompt(null, null));
    expect(calls[0]!.system).not.toContain("looking at this");
  });
});
