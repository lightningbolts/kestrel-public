// The day headings of the workspace feeds (the folder's Activity view and Followed legislators;
// K-452, decision 0510). Both feeds are read newest detection first, by a keyset on detected_at:
// that order keeps the new-since-you-looked items together at the top, and lets a deep page cost
// no more than the first. The headings used to come from the legislative date (occurred_on) while
// the rows kept the detection order, so an April 2025 vote detected today sat above last week's
// actions under a heading of its own, and the days ran out of order. The heading now comes from
// the same key the rows are ordered by: the day the event was detected, in Kestrel's default time
// zone. A row whose legislature acted on another day shows that date in the row (`actedOn`).
import { DEFAULT_TIME_ZONE } from "@/lib/format";

const DAY = new Map<string, Intl.DateTimeFormat>();

/** The calendar day of a moment in `timeZone`, as "YYYY-MM-DD". */
export function dayOf(at: Date | string, timeZone = DEFAULT_TIME_ZONE): string {
  let f = DAY.get(timeZone);
  if (!f) {
    f = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" });
    DAY.set(timeZone, f);
  }
  return f.format(typeof at === "string" ? new Date(at) : at);
}

/**
 * Items already in feed order (newest detection first), cut into runs of one detection day. The
 * runs keep the feed's order, so the headings run newest first and no day appears twice.
 */
export function feedDays<T extends { detectedAt: Date | string }>(items: readonly T[], timeZone = DEFAULT_TIME_ZONE): { day: string; items: T[] }[] {
  const out: { day: string; items: T[] }[] = [];
  for (const item of items) {
    const day = dayOf(item.detectedAt, timeZone);
    const last = out[out.length - 1];
    if (last && last.day === day) last.items.push(item);
    else out.push({ day, items: [item] });
  }
  return out;
}

/** The legislative date to show in a row: only when the legislature acted on another day than the heading's. */
export function actedOn(occurredOn: string | null | undefined, day: string): string | null {
  const d = occurredOn ? occurredOn.slice(0, 10) : null;
  return d && d !== day ? d : null;
}
