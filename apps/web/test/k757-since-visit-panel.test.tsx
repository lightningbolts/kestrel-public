// K-757: "Changed since your last visit" reads cleanly. A hearing's date is not labeled "Action",
// a source's "changed" status names the change instead of trailing the room, and the panel is a
// rounded card with plain-weight rows (owner screenshot, 2026-12-10).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SinceLastVisit } from "@/components/SinceLastVisit";
import { eventText } from "@/lib/data/activity";
import { siteCss } from "./k377-css";

const hearing = {
  committee: "Senate Budget and Appropriations",
  starts_at: "2026-12-14T16:00:00Z",
  location: "Committee Room 4, 1st Floor, State House Annex, Trenton, NJ",
  status: "changed",
};

describe("K-757 the since-last-visit panel", () => {
  it("names a changed hearing as changed, with no trailing status", () => {
    const text = eventText({ type: "hearing.scheduled", dedupeKey: "k", payload: hearing, abbr: "nj", timeZone: "America/New_York" });
    expect(text.startsWith("Hearing changed: Senate Budget and Appropriations")).toBe(true);
    expect(text).not.toMatch(/, changed$/);
  });

  it("keeps a real status such as cancelled", () => {
    const text = eventText({ type: "hearing.changed", dedupeKey: "k", payload: { ...hearing, status: "cancelled" }, abbr: "nj", timeZone: "America/New_York" });
    expect(text).toMatch(/, cancelled$/);
  });

  it("does not label a hearing's date as an action, but keeps it for an action", () => {
    const html = renderToStaticMarkup(
      <SinceLastVisit
        timeZone="America/Los_Angeles"
        since="2026-12-02T21:46:00.000Z"
        changes={[
          { id: "2", text: "Hearing changed: Senate Budget", detectedAt: "2026-12-10T22:47:00.000Z", occurredOn: "2026-12-14", type: "hearing.scheduled" },
          { id: "1", text: "Moved to the governor", detectedAt: "2026-12-09T20:00:00.000Z", occurredOn: "2026-12-09", type: "stage.changed" },
        ]}
      />,
    );
    expect(html).not.toContain("Action Dec 14, 2026");
    expect(html).toContain("Action Dec 9, 2026");
  });

  it("draws the panel as a rounded card with plain-weight rows", () => {
    const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
    expect(css).toMatch(/\.since-visit:not\(#_\)\s*\{[^}]*border-radius: 14px;/);
    expect(css).toMatch(/\.since-text\s*\{[^}]*font-weight: 400;/);
    expect(css).not.toMatch(/\.since-visit\s*\{[^}]*border-left:/);
  });
});
