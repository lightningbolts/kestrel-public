// K-840: misreads in the live multi-turn harness after K-839 (2026-12-13).
import { describe, expect, it } from "vitest";
import { plainAnswer } from "@/lib/assistant/onDevice/plain";
import { runOnDeviceTurn, type LanguageModelApi, type OnDeviceTool } from "@/lib/assistant/onDevice";

const model = (replies: string[]): LanguageModelApi & { prompts: string[] } => {
  const prompts: string[] = [];
  return {
    prompts,
    availability: async () => "available",
    create: async () => ({
      prompt: async (input: string) => { prompts.push(input); return replies.shift() ?? JSON.stringify({ answer: "done" }); },
      destroy: () => {},
    }),
  };
};
const fetcher = (tools: OnDeviceTool[], result: unknown) => {
  const calls: Record<string, unknown>[] = [];
  const f = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
    if (body.start === true) return Response.json({ turn: "t1", tools });
    calls.push(body.args as Record<string, unknown>);
    return Response.json({ result });
  }) as typeof fetch;
  return Object.assign(f, { calls });
};
const deps = (m: LanguageModelApi, f: typeof fetch) => ({ languageModel: m, fetch: f, now: () => 1_000, origin: "https://kestrel.test" });

describe("a bill list the model says is empty", () => {
  const tools: OnDeviceTool[] = [{ name: "find_bills", description: "Bills.", inputSchema: { type: "object", properties: { sponsor: { type: "string" } } } }];
  const bills = { total: 2, bills: [
    { identifier: "HB 2452", title: "Rent increase notice service", jurisdiction: "Washington", session: "2025-2026 Regular Session", stage: "enacted" },
    { identifier: "HB 2525", title: "Heritage", jurisdiction: "Washington", session: "2025-2026 Regular Session" },
  ] };
  const empty = JSON.stringify({ answer: "The record does not contain information about bills sponsored by Chris Corry." });

  it("is answered from the list after the model says so twice", async () => {
    const m = model([JSON.stringify({ tool: "find_bills", args: { sponsor: "Chris Corry" } }), empty, empty]);
    const result = await runOnDeviceTurn({ question: "What bills has Chris Corry sponsored this session?", page: "/assistant" }, deps(m, fetcher(tools, bills)));
    expect(m.prompts[2]).toContain("Kestrel's earlier results have records");
    expect(result.status).toBe("done");
    const answer = (result as { answer: string }).answer;
    expect(answer).toContain("HB 2452");
    expect(answer).toContain("HB 2525");
    expect(answer).not.toMatch(/does not contain/);
  });

  it("keeps the model's answer when the recall works", async () => {
    const m = model([JSON.stringify({ tool: "find_bills", args: { sponsor: "Chris Corry" } }), empty, JSON.stringify({ answer: "He sponsored HB 2452 and HB 2525." })]);
    const result = await runOnDeviceTurn({ question: "What bills has Chris Corry sponsored this session?", page: "/assistant" }, deps(m, fetcher(tools, bills)));
    expect(result).toMatchObject({ status: "done", answer: "He sponsored HB 2452 and HB 2525." });
  });
});

describe("recent votes", () => {
  it("reads at most 25 votes", async () => {
    const tools: OnDeviceTool[] = [{ name: "get_person_votes", description: "Votes.", inputSchema: { type: "object", properties: { person_id: { type: "string" }, limit: { type: "integer" } } } }];
    const f = fetcher(tools, { votes: [{ bill_identifier: "HB 1960", position: "Nay", voted_on: "2026-03-11" }] });
    await runOnDeviceTurn({ question: "How has Chris Corry voted recently?", page: "/assistant" },
      deps(model([JSON.stringify({ tool: "get_person_votes", args: { person_id: "Chris Corry", limit: 100 } }), JSON.stringify({ answer: "Nay on HB 1960." })]), f));
    expect(f.calls[0]).toMatchObject({ limit: 25 });
  });
});

describe("a tool name in code formatting", () => {
  it("is put in plain words", () => {
    expect(plainAnswer("The results from `get_hearings` do not contain information about the next agenda.", ["get_hearings"]))
      .toBe("Kestrel's records do not contain information about the next agenda.");
  });
});
