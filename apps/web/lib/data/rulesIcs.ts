// Calendar files for rule hearings and comment deadlines (K-941, decision 0842). Pure: the route
// reads the filing and passes the facts here. Timed hearings are UTC as RFC 5545 asks; a deadline
// without a time is an all-day event on the jurisdiction's calendar day.
import { escapeIcsText, foldIcsLine, formatIcsUtc } from "@/lib/ics";

export type RuleIcsEvent = {
  /** Stable name for the UID: rule-hearing-<filing>-<ordinal> or rule-comments-<filing>. */
  uid: string;
  title: string;
  /** The legislative date, YYYY-MM-DD, in the jurisdiction's zone. */
  day: string;
  /** Start time in the jurisdiction's zone as 24-hour HH:MM, or null for an all-day event. */
  time24?: string | null;
  timeZone?: string;
  location?: string | null;
  description?: string | null;
  url?: string | null;
  sequence?: number;
};

function nextDay(day: string): string {
  const [y, m, d] = day.slice(0, 10).split("-").map(Number);
  const next = new Date(Date.UTC(y!, m! - 1, d! + 1));
  return `${String(next.getUTCFullYear()).padStart(4, "0")}-${String(next.getUTCMonth() + 1).padStart(2, "0")}-${String(next.getUTCDate()).padStart(2, "0")}`;
}

const dayIcs = (day: string) => day.slice(0, 10).replace(/-/g, "");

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
  const get = (type: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === type)?.value ?? "00";
  return {
    year: get("year"),
    month: get("month"),
    day: get("day"),
    hour: get("hour"),
    minute: get("minute"),
    second: get("second"),
  };
}

/** A local date and time in a zone as the UTC instant. */
export function zonedTimeToUtc(day: string, time24: string, timeZone: string): Date {
  const [y, m, d] = day.slice(0, 10).split("-").map(Number);
  const [h, min] = time24.split(":").map(Number);
  const wall = Date.UTC(y!, m! - 1, d!, h ?? 0, min ?? 0);
  let guess = new Date(wall);
  for (let i = 0; i < 4; i++) {
    const p = zonedParts(guess, timeZone);
    const observed = Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), Number(p.hour), Number(p.minute), Number(p.second));
    const offset = observed - guess.getTime();
    const next = wall - offset;
    if (next === guess.getTime()) break;
    guess = new Date(next);
  }
  return guess;
}

export function buildRuleIcs(event: RuleIcsEvent, options: { now?: Date } = {}): string {
  const timeZone = event.timeZone || "America/Los_Angeles";
  const lines: string[] = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//Kestrel//Agency Rules//EN",
    "CALSCALE:GREGORIAN",
    "METHOD:PUBLISH",
    "BEGIN:VEVENT",
    `UID:${event.uid}@kestrel`,
    `DTSTAMP:${formatIcsUtc(options.now ?? new Date())}`,
  ];
  const timed = Boolean(event.time24 && /^\d{1,2}:\d{2}/.test(event.time24));
  if (timed) {
    const starts = zonedTimeToUtc(event.day, event.time24!, timeZone);
    const ends = new Date(starts.getTime() + 60 * 60 * 1000);
    lines.push(`DTSTART:${formatIcsUtc(starts)}`, `DTEND:${formatIcsUtc(ends)}`);
  } else {
    lines.push(`DTSTART;VALUE=DATE:${dayIcs(event.day)}`, `DTEND;VALUE=DATE:${dayIcs(nextDay(event.day))}`);
  }
  lines.push(`SUMMARY:${escapeIcsText(event.title)}`);
  if (event.location && event.location.trim()) lines.push(`LOCATION:${escapeIcsText(event.location.trim())}`);
  if (event.description && event.description.trim()) lines.push(`DESCRIPTION:${escapeIcsText(event.description.trim())}`);
  if (event.url && event.url.trim()) lines.push(`URL:${event.url.trim().replace(/[\r\n]+/g, "")}`);
  lines.push(`STATUS:CONFIRMED`, `SEQUENCE:${event.sequence ?? 0}`, "TRANSP:OPAQUE", "END:VEVENT", "END:VCALENDAR");
  return `${lines.map(foldIcsLine).join("\r\n")}\r\n`;
}
