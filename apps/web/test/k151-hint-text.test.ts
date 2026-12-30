import { describe, expect, it } from "vitest";
import { eventSource, eventText } from "@/lib/data/activity";

// Decision 0152: a hint names its source and says it is not yet the official record; the
// official correction of a hint says what the hint had reported.
describe("early floor hints in the activity feed", () => {
  const base = { type: "action.added", dedupeKey: "early:us-senate-press:2026-11-19:final:yes", abbr: "us" };

  // K-931: the source moved from the action's words to its source line.
  it("names the press gallery and says the hint is not official", () => {
    const event = {
      ...base,
      payload: {
        description: "Passed, 62-33: Passage of Cal. #453, H.R.2347",
        official: false,
        source: "us-senate-press",
        source_label: "Senate Periodical Press Gallery",
      },
    };
    expect(eventText(event)).toBe("Passed, 62-33: Passage of Cal. #453, H.R.2347");
    expect(eventSource(event)).toBe("Source: Senate Periodical Press Gallery; not yet the official record");
  });

  it("marks the official correction", () => {
    const text = eventText({
      ...base,
      dedupeKey: "early-correction:1",
      payload: {
        description: "Passed Senate with an amendment by Yea-Nay Vote. 61 - 34.",
        corrects: { source_label: "Senate Periodical Press Gallery", description: "Passed, 62-33: Passage of H.R.2347" },
      },
    });
    expect(text).toMatch(/^Correction: Passed Senate .* had reported: Passed, 62-33/);
  });

  it("leaves an official action as it is", () => {
    expect(eventText({ ...base, payload: { description: "Passed Senate." } })).toBe("Passed Senate.");
  });
});
