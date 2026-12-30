import { afterEach, expect, it, vi } from "vitest";
import { memoryKV } from "@/lib/mcp/kv";
import { POST } from "@/app/api/assistant/turn/route";
import { settleAssistantGeneration, startAssistantGeneration } from "@/lib/assistant/generation";

vi.mock("@/lib/auth", () => ({ currentUserId: async () => "reader" }));
vi.mock("@/lib/ai/server/background", () => ({ background: async (work: Promise<unknown>) => work }));
vi.mock("@/lib/assistant/generation", () => ({
  startAssistantGeneration: vi.fn(async () => ({ ok: true, id: "row", startedAt: Date.now() })),
  settleAssistantGeneration: vi.fn(async () => {}),
}));
vi.mock("@/lib/assistant/tools", async orig => ({
  ...await orig<object>(), assistantAccess: async () => ({ tier: "advocate", guest: false }),
}));
vi.mock("@/lib/mcp/oauth", async orig => ({
  ...await orig<object>(), mcpRuntime: async () => ({ env: { MCP_USAGE: kv } }),
}));
const kv = memoryKV();
const request = (checkpointId: string, reconnect = false) => new Request("https://kestrel.test/api/assistant/turn", {
  method: "POST", headers: { "x-ai-key": "test-only", ...(reconnect ? { "x-ask-reconnect": "1" } : {}) },
  body: JSON.stringify({ provider: "gemini", model: "test", checkpointId, messages: [{ role: "user", text: "Question" }] }),
});

afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });

it("refuses a lost checkpoint without opening another generation", async () => {
  const res = await POST(request("missing", true));
  expect(res.status).toBe(404);
  expect(startAssistantGeneration).not.toHaveBeenCalled();
});

it("records a rejected key even with a checkpoint", async () => {
  vi.stubGlobal("fetch", async () => new Response("", { status: 401 }));
  const res = await POST(request("rejected"));
  expect(await res.text()).toContain('"kind":"key_rejected"');
  expect(settleAssistantGeneration).toHaveBeenCalledWith("reader", "row", { status: "failed", errorKind: "key_rejected" });
});

it("replays the same completed journal when the final event was lost", async () => {
  const fetch = vi.fn(async () => new Response('data: {"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"Answer"}]}}]}\n\n'));
  vi.stubGlobal("fetch", fetch);
  for (const reconnect of [false, true]) {
    const res = await POST(request("finished", reconnect));
    expect(await res.text()).toContain('"answer":"Answer"');
  }
  expect(startAssistantGeneration).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledOnce();
  expect(settleAssistantGeneration).toHaveBeenLastCalledWith("reader", "row", expect.objectContaining({ status: "done" }));
});
