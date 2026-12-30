// K-739: a turn that uses no proposal tool streams exactly the events it streamed before this
// task. The fixture was recorded from the K-735 turn protocol; the proposal event is the only
// addition, and it is absent here.
import { readFileSync, writeFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { ToolAdapter, ToolCall, ToolStreamArgs } from "@/lib/ai/providers/tools";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { kvUsage } from "@/lib/mcp/usage";
import type { SharedRead } from "@/lib/mcp/tools";
import { runTurn, type TurnEvent, type TurnRequestBody } from "@/lib/assistant/turn";
import type { AssistantToolDeps, AssistantToolResult } from "@/lib/assistant/tools";

const ORIGIN = "https://kestrel.test";
const NOW = Date.parse("2027-03-02T12:00:00Z");

function deps(): AssistantToolDeps {
  const kv = memoryKV(() => NOW);
  return {
    userId: "user-1",
    tier: "advocate",
    origin: ORIGIN,
    shared: (async () => {
      throw new Error("no database in this unit test");
    }) as unknown as SharedRead,
    kv,
    usage: kvUsage(kv, () => NOW),
    limiter: memoryMcpLimiter(() => NOW),
    dbBusy: async () => false,
    proposals: true,
  };
}

function scripted(steps: { toolCalls?: ToolCall[]; text?: string }[]): ToolAdapter {
  return ((args: ToolStreamArgs) => {
    void args;
    const step = steps.shift();
    if (!step) throw new Error("the script ran out");
    return (async function* () {
      return {
        outcome: step.toolCalls ? { toolCalls: step.toolCalls } : { text: step.text ?? "" },
        text: step.text ?? "",
        model: "stub-model",
        inputTokens: 1,
        outputTokens: 2,
        finishReason: "stop",
      };
    })();
  }) as ToolAdapter;
}

async function events(): Promise<TurnEvent[]> {
  const question: TurnRequestBody = {
    provider: "anthropic",
    model: "model",
    messages: [{ role: "user", text: "Which bills moved?" }],
  };
  const runTool = async (name: string): Promise<AssistantToolResult> => {
    if (name !== "find_bills") return { ok: false, reason: "invalid", message: "unexpected" };
    return {
      ok: true,
      value: { rows: [{ bill_id: "b1", identifier: "HB 1" }], row_count: 1, source: `${ORIGIN}/bills`, as_of: null },
    };
  };
  const generator = runTurn(question, {
    tools: deps(),
    provider: "anthropic",
    model: "model",
    key: "sk-SENTINEL-k739",
    generationId: "gen-1",
    startedAt: NOW,
    now: () => NOW,
    adapter: scripted([
      { toolCalls: [{ id: "c1", name: "find_bills", args: {} }] },
      { text: "One bill moved." },
    ]),
    runTool,
  });
  const out: TurnEvent[] = [];
  let step = await generator.next();
  while (!step.done) {
    out.push(step.value);
    step = await generator.next();
  }
  return out;
}

const FIXTURE = new URL("./fixtures/k739-no-proposal-events.json", import.meta.url);
const RECORDING = process.env.K739_RECORD === "1";

describe("a turn with no proposal tool", () => {
  it("streams the same events as the K-735 protocol", async () => {
    const got = await events();
    if (RECORDING) {
      writeFileSync(FIXTURE, `${JSON.stringify(got, null, 2)}\n`);
    }
    const expected = JSON.parse(readFileSync(FIXTURE, "utf8")) as TurnEvent[];
    expect(got.filter((event) => event.type !== "activity")).toEqual(expected);
    expect(got.filter((event) => event.type === "activity")).toEqual([
      { type: "activity", activity: { id: "c1", label: "Searched bills", active: "Searching bills...", status: "running" } },
      { type: "activity", activity: { id: "c1", label: "Searched bills", active: "Searching bills...", status: "done", reason: undefined } },
    ]);
    expect(got.some((event) => event.type === "proposal")).toBe(false);
  });
});
