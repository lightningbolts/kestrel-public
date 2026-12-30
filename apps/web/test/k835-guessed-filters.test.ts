// K-835: filters the question never gave, from the live harness on 2026-12-13 after K-834.
import { describe, expect, it } from "vitest";
import { dropGuessedFilters } from "@/lib/assistant/subjectArgs";

const NOW = Date.parse("2026-12-13T08:00:00Z");

describe("a filter the question never gave", () => {
  it("drops a session the question never named", () => {
    expect(dropGuessedFilters({ person_id: "x", session: "2023-2024" }, "How has Chris Corry voted recently?", NOW)).toEqual({ person_id: "x" });
    expect(dropGuessedFilters({ session: "2023-2024" }, "How did he vote in 2024?", NOW)).toEqual({ session: "2023-2024" });
  });

  it("drops a stage the question never named, and keeps one it did", () => {
    expect(dropGuessedFilters({ sponsor: "p", stage: "introduced" }, "What bills has Chris Corry sponsored this session?", NOW)).toEqual({ sponsor: "p" });
    expect(dropGuessedFilters({ stage: "passed_both" }, "How many Washington bills passed both chambers?", NOW)).toMatchObject({ stage: "passed_both" });
  });

  it("drops an old date the question never named, and keeps a recent one", () => {
    expect(dropGuessedFilters({ introduced_from: "2024-01-01", introduced_to: "2024-12-31" }, "What bills has Chris Corry sponsored?", NOW)).toEqual({});
    expect(dropGuessedFilters({ since: "2026-12-06" }, "What changed on my bills this week?", NOW)).toEqual({ since: "2026-12-06" });
    expect(dropGuessedFilters({ from: "2024-03-01" }, "Hearings in March 2024?", NOW)).toEqual({ from: "2024-03-01" });
  });

  it("keeps ids and a named type", () => {
    const id = "01a2015f-b3b0-7028-9be9-aaa83e090010";
    expect(dropGuessedFilters({ session: id, type: "resolution" }, "Which resolutions did he sponsor?", NOW)).toEqual({ session: id, type: "resolution" });
    expect(dropGuessedFilters({ type: "bill" }, "What bills has he sponsored?", NOW)).toEqual({});
  });
});
