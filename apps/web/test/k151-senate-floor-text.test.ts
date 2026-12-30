import { describe, expect, it } from "vitest";
import { eventSource, eventText } from "@/lib/data/activity";

// Decision 0244: a result from the Senate's LIS floor activity file names the file, and when it
// corrects a press gallery hint it reads as a correction, though it is itself an early result.
describe("Senate floor activity results in the activity feed", () => {
  const passage = "Passed Senate with an amendment by Yea-Nay Vote. 62 - 33. Record Vote Number: 270";

  // K-931: the source moved from the action's words to its source line.
  it("names the floor activity file in the source line", () => {
    const event = {
      type: "action.added",
      dedupeKey: "early:us-senate-floor:2026-11-19:final:yes",
      abbr: "us",
      payload: {
        description: passage,
        official: true,
        source: "us-senate-floor",
        source_label: "Senate floor activity file",
        early_action_id: "0193",
      },
    };
    expect(eventText(event)).toBe(passage);
    expect(eventSource(event)).toBe("Source: Senate floor activity file");
  });

  it("reads as a correction when it corrects the press gallery", () => {
    const text = eventText({
      type: "action.added",
      dedupeKey: "early-correction:0192",
      abbr: "us",
      payload: {
        description: passage,
        official: true,
        source: "us-senate-floor",
        source_label: "Senate floor activity file",
        early_action_id: "0193",
        corrects: {
          early_action_id: "0192",
          source: "us-senate-press",
          source_label: "Senate Periodical Press Gallery",
          description: "Passed, 61-34: Passage of Cal. #453, H.R.2347",
        },
      },
    });
    expect(text).toBe(
      `Correction: ${passage} (official record; the Senate Periodical Press Gallery had reported: Passed, 61-34: Passage of Cal. #453, H.R.2347)`,
    );
  });
});
