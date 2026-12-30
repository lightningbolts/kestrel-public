import { describe, expect, it } from "vitest";
import { eventSource, eventText } from "@/lib/data/activity";

// Decision 0153: an early result from the House Clerk's floor summary names the Clerk, and does
// not say "not yet the official record", because the summary is the House's own record.
describe("House floor results in the activity feed", () => {
  // K-931: the source moved from the action's words to its source line.
  it("names the Clerk's floor summary in the source line", () => {
    const event = {
      type: "action.added",
      dedupeKey: "early:us-house-floor:2026-11-19:final:yes",
      abbr: "us",
      payload: {
        description:
          "On motion to suspend the rules and pass the bill Agreed to by the Yeas and Nays: (2/3 required): 401 - 0 (Roll no. 327).",
        official: true,
        source: "us-house-floor",
        source_label: "House Clerk floor summary",
        early_action_id: "0193",
      },
    };
    expect(eventText(event)).toBe(
      "On motion to suspend the rules and pass the bill Agreed to by the Yeas and Nays: (2/3 required): 401 - 0 (Roll no. 327).",
    );
    expect(eventSource(event)).toBe("Source: House Clerk floor summary");
  });
});
