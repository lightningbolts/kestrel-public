// K-830: from the live harness on 2026-12-13 after K-828 (13 of 16, one timeout).
import { describe, expect, it } from "vitest";
import { summarize } from "@/lib/assistant/onDevice/digest";
import { dropGuessedStates } from "@/lib/assistant/subjectArgs";

describe("a state the question never named", () => {
  const q = "What bills has Chris Corry sponsored this session?";
  it("is dropped", () => {
    expect(dropGuessedStates({ query: "Chris Corry", states: ["pa"] }, q)).toEqual({ query: "Chris Corry" });
    expect(dropGuessedStates({ query: "x", state: "PA" }, q)).toEqual({ query: "x" });
  });
  it("is kept when named by code or by name, and federal is kept", () => {
    expect(dropGuessedStates({ state: "wa" }, "Who sponsored Washington HB 1960?")).toEqual({ state: "wa" });
    expect(dropGuessedStates({ states: ["NY", "pa"] }, "NY bills on data centers")).toEqual({ states: ["NY"] });
    expect(dropGuessedStates({ state: "federal" }, "What is H.Res. 1690?")).toEqual({ state: "federal" });
  });
});

describe("summaries", () => {
  it("say how to list a person's bills", () => {
    const text = summarize("search_people", { people: [{ person_id: "p1", name: "Chris Corry", party: "Republican", chamber: "House of Representatives", legislature: "Washington", district: "14" }] })!;
    expect(text).toContain("- Chris Corry (Republican, House of Representatives, Washington, district 14), person_id p1. Their bills: find_bills with sponsor p1.");
  });

  it("list the ten newest changes on the workspace's bills", () => {
    const events = Array.from({ length: 12 }, (_, i) => ({ type: "hearing.scheduled", occurred_on: "2026-12-14", identifier: `A ${i}`, title: "Data centers" }));
    const text = summarize("recent_events", { events })!;
    expect(text).toContain("12 changes on the workspace's bills; the 10 newest:");
    expect(text).toContain("- Dec 14, 2026, A 0, Data centers: Hearing scheduled");
    expect(text).not.toContain("A 11,");
  });

  it("say a found bill was tabled", () => {
    expect(summarize("search_bills", { bills: [{ identifier: "H.Res. 1690", title: "T", last_action: "Motion to table agreed to" }] })).toContain("It was tabled, so it was not adopted.");
  });
});
