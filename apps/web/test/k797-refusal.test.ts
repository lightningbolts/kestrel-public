// K-797: a turn that ends on a tool refusal with no answer says what to try next instead of silence.
import { describe, expect, it, vi } from "vitest";
import type { ToolAdapter, ToolCall, ToolOutcome, ToolStreamArgs } from "@/lib/ai/providers/tools";
import type { AssistantToolDeps, AssistantToolResult } from "@/lib/assistant/tools";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { kvUsage } from "@/lib/mcp/usage";
import type { SharedRead } from "@/lib/mcp/tools";
import { NEXT_STEP_COPY } from "@/lib/assistant/client/copy";
import { runTurn, type TurnEvent, type TurnRequestBody } from "@/lib/assistant/turn";
import {
  ON_DEVICE_MAX_STEPS,
  runOnDeviceTurn,
  type LanguageModelApi,
  type LanguageModelSession,
  type OnDeviceTool,
} from "@/lib/assistant/onDevice";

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

type Script = { outcome: ToolOutcome; text?: string };

function scripted(script: Script[]): ToolAdapter & { calls: ToolStreamArgs[] } {
  const calls: ToolStreamArgs[] = [];
  const adapter = ((args: ToolStreamArgs) => {
    calls.push(args);
    const step = script.shift();
    if (!step) throw new Error("the script ran out");
    return (async function* () {
      return {
        outcome: step.outcome,
        text: step.text ?? ("text" in step.outcome ? step.outcome.text : ""),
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

const call = (id: string, name: string, args: Record<string, unknown> = {}): ToolCall => ({ id, name, args });

const keyQuestion: TurnRequestBody = {
  provider: "anthropic",
  model: "model",
  messages: [{ role: "user", text: "What happened?" }],
};

describe("a refusal is never a dead end", () => {
  it("ends the key-path turn with the next-step message when no answer follows", async () => {
    // The tool refuses here, in the test. The real one looked "HB 1960" up in the database the test
    // files share, and found it whenever another file had added bills with that number.
    const adapter = scripted([
      { outcome: { toolCalls: [call("c1", "get_bill", { bill_id: "HB 1960" })] } },
      { outcome: { text: "" }, text: "" },
    ]);
    const run = vi.fn(
      async (): Promise<AssistantToolResult> => ({ ok: false, reason: "error", message: 'Kestrel found nothing matching "HB 1960".' }),
    );
    const events: TurnEvent[] = [];
    const generator = runTurn(keyQuestion, {
      tools: tools(),
      provider: "anthropic",
      model: "model",
      key: "sk-test",
      generationId: "gen-1",
      startedAt: Date.now(),
      adapter,
      runTool: run,
    });
    let step = await generator.next();
    while (!step.done) {
      events.push(step.value);
      step = await generator.next();
    }

    expect(run).toHaveBeenCalledTimes(1);
    expect(events.at(-1)).toMatchObject({ type: "done", answer: NEXT_STEP_COPY });
    expect(NEXT_STEP_COPY).toContain("Try the bill number with its state");
  });

  it("ends the on-device turn before the step limit when a failed call repeats", async () => {
    const TOOLS: OnDeviceTool[] = [
      { name: "get_bill", description: "Read one bill.", inputSchema: { type: "object", properties: { bill_id: { type: "string" } } } },
    ];
    const replies = Array.from({ length: ON_DEVICE_MAX_STEPS }, () =>
      JSON.stringify({ tool: "get_bill", args: { bill_id: "HB 1960" } }),
    );
    const model: LanguageModelApi = {
      availability: async () => "available",
      create: async () => {
        const session: LanguageModelSession = {
          prompt: async () => {
            const reply = replies.shift();
            if (reply === undefined) throw new Error("the script ran out");
            return reply;
          },
          destroy: () => undefined,
        };
        return session;
      },
    };
    const fetcher = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      if (body.start === true) return Response.json({ turn: "t1", tools: TOOLS });
      return Response.json({ isError: true, message: "bill_id must be the id a Kestrel tool returned." });
    }) as typeof fetch;

    const result = await runOnDeviceTurn(
      { question: "What happened?" },
      { languageModel: model, fetch: fetcher, origin: "https://kestrel.test" },
    );

    expect(result.status).toBe("done");
    expect(result.answer).toContain("bill_id must be the id a Kestrel tool returned");
    expect(replies).toHaveLength(ON_DEVICE_MAX_STEPS - 3);
  });
});
