// A public hearing as an RFC 5545 calendar file (K-915; T14 items 3-4 and T16 item 4).
// Pure and dependency-free: the route reads the hearing, this module writes the text. Timed events
// are written in UTC with the trailing Z, so no VTIMEZONE component is required (RFC 5545 section
// 3.2.19). A hearing whose source gave no time (the local-midnight sentinel) is a date-only
// VALUE=DATE event instead of a midnight appointment. Line endings are CRLF, text values are
// escaped per RFC 5545 section 3.3.11, and every content line is folded at 75 octets on a UTF-8
// character boundary (section 3.1).

export type IcsHearing = {
  /** The hearing's id; the UID is stable across updates: hearing-<id>@kestrel. */
  id: string;
  /** The committee or hearing title (SUMMARY). */
  title: string;
  startsAt: Date | string;
  /** Null or absent defaults to one hour after the start for a timed event (core.hearings.ends_at is nullable). */
  endsAt?: Date | string | null;
  /** The jurisdiction's IANA zone, such as America/Los_Angeles. */
  timeZone: string;
  /** True when the source gave only a date: emits a date-only VALUE=DATE event, not a timed one. */
  dateOnly?: boolean;
  /** Null or absent leaves LOCATION off the event (core.hearings.location is nullable). */
  location?: string | null;
  /** core.hearings.status: scheduled, changed, cancelled, or held. */
  status?: string | null;
  /** The official testimony URL, agenda URL, or public hearing page (URL). */
  url?: string | null;
  description?: string | null;
  /**
   * The persisted monotonic revision (the hearing's last ingest run id in the route). Leaving it
   * out falls back to 1 for a changed hearing and 0 otherwise; callers with history pass it.
   */
  sequence?: number;
};

export type IcsBuildOptions = {
  /** The DTSTAMP moment; tests pass a fixed time. */
  now?: Date;
};

/** Escape a TEXT value: backslash, semicolon, comma, and newlines (RFC 5545 section 3.3.11). */
export function escapeIcsText(value: string): string {
  return value
    .replace(/\\/g, "\\\\")
    .replace(/\r\n|\r|\n/g, "\\n")
    .replace(/;/g, "\\;")
    .replace(/,/g, "\\,");
}

const encoder = new TextEncoder();

/**
 * Fold one content line at 75 octets (RFC 5545 section 3.1). Continuation lines begin with one
 * space, which counts toward their 75 octets, and a multi-byte UTF-8 character is never split.
 */
export function foldIcsLine(line: string): string {
  if (encoder.encode(line).length <= 75) return line;
  const out: string[] = [];
  let current = "";
  let octets = 0;
  for (const char of line) {
    const size = encoder.encode(char).length;
    if (octets + size > 75) {
      out.push(current);
      current = ` ${char}`;
      octets = 1 + size;
    } else {
      current += char;
      octets += size;
    }
  }
  out.push(current);
  return out.join("\r\n");
}

function zonedParts(date: Date, timeZone: string) {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === type)?.value ?? "00";
  return {
    year: part("year"),
    month: part("month"),
    day: part("day"),
    hour: part("hour"),
    minute: part("minute"),
    second: part("second"),
  };
}

/** Local date as YYYYMMDD in `timeZone` (for a date-only VALUE=DATE event). */
export function formatIcsDate(date: Date, timeZone: string): string {
  const p = zonedParts(date, timeZone);
  return `${p.year}${p.month}${p.day}`;
}

/** Local date-time as YYYYMMDDTHHMMSS in `timeZone` (wall clock, no zone suffix). */
export function formatIcsLocal(date: Date, timeZone: string): string {
  const p = zonedParts(date, timeZone);
  return `${p.year}${p.month}${p.day}T${p.hour}${p.minute}${p.second}`;
}

/** UTC date-time as YYYYMMDDTHHMMSSZ. */
export function formatIcsUtc(date: Date): string {
  const iso = date.toISOString();
  return `${iso.slice(0, 4)}${iso.slice(5, 7)}${iso.slice(8, 10)}T${iso.slice(11, 13)}${iso.slice(14, 16)}${iso.slice(17, 19)}Z`;
}

/** The calendar day after YYYYMMDD (a DATE-valued DTEND is exclusive in RFC 5545). */
function nextIcsDate(day: string): string {
  const year = Number(day.slice(0, 4));
  const month = Number(day.slice(4, 6));
  const date = Number(day.slice(6, 8));
  const next = new Date(Date.UTC(year, month - 1, date + 1));
  return `${String(next.getUTCFullYear()).padStart(4, "0")}${String(next.getUTCMonth() + 1).padStart(2, "0")}${String(next.getUTCDate()).padStart(2, "0")}`;
}

/**
 * Build the complete VCALENDAR for one hearing. A timed event writes UTC DTSTART and DTEND (a
 * missing end time defaults to one hour after the start). A date-only event writes VALUE=DATE
 * DTSTART and the next day as DTEND, and says in DESCRIPTION that the time was not posted. A
 * missing location is left out entirely. A cancelled hearing carries STATUS:CANCELLED, and the
 * caller's persisted monotonic revision (or 1 for a changed hearing when none is supplied) sets
 * SEQUENCE so calendar clients replace the earlier copy under the same UID.
 */
export function buildHearingIcs(hearing: IcsHearing, options: IcsBuildOptions = {}): string {
  const startsAt = new Date(hearing.startsAt);
  const endsAt = hearing.endsAt ? new Date(hearing.endsAt) : new Date(startsAt.getTime() + 60 * 60 * 1000);
  const timeZone = hearing.timeZone || "UTC";
  const statusWord = String(hearing.status ?? "scheduled").toLowerCase();
  const status = statusWord === "cancelled" ? "CANCELLED" : "CONFIRMED";
  const sequence = hearing.sequence ?? (statusWord === "changed" ? 1 : 0);
  const dateOnly = Boolean(hearing.dateOnly);
  const lines: string[] = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//Kestrel//Public Hearings//EN",
    "CALSCALE:GREGORIAN",
    "METHOD:PUBLISH",
    "BEGIN:VEVENT",
    `UID:hearing-${hearing.id}@kestrel`,
    `DTSTAMP:${formatIcsUtc(options.now ?? new Date())}`,
  ];
  if (dateOnly) {
    const day = formatIcsDate(startsAt, timeZone);
    lines.push(`DTSTART;VALUE=DATE:${day}`, `DTEND;VALUE=DATE:${nextIcsDate(day)}`);
  } else {
    lines.push(`DTSTART:${formatIcsUtc(startsAt)}`, `DTEND:${formatIcsUtc(endsAt)}`);
  }
  lines.push(`SUMMARY:${escapeIcsText(hearing.title || "Hearing")}`);
  if (hearing.location && hearing.location.trim()) {
    lines.push(`LOCATION:${escapeIcsText(hearing.location.trim())}`);
  }
  const description = [hearing.description?.trim(), dateOnly ? "Time not posted." : ""]
    .filter((part): part is string => Boolean(part && part.trim()))
    .join("\n");
  if (description) {
    lines.push(`DESCRIPTION:${escapeIcsText(description)}`);
  }
  if (hearing.url && hearing.url.trim()) {
    lines.push(`URL:${hearing.url.trim().replace(/[\r\n]+/g, "")}`);
  }
  lines.push(`STATUS:${status}`, `SEQUENCE:${sequence}`, "TRANSP:OPAQUE", "END:VEVENT", "END:VCALENDAR");
  return `${lines.map(foldIcsLine).join("\r\n")}\r\n`;
}
