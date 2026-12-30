// The Aye and Nay cell of a floor vote list row (K-326, decision 0399): the counted casts, or the
// chamber's totals for a roll call stored with no names, as the home page does. Where the casts
// and the chamber's totals both exist and differ, the chamber's totals follow the counted ones,
// the difference the vote page flags.
import Link from "next/link";
import type { FloorVoteRow } from "@/lib/data/public";
import { reportedTally, shownTally } from "@/lib/votes";
import { VoteBar } from "./Votes";

export function FloorVoteTally({ v }: { v: FloorVoteRow }) {
  const reported = reportedTally(v.reportedCounts);
  const counted = shownTally(v);
  const differs = v.casts > 0 && reported.aye + reported.nay > 0 && (reported.aye !== v.aye || reported.nay !== v.nay);
  return (
    <>
      <VoteBar small aye={counted.aye} nay={counted.nay} total={v.chamberSeats ?? counted.aye + counted.nay} />
      <Link className="note" href={`/votes/${v.id}`}>
        {counted.aye} to {counted.nay}
      </Link>
      {differs ? (
        <span className="note">
          , reported {reported.aye} to {reported.nay}
        </span>
      ) : null}
    </>
  );
}
