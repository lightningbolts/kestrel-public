// One place for how Kestrel prints dates, times, percents, and counts (design spec section 10,
// docs/decisions/0038-frame-and-formatting.md). Every date reads "Nov 3, 2026". A time names its
// zone, and the zone is the jurisdiction's, never the server's: Workers run in UTC.

/** Washington's zone. Every v1 legislature but Congress is in it, and it is the default. */
export const DEFAULT_TIME_ZONE = "America/Los_Angeles";

/**
 * The zone of a line that spans legislatures, such as one source line under a list with bills
 * from several states: Washington's, and the time names it (decision 0038). A row or cell about one
 * legislature uses that legislature's own zone, even on a page that spans many (decision 0114).
 */
export const ACROSS_LEGISLATURES_ZONE = DEFAULT_TIME_ZONE;

/** A row's legislature (its jurisdiction id or abbreviation) and that legislature's zone. */
export type ZonedRow = { legislature: string | null | undefined; timeZone: string | null | undefined };

/**
 * The zone of a line that covers these rows: the legislature's own zone when every row is from one
 * legislature, and the across-legislatures zone when they come from several or name none, even when
 * several legislatures share a zone (decision 0114). Pass each row's legislature and its
 * `core.jurisdictions.timezone`.
 */
export function sharedZone(rows: Iterable<ZonedRow | null | undefined>): string {
  const legislatures = new Set<string>();
  let zone: string | null | undefined;
  for (const r of rows) {
    if (!r?.legislature) continue;
    legislatures.add(r.legislature);
    zone = r.timeZone;
  }
  return legislatures.size === 1 && zone ? zone : ACROSS_LEGISLATURES_ZONE;
}

const DATE: Intl.DateTimeFormatOptions = { month: "short", day: "numeric", year: "numeric" };

function toDate(at: Date | string): Date {
  return typeof at === "string" ? new Date(at) : at;
}

/** A legislative date (Postgres `date`, already in the jurisdiction's time zone): "Nov 3, 2026". */
export function formatDate(d: string | null | undefined, opts: { weekday?: boolean } = {}): string {
  if (!d) return "";
  const [y, m, day] = d.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(y!, m! - 1, day!)).toLocaleDateString("en-US", {
    timeZone: "UTC",
    ...DATE,
    ...(opts.weekday ? { weekday: "long" } : {}),
  });
}

/** The calendar day of a moment, in the given zone: "Nov 3, 2026". */
export function formatDay(at: Date | string | null | undefined, timeZone = DEFAULT_TIME_ZONE): string {
  if (!at) return "";
  return toDate(at).toLocaleDateString("en-US", { timeZone, ...DATE });
}

/** A moment with its zone: "Nov 3, 2026, 4:05 PM PST". */
export function formatDateTime(at: Date | string | null | undefined, timeZone = DEFAULT_TIME_ZONE): string {
  if (!at) return "";
  return toDate(at).toLocaleString("en-US", {
    timeZone,
    ...DATE,
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });
}

/**
 * A moment short, without its zone: "Dec 11, 9:10 AM". The year appears only when it is not the
 * current year ("Dec 11, 2025, 9:10 AM"), so a compact table stays readable (K-773).
 */
export function formatShortDateTime(
  at: Date | string | null | undefined,
  timeZone = DEFAULT_TIME_ZONE,
  now: Date = new Date(),
): string {
  if (!at) return "";
  const d = toDate(at);
  const year = (x: Date) => new Intl.DateTimeFormat("en-US", { timeZone, year: "numeric" }).format(x);
  const sameYear = year(d) === year(now);
  return d.toLocaleString("en-US", {
    timeZone,
    month: "short",
    day: "numeric",
    ...(sameYear ? {} : { year: "numeric" }),
    hour: "numeric",
    minute: "2-digit",
  });
}

/** A clock time with its zone: "10:00 AM PST". */
export function formatTime(at: Date | string, timeZone = DEFAULT_TIME_ZONE): string {
  return toDate(at).toLocaleTimeString("en-US", { timeZone, hour: "numeric", minute: "2-digit", timeZoneName: "short" });
}

/** The "as of" time on a source line. A source we have never read says so in words. */
export function formatAsOf(at: Date | string | null | undefined, timeZone = DEFAULT_TIME_ZONE): string {
  return at ? formatDateTime(at, timeZone) : "";
}

/** A count with thousands separators: "12,408". */
export function formatCount(n: number): string {
  return Math.round(n).toLocaleString("en-US");
}

/** "Former state senator", but "Former U.S. Senator": a title's proper words keep their case. */
export function formerTitle(role: string): string {
  return `Former ${role.startsWith("U.S.") ? role : role.toLowerCase()}`;
}

/** "1 bill", "12,408 bills". */
export function plural(n: number, one: string, many = `${one}s`): string {
  return `${formatCount(n)} ${Math.round(n) === 1 ? one : many}`;
}

/**
 * A percent from a 0 to 100 value, in whole points: "87%". A value that whole points would round
 * to 0 or 100 when it is neither keeps one decimal ("99.6%"), so a near-unanimous party never
 * reads as unanimous.
 */
export function formatPercent(value: number): string {
  const whole = Math.round(value);
  if ((whole === 100 && value < 100) || (whole === 0 && value > 0)) {
    const one = Math.round(value * 10) / 10;
    if (one === 100) return "more than 99.9%";
    if (one === 0) return "less than 0.1%";
    return `${one.toFixed(1)}%`;
  }
  return `${whole}%`;
}

/** A 0 to 1 share as a percent: formatShare(0.87) is "87%". */
export function formatShare(share: number): string {
  return formatPercent(share * 100);
}

/**
 * The share of a version's text a summary covered, as a whole percent. It rounds down and stops at
 * 99, so a summary that missed the end of the text never reads as 100%.
 */
export function coveredPercent(inputChars: number, textChars: number): number {
  if (textChars <= 0) return 0;
  return Math.min(99, Math.floor((inputChars / textChars) * 100));
}

/** A time zone's generic name, the same in winter and summer: "Pacific Time" for America/Los_Angeles. */
export function zoneName(timeZone: string, at: Date = new Date()): string {
  const part = new Intl.DateTimeFormat("en-US", { timeZone, timeZoneName: "longGeneric" })
    .formatToParts(at)
    .find((p) => p.type === "timeZoneName");
  return part?.value ?? timeZone;
}

/**
 * The role a bill's sponsor list prints after a sponsor's name: the prime sponsor, and the floor
 * sponsor who carried the bill in one chamber (Idaho, Utah; decision 0434). A cosponsor has none.
 */
export function sponsorRole(kind: string): string | null {
  if (kind === "primary") return "prime sponsor";
  if (kind === "floor") return "floor sponsor";
  return null;
}
