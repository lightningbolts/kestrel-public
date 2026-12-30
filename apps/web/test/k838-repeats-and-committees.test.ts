// K-838: the timeouts and slow turns in the live multi-turn harness after K-837 (2026-12-13).
import { describe, expect, it } from "vitest";
import { summarize } from "@/lib/assistant/onDevice/digest";
import { runOnDeviceTurn, type LanguageModelApi, type OnDeviceTool } from "@/lib/assistant/onDevice";

const PERSON = "01a2015f-b3b0-7028-9be9-aaa83e090010";
const COMMITTEE = "01a1ffa4-6264-7740-a576-b98dd74fd106";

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
const fetcher = (tools: OnDeviceTool[], result: (args: Record<string, unknown>) => unknown) => {
  const calls: Record<string, unknown>[] = [];
  const f = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
    if (body.start === true) return Response.json({ turn: "t1", tools });
    calls.push(body.args as Record<string, unknown>);
    return Response.json({ result: result(body.args as Record<string, unknown>) });
  }) as typeof fetch;
  return Object.assign(f, { calls });
};
const deps = (m: LanguageModelApi, f: typeof fetch) => ({ languageModel: m, fetch: f, now: () => 1_000, origin: "https://kestrel.test" });

describe("a record read by name, then by its id", () => {
  it("is a repeat, not a new read", async () => {
    const tools: OnDeviceTool[] = [{ name: "get_committee", description: "A committee.", inputSchema: { type: "object", properties: { committee_id: { type: "string" } } } }];
    const f = fetcher(tools, () => ({ committee: { committee_id: COMMITTEE, name: "Finance", chamber: "House", state: "wa", members: [{ name: "April Berg", role: "Chair", party: "Democratic" }] }, upcoming: [], past: [] }));
    const m = model([
      JSON.stringify({ tool: "get_committee", args: { committee_id: "Washington House Finance" } }),
      JSON.stringify({ tool: "get_committee", args: { committee_id: COMMITTEE } }),
      JSON.stringify({ answer: "April Berg chairs it." }),
    ]);
    const result = await runOnDeviceTurn({ question: "Who serves on the Washington House Finance committee?", page: "/assistant" }, deps(m, f));
    expect(f.calls).toHaveLength(1);
    expect(m.prompts[2]).toContain("You already read this result");
    expect(result).toMatchObject({ status: "done" });
  });
});

describe("recent votes", () => {
  const tools: OnDeviceTool[] = [{ name: "get_person_votes", description: "A member's votes.", inputSchema: { type: "object", properties: { person_id: { type: "string" }, cursor: { type: "string" } } } }];
  const page = () => ({ person_id: PERSON, votes: [{ bill_identifier: "HB 1960", voted_on: "2026-03-11", position: "Nay" }], next_cursor: "c2" });
  const turns = () => [
    JSON.stringify({ tool: "get_person_votes", args: { person_id: "Chris Corry" } }),
    JSON.stringify({ tool: "get_person_votes", args: { person_id: PERSON, cursor: "c2" } }),
    JSON.stringify({ answer: "He voted Nay on HB 1960." }),
  ];

  it("reads only the first, newest page", async () => {
    const f = fetcher(tools, page);
    const m = model(turns());
    await runOnDeviceTurn({ question: "How has Chris Corry voted recently?", page: "/assistant" }, deps(m, f));
    expect(f.calls).toHaveLength(1);
    expect(m.prompts[2]).toContain("You already read enough pages");
  });

  it("still reads a second page when the question is not about recent votes", async () => {
    const f = fetcher(tools, page);
    await runOnDeviceTurn({ question: "How has Chris Corry voted on taxes?", page: "/assistant" }, deps(model(turns()), f));
    expect(f.calls).toHaveLength(2);
  });
});

describe("a committee in plain words", () => {
  it("names its leaders, members and next hearing", () => {
    const text = summarize("get_committee", {
      committee: { name: "Finance", chamber: "House", jurisdiction: "Washington", session: "2025-2026 Regular Session",
        members: [{ name: "April Berg", role: "Chair", party: "Democratic" }, { name: "Ed Orcutt", role: "Ranking Minority Member", party: "Republican" }, { name: "Shaun Scott", role: "Member", party: "Democratic" }] },
      upcoming: [{ day: "2027-01-12", time: "8:00 AM", location: "House Hearing Rm A", status: "scheduled" }],
      past: [],
    })!;
    expect(text).toContain("Washington House Finance, 2025-2026 Regular Session.");
    expect(text).toContain("Leaders: April Berg (D), chair; Ed Orcutt (R), ranking minority member.");
    expect(text).toContain("Members (3): April Berg (D), Ed Orcutt (R), Shaun Scott (D).");
    expect(text).toMatch(/Next hearing: .*2027.* at 8:00 AM, House Hearing Rm A\./);
  });
});
