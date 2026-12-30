// K-839: misreads left in the live multi-turn harness after K-838 (2026-12-13).
import { describe, expect, it } from "vitest";
import { dropContradictions } from "@/lib/assistant/subjectArgs";

const NOW = Date.parse("2026-12-13T19:00:00Z");

describe("the next hearing", () => {
  it("never reads dates before today", () => {
    expect(dropContradictions("get_hearings", { committee_id: "c", from: "2026-01-01", to: "2026-12-31", limit: 1 }, "what's on its next agenda?", NOW))
      .toEqual({ committee_id: "c", from: "2026-12-13", to: "2026-12-31", limit: 1 });
    expect(dropContradictions("get_hearings", { from: "2026-01-01", to: "2026-06-30" }, "When is the next hearing?", NOW)).toEqual({ from: "2026-12-13" });
  });

  it("keeps past dates for a question about past hearings", () => {
    const args = { from: "2026-01-01", to: "2026-03-31" };
    expect(dropContradictions("get_hearings", args, "Which hearings did Finance hold last winter?", NOW)).toEqual(args);
  });
});

describe("a sponsor's name as the search text", () => {
  it("drops a query that only repeats the name", () => {
    expect(dropContradictions("find_bills", { query: "Chris Corry", sponsor: "Chris Corry", limit: 200 }, "What bills has Chris Corry sponsored this session?"))
      .toEqual({ sponsor: "Chris Corry", limit: 200 });
    expect(dropContradictions("find_bills", { query: "Chris Corry", sponsor: "01a2015f-b3b0-7028-9be9-aaa83e090010" }, "What bills has Chris Corry sponsored this session?"))
      .toEqual({ sponsor: "01a2015f-b3b0-7028-9be9-aaa83e090010" });
  });

  it("keeps topic words and a query with no sponsor", () => {
    expect(dropContradictions("find_bills", { query: "housing", sponsor: "Chris Corry" }, "What housing bills has Chris Corry sponsored?")).toMatchObject({ query: "housing" });
    expect(dropContradictions("find_bills", { query: "Chris Corry" }, "Bills about Chris Corry")).toEqual({ query: "Chris Corry" });
  });
});
