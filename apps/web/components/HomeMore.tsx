// The home page's short lists say what they leave out (design spec sections 4 and 10: no list
// ends without saying so). Words by Neon (K-87, decision 0125).
import Link from "next/link";
import { formatCount } from "@/lib/format";

/** How many hearings open to testimony, and floor roll calls, the home page lists. */
export const HOME_HEARINGS = 8;
/** How many of the week's actions fit beside the address search and the hearings. */
export const HOME_WEEK = 6;
export const HOME_VOTES = 6;

/** Under the hearings table when it holds fewer than every hearing open to testimony. */
export function HearingsMore({ shown, total }: { shown: number; total: number }) {
  if (total <= shown) return null;
  return (
    <p className="note" data-more="hearings">
      Showing {formatCount(shown)} of {formatCount(total)} open to testimony. <Link href="/hearings">See all hearings</Link>.
    </p>
  );
}

/**
 * Under the floor votes table when it holds fewer than every recorded floor roll call. For one
 * legislature, `/votes` lists them all (decision 0131). The national list says its size differently:
 * the audit of 2026-12-06 (finding 22) asked for only the page's own "See floor votes by
 * legislature" link, with no "Showing 6 of 335,974" line, so this returns nothing there.
 */
export function VotesMore({ shown, total, abbr = null }: { shown: number; total: number; abbr?: string | null }) {
  if (total <= shown || !abbr) return null;
  return (
    <p className="note" data-more="votes">
      Showing the {formatCount(shown)} most recent of {formatCount(total)} recorded floor votes.{" "}
      <Link href={`/votes?state=${abbr}`}>See all floor votes</Link>.
    </p>
  );
}
