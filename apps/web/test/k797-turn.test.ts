// K-797: the key-path turn seeds the page subject's UUID into the first read, and a refusal sends
// the model back to search rather than ending the turn.
import { describe, expect, it, vi } from "vitest";
import type { ToolAdapter, ToolCall, ToolMessage, ToolOutcome, ToolStreamArgs } from "@/lib/ai/providers/tools";
import type { AssistantSubject } from "@/lib/assistant/rules";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { kvUsage } from "@/lib/mcp/usage";
import type { SharedRead } from "@/lib/mcp/tools";
import type { AssistantToolDeps, AssistantToolResult } from "@/lib/assistant/tools";
import { runReadTool } from "@/lib/assistant/tools";
import { runTurn, type TurnRequestBody, type TurnResult } from "@/lib/assistant/turn";

const UUID = "11111111-1111-4111-8111-111111111111";
const SUBJECT: AssistantSubject = { type: "bill", id: "wa/2025-26/HB-1960", title: "HB 1960" };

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

/** A provider adapter that answers each call from a list, recording what the loop sent it. */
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

async function collect(
  input: TurnRequestBody,
  adapter: ToolAdapter,
  runTool: (name: string, args: Record<string, unknown>, deps: AssistantToolDeps) => Promise<AssistantToolResult>,
): Promise<{ result: TurnResult; adapter: ToolAdapter & { calls: ToolStreamArgs[] } }> {
  const generator = runTurn(input, {
    tools: tools(),
    provider: "anthropic",
    model: "model",
    key: "sk-test",
    generationId: "gen-1",
    startedAt: Date.now(),
    adapter,
    runTool,
  });
  let step = await generator.next();
  while (!step.done) step = await generator.next();
  return { result: step.value, adapter: adapter as ToolAdapter & { calls: ToolStreamArgs[] } };
}

const question = (over: Partial<TurnRequestBody> = {}): TurnRequestBody => ({
  provider: "anthropic",
  model: "model",
  messages: [{ role: "user", text: "What happened to HB 1960?" }],
  ...over,
});

describe("bill vote questions", () => {
  it("replaces a premature missing-data answer with reads of the context bill and vote", async () => {
    const adapter = scripted([
      { outcome: { text: "The text does not specify who voted against it." } },
      { outcome: { text: "Lee voted Nay." } },
    ]);
    const run = vi.fn<Parameters<typeof collect>[2]>()
      .mockResolvedValueOnce({ ok: true, value: { roll_calls: [{ vote_id: UUID }] } })
      .mockResolvedValueOnce({ ok: true, value: { members: [{ name: "Lee", position: "Nay" }] } });
    const { result } = await collect(question({
      subject: { ...SUBJECT, id: UUID },
      messages: [{ role: "user", text: "Who voted against it?" }],
    }), adapter, run);
    expect(run.mock.calls.map(([name]) => name)).toEqual(["get_bill", "get_vote"]);
    expect(result.answer).toBe("Lee voted Nay.");
  });

  it("uses the named bill instead of reading bill text or the page bill", async () => {
    const named = "22222222-2222-4222-8222-222222222222";
    const adapter = scripted([
      { outcome: { toolCalls: [call("bill", "get_bill_text", { bill_id: named })] } },
      { outcome: { text: "Lee voted Nay." } },
    ]);
    const run = vi.fn<Parameters<typeof collect>[2]>()
      .mockResolvedValueOnce({ ok: true, value: { roll_calls: [{ vote_id: UUID }] } })
      .mockResolvedValueOnce({ ok: true, value: { members: [{ name: "Lee", position: "Nay" }] } });
    await collect(question({
      subject: { ...SUBJECT, id: UUID },
      messages: [{ role: "user", text: "Who voted against HB 2000?" }],
    }), adapter, run);
    expect(run.mock.calls.map(([name, args]) => [name, args])).toEqual([
      ["get_bill", { bill_id: named }], ["get_vote", { vote_id: UUID }],
    ]);
  });

  it.each(["Who voted against it?", "Who supported HB 1960?", "How did members vote?"])("%s", async (text) => {
    const ids = ["22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"];
    const adapter = scripted([
      { outcome: { toolCalls: [call("bill", "get_bill", { bill_id: UUID })] } },
      { outcome: { text: "The Nay votes included Lee." } },
    ]);
    const run = vi.fn(async (name: string, args: Record<string, unknown>): Promise<AssistantToolResult> => ({
      ok: true,
      value: name === "get_bill"
        ? { identifier: "HB 1960", title: "Housing", url: "https://kestrel.test/bills/wa/2025-2026/hb-1960",
            roll_calls: ids.map((vote_id, i) => ({ vote_id, chamber: i ? "Senate" : "House" })) }
        : { ...args, members: [{ name: "Lee", position: "Nay" }] },
    }));
    const { result } = await collect(question({ subject: { ...SUBJECT, id: UUID }, messages: [{ role: "user", text }] }), adapter, run);
    expect(result.checks?.links.labels?.["https://kestrel.test/bills/wa/2025-2026/hb-1960"]).toBe("HB 1960 — Housing");
    expect(run.mock.calls.map(([name, args]) => [name, args])).toEqual([
      ["get_bill", { bill_id: UUID }],
      ...ids.map((vote_id) => ["get_vote", { vote_id }]),
    ]);
    expect(adapter.calls[0]!.system).toContain("get_vote");
    expect(adapter.calls[1]!.messages.filter((m) => m.role === "tool" && m.content.includes("Lee"))).toHaveLength(2);
  });
});

describe("the key path's first read", () => {
  it("runs get_bill with the subject's UUID when the model names the page", async () => {
    const adapter = scripted([
      { outcome: { toolCalls: [call("c1", "get_bill", { bill_id: "HB 1960" })] } },
      { outcome: { text: "HB 1960 moved." }, text: "HB 1960 moved." },
    ]);
    const run = vi.fn<Parameters<typeof collect>[2]>().mockResolvedValue({
      ok: true,
      value: { identifier: "HB 1960" },
    });
    await collect(question({ subject: { ...SUBJECT, id: UUID } }), adapter, run);

    expect(run).toHaveBeenCalledTimes(1);
    expect(run.mock.calls[0]![0]).toBe("get_bill");
    expect(run.mock.calls[0]![1]).toEqual({ bill_id: UUID });
    expect(adapter.calls[0]!.system).toContain("Pass this id to the matching tool (bill_id)");
  });

  it("turns a refusal into a search and a second read, then the answer", async () => {
    const adapter = scripted([
      // A number no bill has, so the handle lookup (K-803) finds nothing whatever other tests stored.
      { outcome: { toolCalls: [call("c1", "get_bill", { bill_id: "ZZ 424242" })] } },
      { outcome: { toolCalls: [call("c2", "search_bills", { query: "HB 1960", state: "wa" })] } },
      { outcome: { toolCalls: [call("c3", "get_bill", { bill_id: UUID })] } },
      { outcome: { text: "HB 1960 moved." }, text: "HB 1960 moved." },
    ]);
    const run = async (name: string, args: Record<string, unknown>, deps: AssistantToolDeps): Promise<AssistantToolResult> => {
      if (name === "get_bill" && typeof args.bill_id === "string" && !/^[0-9a-f-]{36}$/i.test(args.bill_id)) {
        return runReadTool(name, args, deps);
      }
      if (name === "search_bills") return { ok: true, value: { bills: [{ bill_id: UUID, identifier: "HB 1960" }] } };
      return { ok: true, value: { identifier: "HB 1960" } };
    };
    await collect(question({ page: null, subject: null }), adapter, run);

    // The refusal reaches the model as the first tool result and says which search to call.
    const firstResults = adapter.calls[1]!.messages.filter(
      (m): m is Extract<ToolMessage, { role: "tool" }> => m.role === "tool",
    );
    expect(firstResults[0]!.content).toContain("search_bills");
    expect(firstResults[0]!.content).toContain("must be the id a Kestrel tool returned");
    // Then the loop took another step, searched, read the returned id, and answered.
    expect(adapter.calls).toHaveLength(4);
    const secondResults = adapter.calls[3]!.messages.filter(
      (m): m is Extract<ToolMessage, { role: "tool" }> => m.role === "tool",
    );
    expect(secondResults).toHaveLength(3);
  });
});

describe("failed tool circuit breaker", () => {
  // K-844: a keyed turn stops calling tools after four failures in a row, or on the second
  // repeat of a call that already failed (the on-device loop keeps two and one).
  const other = (n: number) => `${n}2222222-2222-4222-8222-222222222222`;
  it.each([true, false])("ends with an answer after repeated=%s failures", async (repeat) => {
    const adapter = scripted([
      { outcome: { toolCalls: [call("one", "get_bill_text", { bill_id: UUID })] } },
      ...(repeat
        ? [UUID, UUID].map((id, i) => ({ outcome: { toolCalls: [call(`again${i}`, "get_bill_text", { bill_id: id })] } }))
        : [1, 2, 3].map((n) => ({ outcome: { toolCalls: [call(`other${n}`, "get_bill_text", { bill_id: other(n) })] } }))),
      { outcome: { text: "I could read the bill summary." } },
    ]);
    const run = vi.fn<Parameters<typeof collect>[2]>().mockResolvedValue({ ok: false, reason: "error", message: "No text is stored for this bill yet." });
    const { result } = await collect(question(), adapter, run);
    expect(run).toHaveBeenCalledTimes(repeat ? 1 : 4);
    expect(result.status).toBe("done");
    expect(result.answer).toContain("I could read the bill summary.");
    expect(result.answer).toContain("No text is stored");
    expect(adapter.calls.at(-1)?.tools).toEqual([]);
    if (repeat) expect(adapter.calls.at(-1)?.messages.at(-1)).toMatchObject({
      content: "This call already failed: No text is stored for this bill yet. Do not repeat it; answer with what you have or try a different tool.",
    });
  });
});

describe("K-800 page roll calls", () => {
  const input = question({ subject: { ...SUBJECT, id: UUID }, messages: [{ role: "user", text: "Who voted against this bill?" }] });
  const lookup = { outcome: { toolCalls: [call("votes", "get_vote", { bill_id: UUID })] } };
  it.each([false, true])("names Nay voters, recovering from an invented id=%s", async (recover) => {
    const adapter = scripted([
      ...(recover ? [
        { outcome: { toolCalls: [call("bad", "get_vote", { vote_id: "1960" })] } },
        { outcome: { text: "I cannot determine that." } },
      ] : []),
      lookup, { outcome: { text: "Lee voted Nay." } },
    ]);
    const run = vi.fn<Parameters<typeof collect>[2]>();
    if (recover) run.mockResolvedValueOnce({ ok: false, reason: "error", message: "Call get_vote with bill_id." });
    run.mockResolvedValue({ ok: true, value: { roll_calls: [{ Nay: ["Lee"] }] } });
    const { result } = await collect(input, adapter, run);
    expect(adapter.calls[0]?.system).toContain("bill_id=" + UUID);
    expect(run.mock.calls.at(-1)?.slice(0, 2)).toEqual(["get_vote", { bill_id: UUID }]);
    expect(JSON.stringify(adapter.calls.at(-1)?.messages)).toContain("Lee");
    if (recover) expect(JSON.stringify(adapter.calls)).toContain("Follow the tool's instruction, then answer.");
    expect(result.answer).toBe("Lee voted Nay.");
  });

  it("states an empty record plainly", async () => {
    const { result } = await collect(input, scripted([lookup, { outcome: { text: "I cannot determine." } }]),
      async () => ({ ok: true, value: { identifier: "HB 1960", roll_calls: [] } }));
    expect(result.answer).toBe("No recorded roll call for HB 1960 in Kestrel yet");
  });
});

it.each([false, true])("reads a bill's votes in one batch of totals and one of casts, include_aye=%s", async (include_aye) => {
  const { TOOL_BY_NAME } = await import("@/lib/mcp/tools");
  const { toolDefsFor } = await import("@/lib/assistant/tools");
  const bill = vi.spyOn(TOOL_BY_NAME.get("get_bill")!, "run").mockResolvedValue({
    source: "/bill", short_title: "Renewable energy", as_of: null, identifier: "HB 1960", bill_id: UUID,
    roll_calls: [{ vote_id: "s", chamber: "Senate", voted_on: "2026-03-15", motion: "Final passage", counts: { Aye: 1, Nay: 1 } }, { vote_id: "h", chamber: "House" }],
  });
  // K-1180: the totals by party come first, for every roll call at once, then the names.
  const query = vi.fn().mockResolvedValueOnce({ rows: [
    { vote_id: "s", party: null, position: "nay", n: 1 }, { vote_id: "s", party: null, position: "aye", n: 1 }, { vote_id: "h", party: null, position: "nay", n: 1 },
  ] }).mockResolvedValueOnce({ rows: [
    { vote_id: "s", name: "Lee", position: "nay" }, { vote_id: "h", name: "Kim", position: "nay" },
    ...(include_aye ? [{ vote_id: "s", name: "Smith", position: "aye" }] : []),
  ] });
  try {
    const result = await runReadTool("get_vote", { bill_id: UUID, include_aye }, {
      ...tools(), tier: "public", shared: (_, read) => read({ query } as unknown as Parameters<typeof read>[0]),
    });
    expect(result).toMatchObject({ ok: true, value: { title: "Renewable energy", roll_calls: [
      { chamber: "Senate", label: "Senate final passage, Mar 15, 2026: 1 Aye, 1 Nay", source: "https://kestrel.test/votes/s", Nay: ["Lee"], counts: { Aye: 1, Nay: 1 } },
      { chamber: "House", Nay: ["Kim"] },
    ] } });
    expect(JSON.stringify(result).includes("Smith")).toBe(include_aye);
    expect(query).toHaveBeenCalledTimes(2);
    expect(query).toHaveBeenNthCalledWith(1, expect.stringContaining("group by"), [["s", "h"]]);
    expect(query).toHaveBeenNthCalledWith(2, expect.stringContaining("vote_id = any"), [["s", "h"], include_aye, [], []]);
    for (const device of [false, true]) {
      expect(toolDefsFor("public", device).find(t => t.name === "get_vote")?.inputSchema.properties).toHaveProperty("bill_id");
    }
  } finally {
    bill.mockRestore();
  }
});

it("groups HB 1960 Nay voters by roll call on the key path", async () => {
  const { billVotes, checkGroups } = await import("./k801-fixture");
  const adapter = scripted([{ outcome: { toolCalls: [call("votes", "get_vote", { bill_id: UUID })] } }]);
  const { result } = await collect(question({ subject: { ...SUBJECT, id: UUID },
    messages: [{ role: "user", text: "Who voted against this bill?" }] }), adapter,
    async () => ({ ok: true, value: billVotes }));
  expect(adapter.calls[0]?.system).toContain("newest first");
  checkGroups(result.answer!, result.checks!);
});
