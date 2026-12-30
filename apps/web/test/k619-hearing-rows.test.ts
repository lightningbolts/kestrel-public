// K-619 (decision 0644): the Hearings page drops agenda lines that only restate the committee and
// shows a meeting listed twice once.
import { describe, expect, it } from "vitest";
import { agendaItems, dedupeHearings, restatesCommittee } from "@/lib/hearingRows";

describe("agenda lines that restate the committee", () => {
  it("drops the name again, in any case or with meeting words", () => {
    expect(restatesCommittee("Appropriations meeting", "Appropriations")).toBe(true);
    expect(restatesCommittee("Joint Standing Committee on Education meeting", "Education")).toBe(true);
    expect(restatesCommittee("LEGISLATIVE BUDGET & AUDIT", "Legislative Budget and Audit")).toBe(true);
    expect(restatesCommittee("Joint Budget Committee", "Budget")).toBe(true);
    expect(restatesCommittee("Select Committee on Veterans' Affairs meeting", "Veterans' Affairs Select")).toBe(true);
  });

  it("keeps a line that says more", () => {
    expect(restatesCommittee("Open Hearing: To receive a briefing on the war spillover", "Commission on Security")).toBe(false);
    expect(restatesCommittee("House Legislative Ethics Committee (Immediately upon adjournment of the House)", "Ethics")).toBe(false);
    expect(restatesCommittee(null, "Ethics")).toBe(false);
  });

  it("always keeps a bill", () => {
    const item = (over: object) => ({ billId: null, identifier: null, path: null, title: null, kind: "other", description: null, baseNumber: null, session: null, ...over });
    const kept = agendaItems({
      committeeName: "Education",
      items: [item({ description: "Education meeting" }), item({ billId: "b", identifier: "HB 1", title: "Education" })],
    });
    expect(kept.map((i) => i.identifier)).toEqual(["HB 1"]);
  });
});

describe("a meeting listed twice", () => {
  it("shows once", () => {
    const agendaUrl = "https://www.scstatehouse.gov/agendas/126h16698.pdf";
    const row = { abbr: "sc", startsAt: new Date("2026-12-08T05:00:00Z"), agendaUrl };
    expect(dedupeHearings([row, { ...row }, { ...row, agendaUrl: `${agendaUrl}?2` }])).toHaveLength(2);
    // With no agenda there is nothing to tell two meetings apart, so neither is dropped.
    const bare = { ...row, agendaUrl: null };
    expect(dedupeHearings([bare, { ...bare }])).toHaveLength(2);
  });
});

// K-927: the source lists one meeting at 9:00 and again at 9:01.
describe("near-identical meetings (K-927)", () => {
  const at = (minute: number) => new Date(Date.UTC(2026, 11, 8, 14, minute));
  const item = { billId: "b1", identifier: "HB 1", title: "Water", kind: "public_hearing", description: null, path: null, baseNumber: 1, session: null };
  const row = (minute: number, over: object = {}) => ({
    abbr: "oh", startsAt: at(minute), agendaUrl: null, committeeId: "c1", committeeName: "Health",
    chamberName: "Senate", location: "Room 1", kind: "other", status: "scheduled", items: [item], ...over,
  });

  it("merges rows at most 5 minutes apart with one committee, place, and agenda, keeping the first", () => {
    expect(dedupeHearings([row(0), row(1)])).toEqual([row(0)]);
    expect(dedupeHearings([row(5), row(0)])).toEqual([row(5)]);
    expect(dedupeHearings([row(0), row(0)])).toHaveLength(1);
  });

  it("checks committee, place, and agenda on rows that start at the same instant too", () => {
    const shared = { agendaUrl: "https://example.gov/day.pdf" };
    for (const other of [
      { committeeId: "c2" },
      { committeeId: undefined, committeeName: "Rules" },
      { chamberName: "House" },
      { location: "Room 2" },
      { kind: "public_hearing" },
      { status: "cancelled" },
      { items: [{ ...item, billId: "b2", identifier: "HB 2" }] },
    ]) {
      const first = other.committeeName ? row(0, { ...shared, committeeId: undefined }) : row(0, shared);
      expect(dedupeHearings([first, { ...first, ...other }])).toHaveLength(2);
    }
    // Two spellings of one room do not join meetings with different agendas.
    const spelled = { location: "Committee Room 1" };
    expect(dedupeHearings([row(0, shared), row(0, { ...spelled, agendaUrl: "https://example.gov/b.pdf" })])).toHaveLength(2);
    expect(dedupeHearings([row(0), row(0, { ...spelled, items: [{ ...item, billId: "b2" }] })])).toHaveLength(2);
    // One listing of the same agenda file may leave out the room or the bills.
    expect(dedupeHearings([row(0, shared), row(0, { ...shared, location: null })])).toHaveLength(1);
    expect(dedupeHearings([row(0, { ...shared, items: [] }), row(0, shared)])).toEqual([row(0, shared)]);
  });

  it("never lets a listing with no room join two rooms, in any order", () => {
    const shared = { agendaUrl: "https://example.gov/day.pdf" };
    const none = row(0, { ...shared, location: null });
    const one = row(0, shared);
    const two = row(0, { ...shared, location: "Room 2" });
    for (const rows of [[none, one, two], [none, two, one], [one, none, two], [one, two, none], [two, none, one], [two, one, none]]) {
      expect(dedupeHearings(rows).map((h) => h.location).sort()).toEqual(["Room 1", "Room 2"]);
    }
  });

  it("reads an agenda line's title and description", () => {
    const line = (description: string) => ({ items: [{ ...item, description }] });
    expect(dedupeHearings([row(0, line("Testimony")), row(1, line("Vote"))])).toHaveLength(2);
    expect(dedupeHearings([row(0, line("Vote")), row(1, line("Vote"))])).toHaveLength(1);
  });

  it("leaves every other pair alone", () => {
    for (const other of [
      row(6),
      row(1, { committeeId: "c2" }),
      row(1, { location: "Room 2" }),
      row(1, { items: [] }),
      row(1, { items: [{ ...item, billId: "b2", identifier: "HB 2" }] }),
      row(1, { agendaUrl: "https://example.gov/a.pdf" }),
      row(1, { status: "cancelled" }),
    ]) {
      expect(dedupeHearings([row(0), other])).toHaveLength(2);
    }
    // With no place on file there is nothing to say they are one meeting.
    expect(dedupeHearings([row(0, { location: null }), row(1, { location: null })])).toHaveLength(2);
    // Measured from the row kept, so a chain of meetings does not collapse into one.
    expect(dedupeHearings([row(0), row(4), row(8)])).toHaveLength(2);
  });
});
