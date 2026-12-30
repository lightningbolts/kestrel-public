// K-599 (W5, W6): the Activity view is one table with shared columns and one header, and its
// builder fixes "Moved to to", collapses identical runs, dedupes a version, and heads each day
// "Seen <day>": the day Kestrel saw the events, the feed's own order (decision 0510).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ActivityFeed } from "@/components/ActivityFeed";
import {
  condenseActivity,
  eventText,
  type Activity,
} from "@/lib/data/activity";

function event(over: Partial<Activity>): Activity {
  return {
    eventId: "1",
    type: "action.removed",
    dedupeKey: "removed",
    occurredOn: "2027-02-20",
    detectedAt: new Date("2027-02-21T12:00:00Z"),
    payload: {},
    billId: "b1",
    identifier: "HB 1",
    abbr: "wa",
    title: "Concerning ferries",
    position: "monitor",
    clientName: null,
    voteId: null,
    alerted: false,
    ...over,
  };
}

describe("the activity builder's words", () => {
  it("never doubles the 'to' when a bill moves to the executive", () => {
    // K-633 (decision 0654) adds the stage it moved from, as the email does.
    expect(eventText({ type: "stage.changed", dedupeKey: "passed_origin>to_executive", payload: {}, abbr: "us" })).toBe(
      "Moved to the president (was passed origin chamber)",
    );
    expect(eventText({ type: "stage.changed", dedupeKey: "passed_origin>to_executive", payload: {}, abbr: "wa" })).toBe(
      "Moved to the governor (was passed origin chamber)",
    );
  });

  it("collapses three identical withdrawn actions into one row with a count", () => {
    const rows = condenseActivity([
      event({ eventId: "1" }),
      event({ eventId: "2" }),
      event({ eventId: "3" }),
    ]);
    expect(rows).toHaveLength(1);
    expect(rows[0]!.count).toBe(3);
    expect(eventText(rows[0]!)).toBe("An action was withdrawn from the record");
  });

  it("keeps two different withdrawn actions apart when another bill sits between them", () => {
    const rows = condenseActivity([
      event({ eventId: "1", billId: "a" }),
      event({ eventId: "2", billId: "b" }),
      event({ eventId: "3", billId: "a" }),
    ]);
    expect(rows.map((r) => r.count)).toEqual([1, 1, 1]);
  });

  it("dedupes one version published twice, keeping the dated copy", () => {
    const rows = condenseActivity([
      event({ eventId: "1", type: "version.added", dedupeKey: "https://a", occurredOn: null, payload: { version_label: "Original" } }),
      event({ eventId: "2", type: "version.added", dedupeKey: "https://b", occurredOn: "2027-02-01", payload: { version_label: "Original" } }),
    ]);
    expect(rows).toHaveLength(1);
    expect(rows[0]!.occurredOn).toBe("2027-02-01");
  });
});

describe("the activity day headings", () => {
  it("heads each day with the day it was seen, newest first, and dates a row acted on another day", () => {
    const html = renderToStaticMarkup(
      <ActivityFeed
        events={[
          event({ eventId: "1", occurredOn: "2025-04-30", detectedAt: new Date("2027-02-21T12:00:00Z") }),
          event({ eventId: "2", type: "action.added", occurredOn: "2027-02-20", detectedAt: new Date("2027-02-20T20:00:00Z"), payload: { description: "Passed." } }),
        ]}
        slug="acme"
        paged={false}
        news={new Map()}
      />,
    );
    const headings = [...html.matchAll(/<h2 class="day-rule">([^<]+)<\/h2>/g)].map((m) => m[1]);
    expect(headings).toEqual(["Seen Sunday, Feb 21, 2027", "Seen Saturday, Feb 20, 2027"]);
    // The April 2025 action sits under the day it was seen, with its own date beside it.
    expect(html).toContain('dateTime="2025-04-30"');
  });
});

describe("the Activity view's table", () => {
  const events = [
    event({ eventId: "1", occurredOn: "2027-02-20", detectedAt: new Date("2027-02-20T20:00:00Z"), title: "A very long title ".repeat(20) }),
    event({ eventId: "2", occurredOn: "2027-02-19", detectedAt: new Date("2027-02-19T20:00:00Z"), type: "action.added", payload: { description: "Passed." } }),
  ];

  it("is one table with one shared colgroup and one header", () => {
    const html = renderToStaticMarkup(<ActivityFeed events={events} slug="acme" paged={false} news={new Map()} />);
    expect(html.match(/<table /g)).toHaveLength(1);
    expect(html.match(/<colgroup>/g)).toHaveLength(1);
    // Four, not five: no row here has a client, so that column is left out (K-931).
    expect(html.match(/<col /g)).toHaveLength(4);
    expect(html.match(/<thead>/g)).toHaveLength(1);
    expect(html.match(/class="col-title">Title</g)).toHaveLength(1);
  });

  it("clamps a title to two lines and keeps the full one on hover", () => {
    const html = renderToStaticMarkup(<ActivityFeed events={events} slug="acme" paged={false} news={new Map()} />);
    expect(html).toContain('<span class="feed-title" title="');
  });

  it("uses the same column starts across day groups", () => {
    const html = renderToStaticMarkup(<ActivityFeed events={events} slug="acme" paged={false} news={new Map()} />);
    // Both day groups follow the one colgroup, not their own tables.
    expect(html.match(/<tbody /g)).toHaveLength(2);
    expect(readFileSync(join(__dirname, "..", "app", "styles", "workspace.css"), "utf8")).toMatch(
      /\.t\.feed \{ table-layout: fixed;/,
    );
  });
});
