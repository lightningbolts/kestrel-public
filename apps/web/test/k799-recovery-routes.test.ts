import { beforeEach, describe, expect, it, vi } from "vitest";
import { memoryKV, type KV } from "@/lib/mcp/kv";
const state = vi.hoisted(() => ({ user: "user-1" as string | null, kv: null as KV | null,
  adapter: vi.fn(), tool: vi.fn(), generation: vi.fn(), settle: vi.fn() }));
vi.mock("@/lib/auth", () => ({ currentUserId: async () => state.user }));
vi.mock("@/lib/ai/server/background", () => ({ background: async (promise: Promise<unknown>) => { await promise; return true; } }));
vi.mock("@/lib/assistant/generation", () => ({ startAssistantGeneration: state.generation, settleAssistantGeneration: state.settle }));
vi.mock("@/lib/mcp/oauth", async (original) => ({ ...await original<object>(), mcpRuntime: async () => ({ env: { MCP_USAGE: state.kv }, limiter: { allow: async () => true } }) }));
vi.mock("@/lib/assistant/tools", async (original) => ({ ...await original<object>(), assistantAccess: async () => ({ tier: "advocate", guest: false }),
  runReadTool: state.tool, runOnDeviceTool: state.tool }));
vi.mock("@/lib/ai/providers/tools", async (original) => ({ ...await original<object>(), TOOL_ADAPTERS: { anthropic: state.adapter } }));
const { POST: turn } = await import("@/app/api/assistant/turn/route");
const { POST: tool } = await import("@/app/api/assistant/tool/route");
const request = (path: string, body: unknown) => new Request("https://kestrel.test/api/assistant/" + path, {
  method: "POST", headers: { "content-type": "application/json", "x-ai-key": "sk-do-not-store-this" }, body: JSON.stringify(body),
});
const ask = { checkpointId: "reload-test", provider: "anthropic", model: "claude-haiku-5-5", messages: [{ role: "user", text: "Read HB 1960" }] };
beforeEach(() => {
  state.kv = memoryKV(); state.user = "user-1";
  state.adapter.mockReset(); state.tool.mockReset(); state.generation.mockReset(); state.settle.mockReset();
  state.generation.mockResolvedValue({ ok: true, id: "generation-1", startedAt: Date.now() });
  state.settle.mockResolvedValue(undefined);
  state.tool.mockResolvedValue({ ok: true, value: { identifier: "HB 1960" } });
});
const reply = (outcome: unknown) => (async function* () { return { outcome, text: "", model: ask.model, inputTokens: 1, outputTokens: 1, finishReason: "stop" }; })();
describe("server recovery", () => {
  it("keeps tool results and one generation when the replacement stream resumes an interrupted model call", async () => {
    state.adapter.mockImplementationOnce(() => reply({ toolCalls: [{ id: "read", name: "get_bill", args: { bill_id: "bill" } }] }))
      .mockImplementationOnce(() => { throw new Error("Disconnected"); });
    const first = await turn(request("turn", ask));
    const initial = await first.text();
    expect(initial).toContain("event: checkpoint");
    expect(initial).not.toContain("sk-do-not-store-this");
    expect(state.tool).toHaveBeenCalledTimes(1);
    state.adapter.mockImplementationOnce(() => reply({ text: "The bill was read." }));
    const resumed = await turn(request("turn", ask));
    expect(await resumed.text()).toContain("The bill was read.");
    expect(state.generation).toHaveBeenCalledTimes(1);
    expect(state.tool).toHaveBeenCalledTimes(1);
    expect(state.adapter).toHaveBeenCalledTimes(3);
    expect(state.adapter.mock.calls[2]?.[0].messages.some((message: { role: string; content?: string }) => message.role === "tool" && message.content?.includes("HB 1960"))).toBe(true);
  });
  it("rejects changed context and requires a session", async () => {
    state.adapter.mockImplementationOnce(() => reply({ text: "Done." }));
    await (await turn(request("turn", ask))).text();
    expect((await turn(request("turn", { ...ask, messages: [{ role: "user", text: "Changed" }] }))).status).toBe(400);
    state.user = null;
    expect((await turn(request("turn", ask))).status).toBe(401);
  });
  it("returns an on-device tool result without a second tool execution, including a lost response", async () => {
    const start = await (await tool(request("tool", { start: true, checkpointId: "device" }))).json();
    const repeatedStart = await (await tool(request("tool", { start: true, checkpointId: "device" }))).json();
    expect(repeatedStart.turn).toBe(start.turn);
    const body = { turn: start.turn, callId: "step-1", name: "get_bill", args: { bill_id: "bill" } };
    const first = await tool(request("tool", body));
    const again = await tool(request("tool", body));
    expect(await again.json()).toEqual(await first.json());
    expect(state.tool).toHaveBeenCalledTimes(1);
    expect((await tool(request("tool", { ...body, args: { bill_id: "different" } }))).status).toBe(400);
    state.user = "user-2";
    expect((await tool(request("tool", body))).status).toBe(400);
    expect(state.tool).toHaveBeenCalledTimes(1);
  });
});
