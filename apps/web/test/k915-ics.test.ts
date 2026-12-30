// K-915: the pure RFC 5545 hearing generator and the public /api/hearings/[id]/ics route.
import { describe, expect, it, beforeEach, vi } from "vitest";
import {
  buildHearingIcs,
  escapeIcsText,
  foldIcsLine,
  formatIcsDate,
  formatIcsLocal,
  formatIcsUtc,
} from "@/lib/ics";

const rowState = vi.hoisted(() => ({ row: null as Record<string, unknown> | null }));

vi.mock("@/lib/data/public", async (orig) => {
  const real = await orig<typeof import("@/lib/data/public")>();
  return {
    ...real,
    withPublic: async (read: (client: unknown) => Promise<unknown>) =>
      read({
        query: async () => ({ rows: rowState.row ? [rowState.row] : [] }),
      }),
  };
});

import { GET } from "@/app/api/hearings/[id]/ics/route";
import { PUBLIC_ROUTES, gate, isPublic, isPublicPath } from "@/lib/route";
import { memoryLimiter } from "@/lib/ratelimit";
import { hearingTimeKnown } from "@/lib/data/public";

const ID = "01900000-0000-7000-8000-00000000c001";
const TZ = "America/Los_Angeles";

describe("ics text escaping, folding, dates, and times", () => {
  it("escapes commas, semicolons, backslashes, and newlines for RFC 5545 TEXT", () => {
    expect(escapeIcsText("A, B; C\\D\r\nE\nF")).toBe("A\\, B\\; C\\\\D\\nE\\nF");
  });

  it("folds lines at 75 octets without splitting a multi-byte character", () => {
    const line = `DESCRIPTION:${"é".repeat(90)}${"😀".repeat(12)}`;
    const folded = foldIcsLine(line);
    const lines = folded.split("\r\n");
    expect(lines.length).toBeGreaterThan(2);
    for (const part of lines) expect(new TextEncoder().encode(part).length).toBeLessThanOrEqual(75);
    expect(lines.slice(1).every((part) => part.startsWith(" "))).toBe(true);
    expect(lines.map((part) => (part.startsWith(" ") ? part.slice(1) : part)).join("")).toBe(line);
    // A short line is untouched.
    expect(foldIcsLine("SUMMARY:House Finance")).toBe("SUMMARY:House Finance");
  });

  it("formats UTC timestamps, local wall-clock times, and local dates across daylight-saving changes", () => {
    const at = new Date("2026-01-15T18:00:00Z");
    expect(formatIcsLocal(at, TZ)).toBe("20260115T100000");
    expect(formatIcsLocal(at, "America/New_York")).toBe("20260115T130000");
    expect(formatIcsUtc(new Date("2026-01-15T18:00:07Z"))).toBe("20260115T180007Z");
    expect(formatIcsDate(at, TZ)).toBe("20260115");
    // Spring forward in Los Angeles: 2026-03-08 02:00 PST becomes 03:00 PDT.
    expect(formatIcsLocal(new Date("2026-03-08T09:30:00Z"), TZ)).toBe("20260308T013000");
    expect(formatIcsLocal(new Date("2026-03-08T10:30:00Z"), TZ)).toBe("20260308T033000");
    // Fall back: 2026-11-01 02:00 PDT becomes 01:00 PST.
    expect(formatIcsLocal(new Date("2026-11-01T08:30:00Z"), TZ)).toBe("20261101T013000");
    expect(formatIcsLocal(new Date("2026-11-01T09:30:00Z"), TZ)).toBe("20261101T013000");
  });

  it("recognizes the local-midnight sentinel as an unknown hearing time in winter and summer", () => {
    expect(hearingTimeKnown(new Date("2026-02-10T08:00:00Z"), TZ)).toBe(false);
    expect(hearingTimeKnown(new Date("2026-07-15T07:00:00Z"), TZ)).toBe(false);
    expect(hearingTimeKnown(new Date("2026-02-10T18:00:00Z"), TZ)).toBe(true);
  });
});

describe("buildHearingIcs", () => {
  const base = {
    id: ID,
    title: "House Finance, Budget; & Tax\\Committee",
    startsAt: "2026-01-15T18:00:00Z",
    timeZone: TZ,
  };

  it("defaults a nullable end time to one hour after the start, omits a null location, uses UTC, and has a stable UID", () => {
    const ics = buildHearingIcs(
      { ...base, endsAt: null, location: null, status: "scheduled" },
      { now: new Date("2026-01-01T12:00:00Z") },
    );
    expect(ics).toContain("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n");
    expect(ics).toContain(`UID:hearing-${ID}@kestrel\r\n`);
    expect(ics).toContain("DTSTAMP:20260101T120000Z\r\n");
    expect(ics).toContain("DTSTART:20260115T180000Z\r\n");
    expect(ics).toContain("DTEND:20260115T190000Z\r\n");
    expect(ics).not.toContain("TZID");
    expect(ics).not.toContain("VTIMEZONE");
    expect(ics).not.toContain("X-WR-TIMEZONE");
    expect(ics).toContain("SUMMARY:House Finance\\, Budget\\; & Tax\\\\Committee\r\n");
    expect(ics).not.toContain("LOCATION:");
    expect(ics).toContain("STATUS:CONFIRMED\r\n");
    expect(ics).toContain("SEQUENCE:0\r\n");
    expect(ics.endsWith("\r\n")).toBe(true);
  });

  it("keeps an explicit end time, escapes a location and description, folds long lines, and marks cancellation", () => {
    const ics = buildHearingIcs(
      {
        ...base,
        endsAt: "2026-01-15T19:30:00Z",
        location: "House Hearing Room A,\nSecond Floor; Olympia",
        description: `Agenda: ${"very long agenda ".repeat(20)}`,
        status: "cancelled",
        url: "https://example.test/signin?hearing=abc",
      },
      { now: new Date("2026-01-01T12:00:00Z") },
    );
    expect(ics).toContain("DTEND:20260115T193000Z");
    expect(ics).toContain("LOCATION:House Hearing Room A\\,\\nSecond Floor\\; Olympia");
    expect(ics).toContain("STATUS:CANCELLED");
    expect(ics).toContain("URL:https://example.test/signin?hearing=abc");
    for (const line of ics.split("\r\n")) {
      expect(new TextEncoder().encode(line).length).toBeLessThanOrEqual(75);
    }
  });

  it("bumps SEQUENCE for a changed hearing and writes summer UTC times across daylight-saving changes", () => {
    const winter = buildHearingIcs({
      ...base,
      startsAt: "2026-03-07T16:00:00Z",
      status: "scheduled",
    });
    expect(winter).toContain("DTSTART:20260307T160000Z");
    expect(winter).toContain("SEQUENCE:0");
    const summer = buildHearingIcs({
      ...base,
      startsAt: "2026-07-15T17:00:00Z",
      status: "changed",
    });
    expect(summer).toContain("DTSTART:20260715T170000Z");
    expect(summer).toContain("DTEND:20260715T180000Z");
    expect(summer).toContain("STATUS:CONFIRMED");
    expect(summer).toContain("SEQUENCE:1");
    const afterChange = buildHearingIcs({
      ...base,
      startsAt: "2026-03-09T15:00:00Z",
      status: "changed",
    });
    expect(afterChange).toContain("DTSTART:20260309T150000Z");
    expect(afterChange).toContain("DTEND:20260309T160000Z");
  });

  it("writes an unknown-time hearing as a date-only VALUE=DATE event with a posted-time note, not midnight", () => {
    const winter = buildHearingIcs({
      ...base,
      startsAt: "2026-02-10T08:00:00Z",
      dateOnly: true,
      status: "scheduled",
    });
    expect(winter).toContain("DTSTART;VALUE=DATE:20260210\r\n");
    expect(winter).toContain("DTEND;VALUE=DATE:20260211\r\n");
    expect(winter).not.toContain("DTSTART:20260210T");
    expect(winter).not.toContain("TZID");
    expect(winter).toContain("DESCRIPTION:Time not posted.");
    const summer = buildHearingIcs({
      ...base,
      startsAt: "2026-07-15T07:00:00Z",
      dateOnly: true,
    });
    expect(summer).toContain("DTSTART;VALUE=DATE:20260715\r\n");
    expect(summer).toContain("DTEND;VALUE=DATE:20260716\r\n");
  });

  it("keeps a monotonic sequence through reschedules and a cancellation when the persisted revision is passed", () => {
    const revisions = [
      { status: "scheduled", sequence: 10 },
      { status: "changed", sequence: 11 },
      { status: "changed", sequence: 12 },
      { status: "cancelled", sequence: 13 },
    ] as const;
    const sequences = revisions.map(({ status, sequence }) => {
      const ics = buildHearingIcs({ ...base, status, sequence });
      expect(ics).toContain(`UID:hearing-${ID}@kestrel`);
      if (status === "cancelled") expect(ics).toContain("STATUS:CANCELLED");
      return Number(ics.match(/SEQUENCE:(\d+)/)?.[1]);
    });
    expect(sequences).toEqual([10, 11, 12, 13]);
  });
});

describe("GET /api/hearings/[id]/ics", () => {
  const row = (over: Record<string, unknown> = {}) => ({
    id: ID,
    sourceKey: "WT 1",
    kind: "committee",
    startsAt: new Date("2026-02-10T18:00:00Z"),
    endsAt: null,
    location: null,
    status: "scheduled",
    agendaUrl: null,
    chamberName: "House",
    committeeName: "Finance",
    jurisdictionName: "Washington",
    timeZone: TZ,
    abbr: "wa",
    testimonyPattern: "https://app.leg.wa.gov/csi/SignIn/{hearing}",
    items: [{ identifier: "HB 1427", title: "Housing", kind: "public_hearing", description: null }],
    revision: "10",
    ...over,
  });

  beforeEach(() => {
    rowState.row = null;
  });

  it("is registered public and opens without a session", async () => {
    expect(isPublic(GET)).toBe(true);
    expect(PUBLIC_ROUTES).toContain("/api/hearings/[id]/ics");
    expect(isPublicPath(`/api/hearings/${ID}/ics`)).toBe(true);
    const res = await gate(
      { pathname: `/api/hearings/${ID}/ics`, sessionUserId: null, ip: "198.51.100.10", wantsJson: false },
      memoryLimiter(),
    );
    expect(res).toBeNull();
  });

  it("returns a text/calendar attachment with UTC times, default end, official testimony URL, and agenda description", async () => {
    rowState.row = row();
    const res = await GET(new Request(`http://localhost/api/hearings/${ID}/ics`), { params: Promise.resolve({ id: ID }) });
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("text/calendar; charset=utf-8");
    expect(res.headers.get("content-disposition")).toBe(`attachment; filename="hearing-${ID}.ics"`);
    const body = await res.text();
    expect(body).toContain(`UID:hearing-${ID}@kestrel`);
    expect(body).toContain("DTSTART:20260210T180000Z");
    expect(body).toContain("DTEND:20260210T190000Z");
    expect(body).not.toContain("TZID");
    expect(body).toContain("SUMMARY:Finance");
    expect(body).not.toContain("LOCATION:");
    expect(body).toContain("URL:https://app.leg.wa.gov/csi/SignIn/WT%201");
    expect(body).toContain("- HB 1427: Housing");
    expect(body).toContain("SEQUENCE:10");
  });

  it("marks a cancelled hearing and uses a nullable location when present", async () => {
    rowState.row = row({ status: "cancelled", location: "Room 1, Capitol; Olympia", endsAt: new Date("2026-02-10T20:00:00Z") });
    const res = await GET(new Request(`http://localhost/api/hearings/${ID}/ics`), { params: Promise.resolve({ id: ID }) });
    expect(res.status).toBe(200);
    const body = await res.text();
    expect(body).toContain("STATUS:CANCELLED");
    expect(body).toContain("LOCATION:Room 1\\, Capitol\\; Olympia");
    expect(body).toContain("DTEND:20260210T200000Z");
  });

  it("emits a date-only event for a hearing whose time is unknown", async () => {
    rowState.row = row({ startsAt: new Date("2026-02-10T08:00:00Z") });
    const res = await GET(new Request(`http://localhost/api/hearings/${ID}/ics`), { params: Promise.resolve({ id: ID }) });
    expect(res.status).toBe(200);
    const body = await res.text();
    expect(body).toContain("DTSTART;VALUE=DATE:20260210");
    expect(body).toContain("DTEND;VALUE=DATE:20260211");
    expect(body).not.toContain("DTSTART:20260210T");
    const unfolded = body.replace(/\r\n /g, "");
    expect(unfolded).toMatch(/DESCRIPTION:[^\r]*Time not posted\./);
  });

  it("derives a monotonic sequence from the hearing's persisted revision through changes and cancellation", async () => {
    const revisions = [
      { status: "scheduled", revision: "21" },
      { status: "changed", revision: "22" },
      { status: "changed", revision: "23" },
      { status: "cancelled", revision: "24" },
    ];
    const sequences: number[] = [];
    for (const over of revisions) {
      rowState.row = row(over);
      const res = await GET(new Request(`http://localhost/api/hearings/${ID}/ics`), { params: Promise.resolve({ id: ID }) });
      expect(res.status).toBe(200);
      const body = await res.text();
      expect(body).toContain(`UID:hearing-${ID}@kestrel`);
      if (over.status === "cancelled") expect(body).toContain("STATUS:CANCELLED");
      sequences.push(Number(body.match(/SEQUENCE:(\d+)/)?.[1]));
    }
    expect(sequences).toEqual([21, 22, 23, 24]);
    expect(sequences).toEqual([...sequences].sort((a, b) => a - b));
  });

  it("answers 404 for an invalid UUID and for an unknown hearing", async () => {
    rowState.row = row();
    const bad = await GET(new Request("http://localhost/api/hearings/not-a-uuid/ics"), {
      params: Promise.resolve({ id: "not-a-uuid" }),
    });
    expect(bad.status).toBe(404);
    rowState.row = null;
    const missing = await GET(new Request(`http://localhost/api/hearings/${ID}/ics`), {
      params: Promise.resolve({ id: ID }),
    });
    expect(missing.status).toBe(404);
  });
});
