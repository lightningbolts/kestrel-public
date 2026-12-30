// K-836: answer wording left after the harness bar was met on 2026-12-13 (K-835).
import { describe, expect, it } from "vitest";
import { bareNumber, plainAnswer } from "@/lib/assistant/onDevice/plain";
import { runOnDeviceTurn, type LanguageModelApi, type OnDeviceTool } from "@/lib/assistant/onDevice";

describe("chatbot phrasing", () => {
  it("names Kestrel's records instead of the provided record", () => {
    expect(plainAnswer("Here are the changes to your bills this week, according to the provided record: A 5207."))
      .toBe("Here are the changes to your bills this week, according to Kestrel's records: A 5207.");
    expect(plainAnswer("Based on the provided information, HB 1960 passed.")).toBe("Based on Kestrel's records, HB 1960 passed.");
  });
});

describe("an answer that is only a number", () => {
  it("finds a bare number and nothing else", () => {
    expect(bareNumber("264")).toBe("264");
    expect(bareNumber(" **1,047**. ")).toBe("1,047");
    expect(bareNumber("New York passed 264 bills.")).toBeNull();
  });

  const TOOLS: OnDeviceTool[] = [{ name: "count_bills", description: "Count bills.", inputSchema: { type: "object", properties: { state: { type: "string" } } } }];
  const model = (replies: string[]): LanguageModelApi & { prompts: string[] } => {
    const prompts: string[] = [];
    return {
      prompts,
      availability: async () => "available",
      create: async () => ({
        prompt: async (input: string) => { prompts.push(input); return replies.shift() ?? JSON.stringify({ answer: "264" }); },
        destroy: () => {},
      }),
    };
  };
  const fetcher = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
    if (body.start === true) return Response.json({ turn: "t1", tools: TOOLS });
    return Response.json({ result: { count: 264 } });
  }) as typeof fetch;
  const question = "How many bills has New York passed this session?";
  const call = JSON.stringify({ tool: "count_bills", args: { state: "ny" } });

  it("asks once for a full sentence", async () => {
    const m = model([call, JSON.stringify({ answer: "264" }), JSON.stringify({ answer: "New York has passed 264 bills this session." })]);
    const result = await runOnDeviceTurn({ question, page: "/assistant" }, { languageModel: m, fetch: fetcher, now: () => 1_000, origin: "https://kestrel.test" });
    expect(m.prompts[2]).toContain('Your answer was only "264"');
    expect(result).toMatchObject({ status: "done", answer: "New York has passed 264 bills this session." });
  });

  it("words it itself when the number comes back bare again", async () => {
    const m = model([call, JSON.stringify({ answer: "264" }), JSON.stringify({ answer: "264" })]);
    const result = await runOnDeviceTurn({ question, page: "/assistant" }, { languageModel: m, fetch: fetcher, now: () => 1_000, origin: "https://kestrel.test" });
    expect(result).toMatchObject({ status: "done", answer: "Kestrel's records count 264 bills for this question." });
  });
});
