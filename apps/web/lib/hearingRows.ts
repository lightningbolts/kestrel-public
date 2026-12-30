// The Hearings page's row tidying (K-619, decision 0644): an agenda line that only restates the
// committee's name says nothing, and a source that lists one meeting twice shows it once.
import type { HearingRow } from "@/lib/data/public";

/** Words that name a kind of meeting or body, not what it is about. */
const FILLER = new Set([
  "a", "an", "and", "the", "of", "on", "for", "to", "in",
  "meeting", "meetings", "hearing", "hearings", "committee", "committees", "subcommittee",
  "joint", "standing", "select", "interim", "senate", "house", "assembly", "general", "session",
]);

function words(text: string): string[] {
  return text
    .toLowerCase()
    .replace(/&/g, " and ")
    .replace(/[^a-z0-9' ]+/g, " ")
    .split(/\s+/)
    .map((w) => w.replace(/'s$/, "").replace(/'/g, ""))
    .filter((w) => w && !FILLER.has(w));
}

/**
 * True when an agenda line with no bill only names the committee again: "Appropriations meeting"
 * under Appropriations, "Joint Standing Committee on Education meeting" under Education,
 * "LEGISLATIVE BUDGET & AUDIT" under Legislative Budget and Audit.
 */
export function restatesCommittee(text: string | null, committee: string | null): boolean {
  if (!text || !committee) return false;
  const said = words(text);
  if (said.length === 0) return true;
  const name = new Set(words(committee));
  return said.every((w) => name.has(w));
}

/** The agenda lines worth showing: every bill, and any other line that says more than the name. */
export function agendaItems(h: Pick<HearingRow, "items" | "committeeName">): HearingRow["items"] {
  return h.items.filter((i) => i.billId || i.identifier || !restatesCommittee(i.title ?? i.description, h.committeeName));
}

/** Only normalize room wording around a room number. Keep building names and other qualifiers. */
function roomKey(location: string) {
  return location.toLowerCase().replace(/\b(?:committee|hearing)\s+room\b/g, "room")
    .replace(/[\s()\-]+/g, " ").trim();
}

type Meeting = Pick<HearingRow, "abbr" | "startsAt" | "agendaUrl"> & Partial<HearingRow>;

/** The furthest apart two listings of one meeting start (K-927). */
const SAME_MEETING_MS = 5 * 60_000;

/** The agenda's lines in one order, so two listings of them compare. */
function agendaLines(h: Meeting): string[] {
  return (h.items ?? []).map((i) => JSON.stringify([i.billId, i.identifier, i.kind, i.title, i.description])).sort();
}

/** Everything but the start that two listings of one meeting share, or null when too little is known. */
function meetingKey(h: Meeting): string | null {
  if (!h.location || !(h.committeeId || h.committeeName)) return null;
  return JSON.stringify([h.abbr, h.committeeId ?? h.committeeName, h.chamberName, h.kind, h.status, roomKey(h.location), h.agendaUrl, agendaLines(h)]);
}

export function dedupeHearings<T extends Meeting>(rows: T[]): T[] {
  const kept = new Map<string, number[]>();
  return exactDedupe(rows).filter((h) => {
    const key = meetingKey(h);
    if (!key) return true;
    const start = new Date(h.startsAt).getTime();
    const starts = kept.get(key) ?? [];
    if (starts.some((s) => Math.abs(s - start) <= SAME_MEETING_MS)) return false;
    kept.set(key, [...starts, start]);
    return true;
  });
}

/** True when both listings say something and it differs. One that says nothing does not differ. */
function differ(a: string | null | undefined, b: string | null | undefined): boolean {
  return Boolean(a && b && a !== b);
}

/**
 * Two listings with one start are one meeting when they share an agenda file, or one committee and a
 * room written two ways. Never when both name a committee, chamber, kind, status, room, agenda file,
 * or agenda lines and those differ. One source may leave the room or the lines out of a second listing.
 */
function sameListing(a: Meeting, b: Meeting): boolean {
  if (
    differ(a.committeeId, b.committeeId) ||
    (!(a.committeeId && b.committeeId) && differ(a.committeeName, b.committeeName)) ||
    differ(a.chamberName, b.chamberName) ||
    differ(a.kind, b.kind) ||
    differ(a.status, b.status) ||
    differ(a.location && roomKey(a.location), b.location && roomKey(b.location)) ||
    differ(a.agendaUrl, b.agendaUrl) ||
    (Boolean(a.items?.length && b.items?.length) && differ(agendaLines(a).join(), agendaLines(b).join()))
  ) {
    return false;
  }
  if (a.agendaUrl && a.agendaUrl === b.agendaUrl) return true;
  const committee = a.committeeId ?? a.committeeName;
  return Boolean(
    committee && committee === (b.committeeId ?? b.committeeName) &&
      a.location && b.location && a.location !== b.location &&
      a.chamberName === b.chamberName && a.kind === b.kind && a.status === b.status,
  );
}

/**
 * One start: keeps one listing of each meeting, the one that says the most. A listing joins a meeting
 * only when it agrees with every listing already in it, so one with no room cannot join two rooms.
 */
function exactDedupe<T extends Meeting>(rows: T[]): T[] {
  const score = (h: T) => (h.agendaUrl ? 16 : 0) + (h.items?.length ? 8 : 0) + (h.location ? 4 : 0) +
    (h.committeeId || h.committeeName ? 2 : 0) + (h.chamberName ? 1 : 0);
  const starts = new Map<string, { at: number; listings: T[] }[]>();
  const out: T[] = [];
  for (const h of rows) {
    const start = JSON.stringify([h.abbr, new Date(h.startsAt).toISOString()]);
    const here = starts.get(start) ?? [];
    const meeting = here.find((m) => m.listings.every((l) => sameListing(l, h)));
    if (!meeting) {
      starts.set(start, [...here, { at: out.length, listings: [h] }]);
      out.push(h);
      continue;
    }
    meeting.listings.push(h);
    if (score(h) > score(out[meeting.at]!)) out[meeting.at] = h;
  }
  return out;
}
