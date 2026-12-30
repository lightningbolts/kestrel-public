// K-826: the misreads left after K-824 in the live harness (scripts/ask-harness), 2026-12-13.
import { describe, expect, it } from "vitest";
import { summarize } from "@/lib/assistant/onDevice/digest";
import { listOrdinal, resolveList } from "@/lib/assistant/resolve";
import { runOnDeviceTurn, type LanguageModelApi, type OnDeviceTool } from "@/lib/assistant/onDevice";

describe("bills found are stated by number", () => {
  it("lists a search's bills first", () => {
    const text = summarize("search_bills", {
      bills: [
        { identifier: "SB 6231", title: "Data center tax exemptions", jurisdiction: "Washington", session: "2025-2026 Regular Session", stage: "enacted" },
        { identifier: "HB 2100", title: "Data center energy use", state: "wa" },
      ],
    })!;
    expect(text).toContain("Kestrel found 2 bills");
    expect(text).toContain("- SB 6231 (Washington, 2025-2026 Regular Session), ");
    expect(text).toContain(": Data center tax exemptions");
    expect(text).toContain("- HB 2100 (WA): Data center energy use");
  });

  it("says nothing for an empty search", () => {
    expect(summarize("find_bills", { bills: [] })).toBeNull();
  });
});

describe("a list asked for by its place", () => {
  it("reads numbers and ordinal words", () => {
    expect(listOrdinal("1")).toBe(0);
    expect(listOrdinal("#2")).toBe(1);
    expect(listOrdinal("list 3")).toBe(2);
    expect(listOrdinal("my first list")).toBe(0);
    expect(listOrdinal("second")).toBe(1);
    expect(listOrdinal("0")).toBeNull();
    expect(listOrdinal("Housing")).toBeNull();
  });

  const search = async () => ({
    workspaces: [
      { workspace: "acme", name: "Acme", lists: [{ list_id: "l1", name: "Test", client: null, bills: 31 }, { list_id: "l2", name: "Energy", client: null, bills: 4 }] },
    ],
  });

  it("picks the list at that place instead of asking", async () => {
    expect(await resolveList("get_list", { list_id: "1" }, search)).toEqual({ kind: "ok", args: { workspace: "acme", list_id: "l1" } });
    expect(await resolveList("get_list", { list: "second" }, search)).toEqual({ kind: "ok", args: { workspace: "acme", list_id: "l2" } });
  });

  it("still asks for a place past the end, and a name still wins", async () => {
    expect((await resolveList("get_list", { list_id: "3" }, search)).kind).toBe("choose");
    expect(await resolveList("get_list", { list: "energy" }, search)).toEqual({ kind: "ok", args: { workspace: "acme", list_id: "l2" } });
  });
});

describe("a question about when a bill takes effect", () => {
  const TOOLS: OnDeviceTool[] = [{
    name: "get_bill_text",
    description: "A bill's text.",
    inputSchema: { type: "object", properties: { bill_id: { type: "string" }, start: { type: "integer" }, max_chars: { type: "integer" } } },
  }];
  const model = (replies: string[]): LanguageModelApi & { prompts: string[] } => {
    const prompts: string[] = [];
    return {
      prompts,
      availability: async () => "available",
      create: async () => ({
        prompt: async (input: string) => {
          prompts.push(input);
          return replies.shift() ?? JSON.stringify({ answer: "done" });
        },
        destroy: () => {},
      }),
    };
  };
  const fetcher = (pages: Record<number, string>) => {
    const calls: Record<string, unknown>[] = [];
    const f = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      calls.push(body);
      if (body.start === true) return Response.json({ turn: "t1", tools: TOOLS });
      const start = Number((body.args as { start?: number }).start ?? 0);
      return Response.json({ result: { bill_id: "b1", version_id: "v1", start, total_chars: 60_193, next_start: start === 0 ? 4_000 : null, text: pages[start] ?? "" } });
    }) as typeof fetch;
    return Object.assign(f, { calls });
  };
  const ask = { tool: "get_bill_text", args: { bill_id: "b1" } };

  it("reads the text's end when the first page has no effective date clause", async () => {
    const m = model([JSON.stringify(ask), JSON.stringify({ answer: "January 1, 2028." })]);
    const f = fetcher({ 0: "AN ACT Relating to renewable energy...", 57_193: "NEW SECTION. Sec. 307. This act takes effect January 1, 2028." });
    const result = await runOnDeviceTurn({ question: "What does the text of Washington HB 1960 say about its effective date?", page: "/assistant" },
      { languageModel: m, fetch: f, now: () => 1_000, origin: "https://kestrel.test" });
    const reads = f.calls.filter((c) => c.start !== true);
    expect(reads).toHaveLength(2);
    expect(reads[1]!.args).toEqual({ bill_id: "b1", version_id: "v1", start: 57_193, max_chars: 3_000 });
    expect(m.prompts[1]).toContain("This act takes effect January 1, 2028.");
    expect(m.prompts[1]).toContain("Kestrel read the end of the text");
    expect(result).toMatchObject({ status: "done", answer: "January 1, 2028." });
  });

  it("keeps the first page when it already has the clause, or the question is about something else", async () => {
    for (const [question, text] of <[string, string][]>[
      ["When does HB 1960 take effect?", "Sec. 2. This act takes effect July 1, 2027."],
      ["What does HB 1960 say about tax rates?", "AN ACT Relating to renewable energy"],
    ]) {
      const f = fetcher({ 0: text });
      await runOnDeviceTurn({ question, page: "/assistant" },
        { languageModel: model([JSON.stringify(ask), JSON.stringify({ answer: "x" })]), fetch: f, now: () => 1_000, origin: "https://kestrel.test" });
      expect(f.calls.filter((c) => c.start !== true)).toHaveLength(1);
    }
  });
});

describe("a long title in the found summary", () => {
  it("is cut to 120 characters", () => {
    const text = summarize("find_bills", { bills: [{ identifier: "HB 1", title: "x".repeat(400) }] })!;
    expect(text).toContain("x".repeat(119) + "…");
    expect(text).not.toContain("x".repeat(120));
  });
});
