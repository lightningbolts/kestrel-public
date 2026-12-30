// K-769: 500 steps for both paths. The key path, the on-device loop, and one saved message all take
// the same number; the 180-second clock and every query and cost cap stay as they were. A loop
// that never answers stops at 500 prompts with reason "steps", and a session whose next prompt
// would overflow its quota stops with "context" before prompting.
import { describe, expect, it, vi } from "vitest";
import { MAX_STEPS, TURN_MS } from "@/lib/assistant/turn";
import { MAX_BODY_BYTES, MAX_STEPS as HISTORY_MAX_STEPS } from "@/lib/assistant/history";
import {
  ON_DEVICE_MAX_STEPS,
  runOnDeviceTurn,
  type LanguageModelApi,
  type OnDeviceEvent,
} from "@/lib/assistant/onDevice";
import { ASSISTANT_MAX_STEPS } from "@/lib/assistant/client/limits";

const TOOLS = [{ name: "find_bills", description: "Find bills.", inputSchema: { type: "object", properties: {} } }];

function fetchStub(): typeof fetch {
  return (async (input: RequestInfo | URL) => {
    expect(String(input)).toBe("/api/assistant/tool");
    return Response.json({ turn: "t1", tools: TOOLS });
  }) as typeof fetch;
}

function run(model: LanguageModelApi, fetcher: typeof fetch = fetchStub()) {
  const events: OnDeviceEvent[] = [];
  return runOnDeviceTurn(
    { question: "Question?", allowDownload: true },
    { languageModel: model, fetch: fetcher, origin: "https://kestrel.test", onEvent: (event) => events.push(event) },
  ).then((result) => ({ result, events }));
}

/** The start call, then one empty result for every tool call. */
function loopingFetch(): typeof fetch {
  return (async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(String(input)).toBe("/api/assistant/tool");
    const body = JSON.parse(String(init?.body ?? "{}")) as { start?: boolean };
    return body.start === true ? Response.json({ turn: "t1", tools: TOOLS }) : Response.json({ result: { bills: [] } });
  }) as typeof fetch;
}

describe("the step caps", () => {
  it("is 500 for both paths and for one saved message", () => {
    expect(ASSISTANT_MAX_STEPS).toBe(500);
    expect(MAX_STEPS).toBe(500);
    expect(ON_DEVICE_MAX_STEPS).toBe(500);
    expect(HISTORY_MAX_STEPS).toBe(500);
  });

  it("keeps the 15-minute turn clock (K-844)", () => {
    expect(TURN_MS).toBe(900_000);
  });

  it("fits 500 short step lines in the saved-message body cap", () => {
    const steps = Array.from({ length: 500 }, () => "Step 1 of 500");
    expect(new TextEncoder().encode(JSON.stringify(steps)).byteLength).toBeLessThan(MAX_BODY_BYTES);
  });
});

describe("the on-device loop at 500 steps", () => {
  it("stops at 500 prompts with the steps reason when the model never answers", async () => {
    let prompts = 0;
    const model: LanguageModelApi = {
      availability: async () => "available",
      create: async () => ({
        prompt: async () => {
          prompts += 1;
          // Each step asks for something new; the same call again ends sooner (K-812).
          return JSON.stringify({ tool: "find_bills", args: { query: `q${prompts}` } });
        },
        destroy: () => undefined,
      }),
    };
    const { result } = await run(model, loopingFetch());
    expect(prompts).toBe(500);
    expect(result).toMatchObject({ status: "stopped", stopped: "steps" });
  });

  it("stops with context when the next prompt would overflow the session's quota", async () => {
    let prompts = 0;
    const model: LanguageModelApi = {
      availability: async () => "available",
      create: async () => ({
        inputQuota: 100,
        inputUsage: 95,
        measureInputUsage: async () => 10,
        prompt: async () => {
          prompts += 1;
          // Each step asks for something new; the same call again ends sooner (K-812).
          return JSON.stringify({ tool: "find_bills", args: { query: `q${prompts}` } });
        },
        destroy: () => undefined,
      }),
    };
    const { result, events } = await run(model);
    expect(prompts).toBe(0);
    expect(result).toMatchObject({ status: "stopped", stopped: "context" });
    expect(events.at(-1)).toMatchObject({ type: "done" });
    expect(events.at(-1)).not.toHaveProperty("stopped");
  });
});

const session = vi.hoisted(() => ({ id: "11111111-1111-4111-8111-111111111111" }));
vi.mock("@/lib/auth", () => ({ currentUserId: async () => session.id }));
vi.mock("@/lib/db", () => ({
  asUser: async () => {
    throw new Error("validation passed");
  },
}));

const { POST } = await import("@/app/api/assistant/threads/[id]/messages/route");

describe("one saved message's step lines", () => {
  function request(steps: number) {
    return new Request(`http://localhost/api/assistant/threads/${session.id}/messages`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        role: "assistant",
        body: "An answer.",
        sources: [],
        steps: Array.from({ length: steps }, () => "Step 1 of 500"),
        checks: null,
        provider: "anthropic",
        model: "claude-haiku-5-5",
        mode: "byok",
      }),
    });
  }

  const context = { params: Promise.resolve({ id: session.id }) };

  it("accepts 500 step lines", async () => {
    await expect(POST(request(500), context)).rejects.toThrow("validation passed");
  });

  it("rejects 501 step lines", async () => {
    const res = await POST(request(501), context);
    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ error: "bad_request" });
  });
});
