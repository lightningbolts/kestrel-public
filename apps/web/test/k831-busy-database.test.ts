// K-831: from the live harness on 2026-12-13 after K-830 (16 of 16, then 12 of 16).
import { describe, expect, it } from "vitest";
import { isStatementTimeout } from "@/lib/assistant/tools";
import { summarize } from "@/lib/assistant/onDevice/digest";
import { runOnDeviceTurn, type LanguageModelApi, type OnDeviceTool } from "@/lib/assistant/onDevice";

describe("a statement timeout", () => {
  it("is known by its SQLSTATE or message, also as a cause", () => {
    expect(isStatementTimeout(Object.assign(new Error("x"), { code: "57014" }))).toBe(true);
    expect(isStatementTimeout(new Error("canceling statement due to statement timeout"))).toBe(true);
    expect(isStatementTimeout(new Error("wrapped", { cause: { code: "57014" } }))).toBe(true);
    expect(isStatementTimeout(new Error("No person has that id."))).toBe(false);
  });
});

describe("a first answer that asks the reader for details", () => {
  const TOOLS: OnDeviceTool[] = [{ name: "recent_events", description: "Changes.", inputSchema: { type: "object", properties: {} } }];
  it("gets one more turn to read", async () => {
    const prompts: string[] = [];
    const replies = [
      JSON.stringify({ answer: "I need to know which bills you are referring to. Please provide a bill identifier." }),
      JSON.stringify({ tool: "recent_events", args: {} }),
      JSON.stringify({ answer: "A 5207 has a hearing on Dec 14." }),
    ];
    const api: LanguageModelApi = {
      availability: async () => "available",
      create: async () => ({ prompt: async (input: string) => { prompts.push(input); return replies.shift()!; }, destroy: () => {} }),
    };
    const fetcher = (async (_i: RequestInfo | URL, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      return body.start === true ? Response.json({ turn: "t1", tools: TOOLS }) : Response.json({ result: { events: [{ type: "hearing.scheduled", occurred_on: "2026-12-14", identifier: "A 5207" }] } });
    }) as typeof fetch;
    const result = await runOnDeviceTurn({ question: "What changed on my bills this week?", page: "/assistant" }, { languageModel: api, fetch: fetcher, now: () => 1_000, origin: "https://kestrel.test" });
    expect(prompts[1]).toContain("You have not read any Kestrel records yet.");
    expect(result).toMatchObject({ status: "done", answer: "A 5207 has a hearing on Dec 14." });
  });
});

describe("recent changes", () => {
  it("are worded as the activity feed words them", () => {
    const text = summarize("recent_events", { events: [
      { type: "stage.changed", occurred_on: "2026-12-15", identifier: "HB 5485", title: "Dam safety", state: "MI", details: { from: "in_committee", to: "passed_origin" } },
      { type: "action.added", occurred_on: "2026-12-10", identifier: "A 5205", details: { description: "Transferred to Senate Budget Committee" } },
    ] })!;
    expect(text).not.toMatch(/stage\.changed|stage changed|action added/i);
    expect(text).toMatch(/- Dec 15, 2026, HB 5485, Dam safety: Moved to /);
    expect(text).toContain("- Dec 10, 2026, A 5205: Transferred to Senate Budget Committee");
  });
});
