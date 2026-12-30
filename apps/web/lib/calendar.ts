// Date arithmetic for the site's date picker (K-722, decision 0700). Every date is an ISO day,
// "YYYY-MM-DD", as a date field holds it. The math runs in UTC so no reader's time zone or a
// daylight-saving change can move a day.

export type Day = { iso: string; day: number; inMonth: boolean };

const ISO_DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

function utc(iso: string): Date | null {
  const m = ISO_DAY.exec(iso);
  if (!m) return null;
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  // 2026-02-31 is not a day, though Date would roll it into March.
  return d.toISOString().slice(0, 10) === iso ? d : null;
}

function isoOf(d: Date): string {
  return d.toISOString().slice(0, 10);
}

/** The day, if `iso` is a real one. */
export function isDay(iso: string): boolean {
  return utc(iso) !== null;
}

/** The reader's own today, as an ISO day. */
export function today(now: Date = new Date()): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

/** `iso` moved by `n` days. */
export function addDays(iso: string, n: number): string {
  const d = utc(iso)!;
  d.setUTCDate(d.getUTCDate() + n);
  return isoOf(d);
}

/** `iso` moved by `n` months, kept to the last day of a shorter month (Jan 31 + 1 is Feb 28). */
export function addMonths(iso: string, n: number): string {
  const d = utc(iso)!;
  const day = d.getUTCDate();
  const first = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, 1));
  const last = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0)).getUTCDate();
  first.setUTCDate(Math.min(day, last));
  return isoOf(first);
}

/** The first day of `iso`'s month. */
export function monthOf(iso: string): string {
  return `${iso.slice(0, 7)}-01`;
}

/**
 * Six weeks, Sunday first, covering the month of `iso`: always 42 days, so the calendar keeps one
 * height from month to month and never shifts the page (design spec section 10).
 */
export function monthGrid(iso: string): Day[] {
  const first = utc(monthOf(iso))!;
  const start = addDays(monthOf(iso), -first.getUTCDay());
  const month = iso.slice(0, 7);
  return Array.from({ length: 42 }, (_, i) => {
    const day = addDays(start, i);
    return {
      iso: day,
      day: Number(day.slice(8)),
      inMonth: day.slice(0, 7) === month,
    };
  });
}

/** The month's name and year, as "December 2026". */
export function monthLabel(iso: string): string {
  return utc(monthOf(iso))!.toLocaleDateString("en-US", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** A day spelled out for a screen reader, as "Monday, December 7, 2026". */
export function dayLabel(iso: string): string {
  return utc(iso)!.toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** The day a key moves to from `iso` in the calendar grid, or null for a key the grid ignores. */
export function keyMove(iso: string, key: string): string | null {
  const weekday = utc(iso)!.getUTCDay();
  switch (key) {
    case "ArrowLeft":
      return addDays(iso, -1);
    case "ArrowRight":
      return addDays(iso, 1);
    case "ArrowUp":
      return addDays(iso, -7);
    case "ArrowDown":
      return addDays(iso, 7);
    case "Home":
      return addDays(iso, -weekday);
    case "End":
      return addDays(iso, 6 - weekday);
    case "PageUp":
      return addMonths(iso, -1);
    case "PageDown":
      return addMonths(iso, 1);
    default:
      return null;
  }
}
