// K-452 (decision 0510): the workspace feeds' day headings run newest first. The feeds are read
// newest detection first; the headings used to come from the legislative date, so events Kestrel
// read late (an April 2025 vote detected on December 2, 2026) drew their own old headings above
// the last week's, as in the owner's screenshot: Apr 30 2025, Apr 8 2025, Apr 2 2025, then
// Nov 22 2026. The heading now follows the order's own key, and the row carries the acted date.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ActivityFeed } from "@/components/ActivityFeed";
import type { Activity } from "@/lib/data/activity";
import { actedOn, dayOf, feedDays } from "@/lib/feedDays";

function event(id: number, detectedAt: string, occurredOn: string | null): Activity {
  return {
    eventId: String(id),
    type: "vote.recorded",
    dedupeKey: `v${id}`,
    occurredOn,
    detectedAt: new Date(detectedAt),
    payload: {},
    billId: `b${id}`,
    identifier: `HB ${1000 + id}`,
    abbr: "wa",
    title: `Bill ${id}`,
    position: null,
    clientName: null,
    voteId: null,
    alerted: false,
  } as unknown as Activity;
}

// The screenshot's feed, in the order the query returns it (detected_at desc).
const FEED = [
  event(6, "2026-12-02T18:00:00Z", "2025-04-30"),
  event(5, "2026-12-02T17:59:00Z", "2025-04-08"),
  event(4, "2026-12-02T17:58:00Z", "2025-04-02"),
  event(3, "2026-11-22T20:00:00Z", "2026-11-22"),
  event(2, "2026-11-22T19:00:00Z", null),
  // 11:30 PM Pacific on November 21 is already November 22 in UTC.
  event(1, "2026-11-22T07:30:00Z", "2026-11-21"),
];

const headings = (html: string) => [...html.matchAll(/<h2 class="day-rule">([^<]+)<\/h2>/g)].map((m) => m[1]);

describe("feed day headings", () => {
  it("follow the feed's own order, newest first, with each day once", () => {
    const days = feedDays(FEED).map((d) => d.day);
    expect(days).toEqual(["2026-12-02", "2026-11-22", "2026-11-21"]);
    expect([...days].sort().reverse()).toEqual(days);
    expect(new Set(days).size).toBe(days.length);
  });

  it("take the detection day in Kestrel's time zone, not UTC", () => {
    expect(dayOf(new Date("2026-11-22T07:30:00Z"))).toBe("2026-11-21");
    expect(dayOf(new Date("2026-11-22T08:30:00Z"))).toBe("2026-11-22");
  });

  it("put the legislature's date in the row only when it is another day", () => {
    expect(actedOn("2025-04-30", "2026-12-02")).toBe("2025-04-30");
    expect(actedOn("2026-12-02", "2026-12-02")).toBeNull();
    expect(actedOn(null, "2026-12-02")).toBeNull();
  });

  it("draws the Activity view's headings in order, and the old votes' own dates in their rows", () => {
    const html = renderToStaticMarkup(<ActivityFeed events={FEED} slug="acme" paged={false} news={new Map()} />);
    // Each heading says it is the day Kestrel saw the events (K-599, audit W6).
    expect(headings(html)).toEqual(["Seen Wednesday, Dec 2, 2026", "Seen Sunday, Nov 22, 2026", "Seen Saturday, Nov 21, 2026"]);
    expect(html).toContain('<time dateTime="2025-04-30">Apr 30, 2025</time>');
    expect(html).toContain('<time dateTime="2025-04-02">Apr 2, 2025</time>');
    // Acted on the heading's day: no date in the row.
    expect(html).not.toContain('dateTime="2026-11-22"');
  });

  it("is the one grouping both feeds use", () => {
    const root = join(__dirname, "..");
    for (const f of ["components/ActivityFeed.tsx", "app/w/[ws]/people/page.tsx"]) {
      const src = readFileSync(join(root, f), "utf8");
      expect(src).toContain("feedDays(");
      expect(src).not.toMatch(/occurredOn \?\? new Date/);
    }
  });
});
