// K-633 (decision 0654): an alert says exactly what changed, in the email's words, and the bell shows
// when Kestrel saw it with the time of day in the legislature's own zone. The payloads are real ones
// from production on 2026-12-07.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { eventText } from "@/lib/data/activity";
import { BellBody, bellTime } from "@/components/AlertBell";
import { BELL_COPY, type InboxItem } from "@/lib/inboxKinds";

const say = (type: string, payload: Record<string, unknown>, extra: { dedupeKey?: string; abbr?: string; timeZone?: string } = {}) =>
  eventText({ type, payload, dedupeKey: extra.dedupeKey ?? "", abbr: extra.abbr ?? "wa", timeZone: extra.timeZone });

describe("an alert says exactly what changed (K-633)", () => {
  it("names the stage a bill left", () => {
    expect(say("stage.changed", {}, { dedupeKey: "in_committee>passed_committee", abbr: "nj" })).toBe("Moved to passed committee (was in committee)");
  });

  it("names the motion and its Aye and Nay totals", () => {
    const counts = { nay: 43, yea: 51, present: 0, "not voting": 6 };
    expect(say("vote.recorded", { motion: "On the Resolution S.Res. 979", counts }, { abbr: "us" })).toBe("On the Resolution S.Res. 979, 51 Aye to 43 Nay");
    expect(say("vote.recorded", {})).toBe("Roll call vote");
  });

  it("names the hearing's committee, its time in the legislature's zone, the room, and a status", () => {
    const p = { committee: "Children and Human Services", starts_at: "2026-12-08T09:30:00-05:00", location: "Room 121", status: "scheduled" };
    expect(say("hearing.scheduled", p, { abbr: "oh", timeZone: "America/New_York" })).toBe(
      "Hearing scheduled: Children and Human Services, Dec 8, 2026, 9:30 AM EST, Room 121",
    );
    expect(say("hearing.changed", { ...p, status: "cancelled" }, { timeZone: "America/New_York" })).toBe(
      "Hearing changed: Children and Human Services, Dec 8, 2026, 9:30 AM EST, Room 121, cancelled",
    );
    expect(say("hearing.changed", { ...p, removed: true }, { timeZone: "America/New_York" })).toMatch(/^Taken off a hearing agenda: /);
  });

  it("names the sponsor, the text version, and the fiscal note", () => {
    expect(say("sponsor.changed", { kind: "primary", name: "Stratton, Keven J.", change: "add" })).toBe("Sponsor added: Stratton, Keven J.");
    expect(say("sponsor.changed", { name: "Lee, Ana", change: "remove" })).toBe("Sponsor removed: Lee, Ana");
    expect(say("version.added", { version_label: "Introduced" })).toBe("New bill text: Introduced");
    expect(say("fiscal_note.added", { status: "final", amendment: "H-2" })).toBe("Final fiscal note published on amendment H-2");
    expect(say("fiscal_note.added", {})).toBe("Fiscal note published");
  });

  it("names a session law's date and sections", () => {
    expect(say("law.effective", { on_date: "2027-07-01", whole_act: true, except_sections: [4] })).toBe("Takes effect Jul 1, 2027: the act, except section 4");
    expect(say("law.expires", { on_date: "2035-06-30", sections: [3, 5] })).toBe("Expires Jun 30, 2035: sections 3 and 5");
  });
});

describe("the bell shows when Kestrel saw the change (K-633)", () => {
  const item: InboxItem = {
    id: "1",
    workspace: "Cascade Strategies",
    slug: "cascade",
    billId: "b1",
    identifier: "HB 885",
    title: "Child care",
    text: "Hearing scheduled: Children and Human Services, Dec 8, 2026, 9:30 AM EST, Room 121",
    on: "2026-12-07",
    actedOn: "2026-12-07",
    seenAt: "2026-12-07T20:42:00.000Z",
    timeZone: "America/New_York",
    read: false,
  };

  it("gives the time of day in the legislature's zone", () => {
    expect(bellTime(item)).toBe(`${BELL_COPY.seen} Dec 7, 2026, 3:42 PM EST`);
  });

  it("puts the legislature's own date first when it acted on another day", () => {
    expect(bellTime({ ...item, actedOn: "2026-12-04" })).toBe(`${BELL_COPY.acted} Dec 4, 2026 · ${BELL_COPY.seen} Dec 7, 2026, 3:42 PM EST`);
  });

  it("falls back to the date for an entry cached before this change", () => {
    expect(bellTime({ on: "2026-12-07" })).toBe("Dec 7, 2026");
  });

  it("renders the time in a <time> element under the full text", () => {
    const html = renderToStaticMarkup(<BellBody entry={{ items: [item], unread: 1, at: 0 }} failed={false} onRetry={() => {}} onFollow={() => {}} />);
    expect(html).toContain("Room 121");
    expect(html).toContain(`<time dateTime="2026-12-07T20:42:00.000Z">${BELL_COPY.seen} Dec 7, 2026, 3:42 PM EST</time>`);
  });
});
