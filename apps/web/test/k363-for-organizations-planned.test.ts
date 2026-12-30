// K-363 (decision 0078, section 10 and "Before and after" items 2 to 5): /for-organizations never
// sells an unbuilt feature as live, and its feature lines use the decision's approved wording.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const page = readFileSync(join(__dirname, "../app/(public)/for-organizations/page.tsx"), "utf8");

describe("/for-organizations copy (K-363)", () => {
  it("labels passage odds, timing and vote predictions as planned, not included", () => {
    expect(page).toContain("We’re planning to add passage odds, timing, and vote predictions after the 2027 pilot.");
    expect(page).not.toContain("passage odds and timing, vote predictions");
  });

  it("uses decision 0078's wording for alerts, and no internal terms", () => {
    expect(page).toContain("You get email and Slack alerts whenever a bill you’re tracking moves, without duplicate notices.");
    for (const internal of ["from one event per change", "tables we compute ahead of time", "built on our servers"]) {
      expect(page).not.toContain(internal);
    }
  });
});
