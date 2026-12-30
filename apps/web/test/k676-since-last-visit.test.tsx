import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SinceLastVisit } from "@/components/SinceLastVisit";
import { bellTime } from "@/components/AlertBell";

describe("K-676 what changed since the last visit", () => {
  it("lists each new event with when it was detected", () => {
    const html = renderToStaticMarkup(
      <SinceLastVisit
        timeZone="America/Detroit"
        since="2026-12-07T15:00:00.000Z"
        changes={[
          { id: "2", text: "Moved to the governor", detectedAt: "2026-12-08T19:49:00.000Z", occurredOn: "2026-12-08" },
          { id: "1", text: "New bill text: Enrolled", detectedAt: "2026-12-07T20:00:00.000Z", occurredOn: null },
        ]}
      />,
    );
    expect(html).toContain("Changed since your last visit");
    expect(html).toContain("Moved to the governor");
    expect(html).toContain("New bill text: Enrolled");
    expect(html).toContain("2 changes");
    expect(html).toContain("Action Dec 8, 2026");
  });

  it("draws nothing when nothing is new", () => {
    expect(renderToStaticMarkup(<SinceLastVisit changes={[]} since="2026-12-07T15:00:00.000Z" timeZone="America/Detroit" />)).toBe("");
  });

  it("bell time uses the reader's zone when it is known", () => {
    const item = { on: "2026-12-08", seenAt: "2026-12-08T19:44:00.000Z", timeZone: "America/New_York" };
    expect(bellTime(item)).toContain("2:44 PM EST");
    expect(bellTime(item, "America/Los_Angeles")).toContain("11:44 AM PST");
  });
});
