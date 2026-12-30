// How to weigh in (spec section 18, B8; design spec section 11; decision 0249): when testimony
// sign-in closes for a hearing, and the plain-words countdown the bill page and the link card show.
// The countdown is worked out on the server for each request, so it reads the same with scripts off.
import { formatDate, formatTime, plural } from "@/lib/format";

/**
 * Minutes before a meeting starts that the legislature's own testimony sign-in closes, by
 * jurisdiction abbreviation. Washington's Committee Sign-In takes sign-ins "up to 1 hour before the
 * meeting starts" (leg.wa.gov, How to testify at a committee meeting), for every committee, in
 * person or remote. A legislature with no published rule is left out, and its close time is not
 * shown: Kestrel does not guess one.
 */
export const SIGN_IN_CLOSES_BEFORE: Readonly<Record<string, number>> = { wa: 60 };

export type SignInClose = {
  /** The moment sign-in closes. */
  at: Date;
  /** Sign-in is still open now. */
  open: boolean;
  /** "Sign-in closes in 2 hours, at 9:00 AM PST." or "Sign-in closed at 9:00 AM PST." */
  phrase: string;
};

/** The countdown in plain words: "45 minutes", "2 hours", "3 days". */
export function countdown(ms: number): string {
  const minutes = Math.max(1, Math.floor(ms / 60_000));
  if (minutes < 60) return plural(minutes, "minute");
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return plural(hours, "hour");
  return plural(Math.floor(hours / 24), "day");
}

/** When sign-in closes for a meeting, or null when the legislature publishes no rule. */
export function signInClose(
  hearing: { startsAt: Date | string; abbr: string; timeZone: string },
  now: Date = new Date(),
): SignInClose | null {
  const before = SIGN_IN_CLOSES_BEFORE[hearing.abbr.toLowerCase()];
  if (before === undefined) return null;
  const at = new Date(new Date(hearing.startsAt).getTime() - before * 60_000);
  const clock = formatTime(at, hearing.timeZone);
  const left = at.getTime() - now.getTime();
  if (left <= 0) return { at, open: false, phrase: `Sign-in closed at ${clock}.` };
  // More than a day out, the day is named too: the clock alone reads as today.
  const day = at.toLocaleDateString("en-US", { timeZone: hearing.timeZone, weekday: "long", month: "short", day: "numeric" });
  const when = left > 24 * 3_600_000 ? `${day}, at ${clock}` : `at ${clock}`;
  return { at, open: true, phrase: `Sign-in closes in ${countdown(left)}, ${when}.` };
}

/**
 * A session-law citation in a bill's history: "Chapter 260, 2026 Laws" from an action that says
 * "Chapter 260, 2026 Laws" or "Chapter 260, Laws of 2026". Null when no action carries one.
 */
export function sessionLawCitation(actions: readonly { description: string }[]): string | null {
  for (let i = actions.length - 1; i >= 0; i--) {
    const m = actions[i]!.description.match(/\bchapter\s+(\d+[a-z]?)\s*,?\s*(?:(\d{4})\s+laws|laws\s+of\s+(\d{4}))\b/i);
    if (m) return `Chapter ${m[1]}, ${m[2] ?? m[3]} Laws`;
  }
  return null;
}

/**
 * The one sentence a closed bill's weigh-in box says (finding #9): a law with its date and
 * citation, a veto with its date, or a failed bill, whose session is over. Dates use the site's
 * long format ("Apr 1, 2026"). Null for a bill that can still move.
 */
export function closedBillNotice(
  stage: string | null | undefined,
  day: string | null | undefined,
  citation: string | null = null,
): string | null {
  if (stage === "enacted") {
    const on = day ? ` on ${formatDate(day)}` : "";
    return citation ? `This bill became law${on} as ${citation}.` : `This bill became law${on}.`;
  }
  if (stage === "vetoed") return day ? `This bill was vetoed on ${formatDate(day)}.` : "This bill was vetoed.";
  if (stage === "dead") return "This bill failed for the session, so no hearing or comment is possible now.";
  return null;
}

/** One of the reader's legislators with a seat on the hearing's committee. */
export type CommitteeSeat = { personId: string; name: string; party: string; district: string | null; role: string };

const SEAT_ORDER = ["chair", "vice_chair", "ranking", "assistant_ranking"];

/**
 * The reader's legislators with a seat on one committee, officers first (chair, vice chair,
 * ranking), then members in the reader's own order. `seatsByPerson` is `committeesFor` output.
 */
export function seatsOn(
  members: { personId: string; name: string; party: string; district: string | null }[],
  seatsByPerson: Map<string, { committeeId: string; role: string }[]>,
  committeeId: string,
): CommitteeSeat[] {
  const out: CommitteeSeat[] = [];
  for (const m of members) {
    for (const r of seatsByPerson.get(m.personId) ?? []) {
      if (r.committeeId !== committeeId) continue;
      out.push({ personId: m.personId, name: m.name, party: m.party, district: m.district, role: r.role });
    }
  }
  const rank = (role: string) => {
    const i = SEAT_ORDER.indexOf(role);
    return i < 0 ? SEAT_ORDER.length : i;
  };
  return out.sort((a, b) => rank(a.role) - rank(b.role));
}
