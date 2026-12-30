// K-828: on-device answers keep the records already read. From the live harness, 2026-12-13.
import { describe, expect, it } from "vitest";
import { summarize } from "@/lib/assistant/onDevice/digest";
import { echoesName } from "@/lib/assistant/tools";
import { runOnDeviceTurn, type LanguageModelApi, type OnDeviceTool } from "@/lib/assistant/onDevice";

describe("summaries of votes and comparisons", () => {
  it("states a member's votes, newest first, with the position", () => {
    const text = summarize("get_person_votes", {
      session: { name: "2025-2026 Regular Session" },
      votes: [{ voted_on: "2026-03-10", bill_identifier: "HB 1960", bill_title: "Renewable energy", motion: "Final passage", result: "pass", position: "Aye", counts: { Aye: 86, Nay: 9 } }],
    })!;
    expect(text).toContain("This member's recorded votes in the 2025-2026 Regular Session, newest first (1 on this page):");
    expect(text).toContain('- Mar 10, 2026, HB 1960, Renewable energy, on "Final passage": voted Aye; the motion passed (Aye 86, Nay 9).');
  });

  it("states how two members compare", () => {
    const text = summarize("compare_votes", {
      mode: "two_people", session: { name: "2025-2026 Regular Session" },
      people: [{ name: "Drew Stokesbary" }, { name: "Chris Corry" }],
      summary: { compared: 200, agreed: 180, disagreed: 20 },
    })!;
    expect(text).toContain("Drew Stokesbary and Chris Corry, 2025-2026 Regular Session: both voted Aye or Nay on 200 roll calls.");
    expect(text).toContain("They voted the same way on 180 (90%) and differently on 20 (10%).");
  });

  it("gives a found bill's latest action, and says a tabled one was set aside", () => {
    const text = summarize("search_bills", { bills: [{ identifier: "H.Res. 1690", title: "Impeaching", last_action_on: "2026-06-02", last_action: "Motion to table agreed to" }] })!;
    expect(text).toContain("Latest action, Jun 2, 2026: Motion to table agreed to It was tabled, so it was not adopted.");
  });
});

describe("a placeholder value", () => {
  it("is a value that only repeats an argument's name", () => {
    expect(echoesName("list_id", "list_id")).toBe(true);
    expect(echoesName("workspace", "workspace")).toBe(true);
    expect(echoesName("bill_id", "<bill id>")).toBe(true);
    expect(echoesName("list_id", "Housing")).toBe(false);
    expect(echoesName("workspace", "click-platforms")).toBe(false);
  });
});

describe("an empty answer after a result with records", () => {
  const TOOLS: OnDeviceTool[] = [
    { name: "compare_votes", description: "Compare.", inputSchema: { type: "object", properties: { person_id: { type: "string" } } } },
    { name: "find_bills", description: "Find.", inputSchema: { type: "object", properties: { query: { type: "string" } } } },
  ];
  const model = (replies: string[]) => {
    const prompts: string[] = [];
    const api: LanguageModelApi = {
      availability: async () => "available",
      create: async () => ({ prompt: async (input: string) => { prompts.push(input); return replies.shift() ?? JSON.stringify({ answer: "x" }); }, destroy: () => {} }),
    };
    return { api, prompts };
  };
  const fetcher = (async (_i: RequestInfo | URL, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
    if (body.start === true) return Response.json({ turn: "t1", tools: TOOLS });
    return body.name === "compare_votes"
      ? Response.json({ result: { mode: "two_people", people: [{ name: "A" }, { name: "B" }], summary: { compared: 10, agreed: 9, disagreed: 1 } } })
      : Response.json({ result: { bills: [] } });
  }) as typeof fetch;

  it("is sent back to that result once", async () => {
    const m = model([
      JSON.stringify({ tool: "compare_votes", args: { person_id: "p1" } }),
      JSON.stringify({ tool: "find_bills", args: { query: "votes" } }),
      JSON.stringify({ answer: "The query did not return any results." }),
      JSON.stringify({ answer: "They agreed on 9 of 10 (90%)." }),
    ]);
    const result = await runOnDeviceTurn({ question: "Compare how A and B voted.", page: "/assistant" }, { languageModel: m.api, fetch: fetcher, now: () => 1_000, origin: "https://kestrel.test" });
    expect(m.prompts[3]).toContain("Kestrel's earlier results have records for this question.");
    expect(m.prompts[3]).toContain("They voted the same way on 9 (90%)");
    expect(result).toMatchObject({ status: "done", answer: "They agreed on 9 of 10 (90%)." });
  });

  it("ends each tool result with the question", async () => {
    const m = model([JSON.stringify({ tool: "compare_votes", args: { person_id: "p1" } }), JSON.stringify({ answer: "Done." })]);
    await runOnDeviceTurn({ question: "Compare how A and B voted.", page: "/assistant" }, { languageModel: m.api, fetch: fetcher, now: () => 1_000, origin: "https://kestrel.test" });
    expect(m.prompts[1]).toContain("The question: Compare how A and B voted.\nAnswer every part of it");
  });
});
