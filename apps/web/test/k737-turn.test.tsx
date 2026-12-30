// K-737: the browser's turn client. A stubbed SSE stream drives a whole turn, Stop aborts it, and
// a code + resume pause runs the K-742 sandbox stub and posts the resume body back unchanged.
import { describe, expect, it, vi } from "vitest";
import { runAssistantTurn, type AssistantChecksView, type ClientTurnEvent } from "@/lib/assistant/client/turn";

const checks: AssistantChecksView = {
  ok: true,
  nonEmpty: true,
  links: { checked: 1, unverified: [] },
  numbers: { checked: 1, missing: [] },
  voteWords: false,
};

function sse(events: { event: string; data: unknown }[]): Response {
  const text = events.map((e) => `event: ${e.event}\ndata: ${JSON.stringify(e.data)}\n\n`).join("");
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(text));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
}

const request = {
  provider: "anthropic" as const,
  model: "claude-haiku-5-5",
  messages: [{ role: "user" as const, text: "How did HB 1000 vote?" }],
  page: "/bills/wa/2025-2026/hb-1000",
};

describe("a stubbed SSE turn", () => {
  it("streams the steps, the answer, and the checks", async () => {
    const seen: ClientTurnEvent[] = [];
    const stubFetch = vi.fn(async () =>
      sse([
        { event: "step", data: { step: 1, maxSteps: 20, elapsedMs: 12 } },
        { event: "tool", data: { name: "search_bills", ok: true } },
        { event: "text", data: { text: "The roll call was 57 to 40." } },
        {
          event: "done",
          data: {
            answer: "The roll call was 57 to 40. [HB 1000](/bills/wa/2025-2026/hb-1000)",
            checks,
          },
        },
      ]),
    ) as unknown as typeof fetch;

    const outcome = await runAssistantTurn({ request, key: "sk-test", fetch: stubFetch, onEvent: (e) => seen.push(e) });

    expect(outcome).toEqual({ status: "done" });
    expect(seen.map((e) => e.type)).toEqual(["step", "tool", "text", "done"]);
    expect(seen[1]).toMatchObject({ type: "tool", name: "search_bills", ok: true });
    expect(seen[3]).toMatchObject({ type: "done", checks: { ok: true } });
  });

  it("carries the request's page and messages to the route", async () => {
    const stubFetch = vi.fn(async () => sse([{ event: "done", data: { answer: "No records.", checks } }])) as unknown as typeof fetch;
    await runAssistantTurn({ request, key: "sk-test", fetch: stubFetch });
    const body = JSON.parse(String((stubFetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0]![1]!.body));
    expect(body).toMatchObject({ provider: "anthropic", model: "claude-haiku-5-5", page: request.page });
    expect(body.messages).toEqual(request.messages);
  });
});

describe("Stop", () => {
  it("aborts the request and reports stopped", async () => {
    const stubFetch = ((_input: RequestInfo | URL, init?: RequestInit) =>
      new Promise((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
      })) as typeof fetch;
    const controller = new AbortController();
    const pending = runAssistantTurn({ request, key: "sk-test", fetch: stubFetch, signal: controller.signal });
    controller.abort();
    await expect(pending).resolves.toEqual({ status: "stopped" });
    expect(controller.signal.aborted).toBe(true);
  });
});

describe("a code and resume pause", () => {
  it("runs the sandbox client, then posts the resume with the code result", async () => {
    const bodies: Record<string, unknown>[] = [];
    const stubFetch = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      bodies.push(body);
      if (bodies.length === 1) {
        return sse([
          { event: "step", data: { step: 1, maxSteps: 20, elapsedMs: 5 } },
          { event: "tool", data: { name: "run_code", ok: true } },
          { event: "code", data: { code: "return handles.r1.length;", handles: { r1: [{ id: 1 }, { id: 2 }] } } },
          { event: "resume", data: { state: { v: 1, generationId: "gen-1", steps: 1, pending: { id: "c1", name: "run_code", args: {} }, messages: [], handles: [] } } },
        ]);
      }
      return sse([{ event: "done", data: { answer: "There are two rows.", checks } }]);
    }) as unknown as typeof fetch;
    const runCode = vi.fn(async () => ({ ok: true, value: 2, logs: [], ms: 1 }));

    const seen: ClientTurnEvent[] = [];
    const outcome = await runAssistantTurn({
      request,
      key: "sk-test",
      fetch: stubFetch,
      runCode,
      onEvent: (e) => seen.push(e),
    });

    expect(outcome).toEqual({ status: "done" });
    expect(runCode).toHaveBeenCalledWith("return handles.r1.length;", { r1: [{ id: 1 }, { id: 2 }] });
    expect(bodies).toHaveLength(2);
    expect(bodies[0]).not.toHaveProperty("resume");
    expect(bodies[1]).toMatchObject({
      resume: { v: 1, generationId: "gen-1", steps: 1 },
      code_result: { ok: true, value: 2, logs: [], ms: 1 },
    });
    expect(seen.map((e) => e.type)).toContain("code");
    expect(seen.map((e) => e.type)).toContain("resume");
    expect(seen.map((e) => e.type)).toContain("done");
  });
});

describe("route refusals", () => {
  it.each([
    [401, { error: "unauthorized" }, "signed_out"],
    [429, { error: "limit_reached" }, "daily_limit"],
    [400, { error: "key_required" }, "no_model"],
    [500, { error: "internal" }, "provider_error"],
  ] as const)("%i becomes %s", async (status, body, error) => {
    const stubFetch = vi.fn(async () =>
      new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
    ) as unknown as typeof fetch;
    await expect(runAssistantTurn({ request, key: "sk-test", fetch: stubFetch })).resolves.toEqual({ status: "error", error });
  });
});
