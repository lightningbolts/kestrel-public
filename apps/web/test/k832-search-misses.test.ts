// K-832: from the live harness on 2026-12-13 after K-831 (13 of 16).
import { describe, expect, it } from "vitest";
import { billNumber, sponsorFallback, widenEmptySearch } from "@/lib/assistant/widen";
import { runOnDeviceTurn, type LanguageModelApi, type OnDeviceTool } from "@/lib/assistant/onDevice";

describe("a widened search for a bill number", () => {
  it("reads the number of a bare identifier only", () => {
    expect(billNumber("HB 99999")).toBe("99999");
    expect(billNumber("S.B. 012")).toBe("12");
    expect(billNumber("data centers")).toBeNull();
    expect(billNumber("HB 1960 renewable")).toBeNull();
  });

  it("keeps only bills with that number, and else stays empty", async () => {
    const run = async (a: Record<string, unknown>) => (a.state ? { bills: [] } : { bills: [{ identifier: "R 1" }, { identifier: "SB 99999" }] });
    const found = (await widenEmptySearch("search_bills", { query: "HB 99999", state: "wa" }, run)) as { bills: { identifier: string }[] };
    expect(found.bills.map((b) => b.identifier)).toEqual(["SB 99999"]);
    const none = async (a: Record<string, unknown>) => (a.state ? { bills: [] } : { bills: [{ identifier: "R 1" }] });
    expect(await widenEmptySearch("search_bills", { query: "HB 99999", state: "wa" }, none)).toEqual({ bills: [] });
  });
});

describe("a question about a bill's text", () => {
  const TOOLS: OnDeviceTool[] = [
    { name: "search_bills", description: "Search.", inputSchema: { type: "object", properties: { query: { type: "string" } } } },
    { name: "get_bill_text", description: "Text.", inputSchema: { type: "object", properties: { bill_id: { type: "string" } } } },
  ];
  it("answered before any text was read, gets one more turn to read it", async () => {
    const prompts: string[] = [];
    const replies = [
      JSON.stringify({ tool: "search_bills", args: { query: "HB 1960" } }),
      JSON.stringify({ answer: "Effective date 1/1/2028." }),
      JSON.stringify({ tool: "get_bill_text", args: { bill_id: "01a2008d-b4f2-7431-aba9-97324594eec6" } }),
      JSON.stringify({ answer: "Section 307 says the act takes effect January 1, 2028." }),
    ];
    const api: LanguageModelApi = {
      availability: async () => "available",
      create: async () => ({ prompt: async (input: string) => { prompts.push(input); return replies.shift()!; }, destroy: () => {} }),
    };
    const fetcher = (async (_i: RequestInfo | URL, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      if (body.start === true) return Response.json({ turn: "t1", tools: TOOLS });
      return body.name === "search_bills"
        ? Response.json({ result: { bills: [{ bill_id: "01a2008d-b4f2-7431-aba9-97324594eec6", identifier: "HB 1960" }] } })
        : Response.json({ result: { text: "Sec. 307. This act takes effect January 1, 2028." } });
    }) as typeof fetch;
    const result = await runOnDeviceTurn({ question: "What does the text of Washington HB 1960 say about its effective date?", page: "/assistant" }, { languageModel: api, fetch: fetcher, now: () => 1_000, origin: "https://kestrel.test" });
    expect(prompts[2]).toContain("no text has been read. Call get_bill_text");
    expect(result).toMatchObject({ status: "done", answer: "Section 307 says the act takes effect January 1, 2028." });
  });
});

describe("an empty bill search for a legislator's name", () => {
  const empty = { bills: [] };
  const run = async (a: Record<string, unknown>) => (a.sponsor === "p1" ? { bills: [{ identifier: "HB 1234" }] } : empty);
  it("reads that legislator's sponsored bills", async () => {
    const got = await sponsorFallback({ query: "Chris Corry", limit: 100 }, empty, async () => "p1", run);
    expect(got?.args).toEqual({ limit: 100, sponsor: "p1" });
    expect(got?.value).toMatchObject({ bills: [{ identifier: "HB 1234" }], widened: 'No bill text matched "Chris Corry", so these are the bills that person sponsors.' });
  });
  it("leaves a topic search, an unknown name, or a found result alone", async () => {
    expect(await sponsorFallback({ query: "data centers" }, empty, async () => "p1", run)).toBeNull();
    expect(await sponsorFallback({ query: "Chris Corry" }, empty, async () => null, run)).toBeNull();
    expect(await sponsorFallback({ query: "Chris Corry" }, { bills: [{}] }, async () => "p1", run)).toBeNull();
  });
});

describe("the sponsor fallback (K-834)", () => {
  it("drops the filters that emptied the name search", async () => {
    const empty = { bills: [] };
    const run = async (a: Record<string, unknown>) => (a.sponsor === "p1" && !a.states && !a.introduced_from ? { bills: [{ identifier: "HB 1234" }] } : empty);
    const got = await sponsorFallback({ query: "Chris Corry", states: ["us"], type: "bill", introduced_from: "2024-01-01", limit: 20 }, empty, async () => "p1", run);
    expect(got?.args).toEqual({ limit: 20, sponsor: "p1" });
  });
});
