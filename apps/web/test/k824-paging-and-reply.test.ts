// K-824: a tool call written inside the answer text runs, and following a cursor or offset counts
// toward the repeat limit. Both came from the live harness (scripts/ask-harness) on 2026-12-12.
import { describe, expect, it } from "vitest";
import { parseStep } from "@/lib/assistant/onDevice/protocol";
import { MAX_PAGES } from "@/lib/assistant/onDevice/loop";
import { runOnDeviceTurn, type LanguageModelApi, type OnDeviceTool } from "@/lib/assistant/onDevice";

const TOOLS: OnDeviceTool[] = [
  {
    name: "get_person_votes",
    description: "A member's recent votes.",
    inputSchema: { type: "object", properties: { person_id: { type: "string" }, cursor: { type: "string" }, limit: { type: "integer" } } },
  },
  {
    name: "get_bill",
    description: "Read one bill.",
    inputSchema: { type: "object", properties: { bill_id: { type: "string" } } },
  },
];
const NAMES = TOOLS.map((tool) => tool.name);
const toolUse = (name: string, args: Record<string, unknown>) => JSON.stringify({ tool: name, args });
const answer = (text: string) => JSON.stringify({ answer: text });

function stubModel(replies: string[]): LanguageModelApi & { prompts: string[] } {
  const prompts: string[] = [];
  return {
    prompts,
    availability: async () => "available",
    create: async () => ({
      prompt: async (input: string) => {
        prompts.push(input);
        const reply = replies.shift();
        if (reply === undefined) throw new Error("the script ran out");
        return reply;
      },
      destroy: () => {},
    }),
  };
}

function stubFetch(handler: (body: Record<string, unknown>) => unknown) {
  const calls: Record<string, unknown>[] = [];
  const f = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
    calls.push(body);
    return body.start === true ? Response.json({ turn: "t1", tools: TOOLS }) : Response.json(handler(body));
  }) as typeof fetch;
  return Object.assign(f, { calls });
}

const run = (question: string, model: LanguageModelApi, fetcher: typeof fetch) =>
  runOnDeviceTurn({ question, page: "/assistant" }, { languageModel: model, fetch: fetcher, now: () => 1_000, origin: "https://kestrel.test" });

describe("a tool call inside the answer text", () => {
  it("is read as the call", () => {
    const raw = answer(toolUse("get_bill", { bill_id: "HB 1960", state: "Washington" }));
    expect(parseStep(raw, NAMES)).toEqual({ kind: "tool", name: "get_bill", args: { bill_id: "HB 1960", state: "Washington" } });
  });

  it("stays an answer when it is not exactly one known call", () => {
    for (const text of [
      toolUse("delete_everything", {}),
      JSON.stringify({ tool: "get_bill", args: {}, note: "x" }),
      JSON.stringify({ tool: "get_bill", args: "HB 1" }),
      'HB 1960 passed. {"tool": "get_bill", "args": {}}',
      "{not json",
    ]) {
      expect(parseStep(answer(text), NAMES)).toEqual({ kind: "answer", text });
    }
  });

  it("runs the call in a turn instead of showing it", async () => {
    const model = stubModel([answer(toolUse("get_bill", { bill_id: "b1" })), answer("HB 1 passed.")]);
    const fetcher = stubFetch(() => ({ result: { bill_id: "b1", identifier: "HB 1" } }));
    const result = await run("What happened to HB 1?", model, fetcher);
    expect(fetcher.calls.filter((c) => c.start !== true)).toHaveLength(1);
    expect(result).toMatchObject({ status: "done", answer: "HB 1 passed." });
  });
});

describe("paging", () => {
  it(`reads ${MAX_PAGES} pages of one call, then asks for the answer`, async () => {
    const pages = Array.from({ length: MAX_PAGES + 1 }, (_, i) => toolUse("get_person_votes", { person_id: "p1", cursor: i ? `c${i}` : "", limit: 50 }));
    const model = stubModel([...pages, answer("Mostly Aye.")]);
    const fetcher = stubFetch((body) => ({ result: { votes: [{ vote_id: "v1", position: "Aye" }], next_cursor: `c${fetcher.calls.length}` }, body }));
    // K-838 reads one page for a question about recent votes; this checks the general page rule.
    const result = await run("How has Chris Corry voted on taxes?", model, fetcher);
    expect(fetcher.calls.filter((c) => c.start !== true)).toHaveLength(MAX_PAGES);
    expect(model.prompts[MAX_PAGES + 1]).toBe(
      "You already read enough pages of this result. Answer from the records you have, or call a different tool.",
    );
    expect(result).toMatchObject({ status: "done", answer: "Mostly Aye." });
  });

  it("ends the turn when the model keeps paging after being told twice", async () => {
    const pages = Array.from({ length: MAX_PAGES + 3 }, (_, i) => toolUse("get_person_votes", { person_id: "p1", cursor: `c${i}` }));
    const model = stubModel(pages);
    const fetcher = stubFetch(() => ({ result: { votes: [] } }));
    await run("How has Chris Corry voted on taxes?", model, fetcher);
    expect(fetcher.calls.filter((c) => c.start !== true)).toHaveLength(MAX_PAGES);
    expect(model.prompts).toHaveLength(MAX_PAGES + 3);
  });

  it("does not count a different person as a page", async () => {
    const calls = Array.from({ length: MAX_PAGES + 1 }, (_, i) => toolUse("get_person_votes", { person_id: `p${i}` }));
    const model = stubModel([...calls, answer("Done.")]);
    const fetcher = stubFetch(() => ({ result: { votes: [] } }));
    await run("Compare these members", model, fetcher);
    expect(fetcher.calls.filter((c) => c.start !== true)).toHaveLength(MAX_PAGES + 1);
  });
});
