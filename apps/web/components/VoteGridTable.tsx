// Every roll call this session with one column per legislator (design spec section 9). The
// session can hold hundreds of roll calls, so the table shows one page at a time, newest first,
// with a link to the older ones; every roll call stays reachable. Paging keeps the reader's place:
// the table is one section of a longer page, so a pager link never scrolls to the top (K-198).
import Link from "next/link";
import type { Member, VoteGrid } from "@/lib/data/people";
import { formatCount, formatDate, sharedZone } from "@/lib/format";
import { rangeSummary } from "@/lib/paging";
import { Pager } from "./Pager";
import { PersonName } from "./PersonName";
import { SourceLine } from "./SourceLine";
import { VoteMark } from "./Votes";

/** The words for each stored motion kind, or null for a kind that names no motion. */
const MOTION_KIND_WORDS: Record<string, string | null> = {
  passage: "Passage",
  amendment: "Amendment",
  committee: "Committee vote",
  procedural: "Procedural",
  concurrence: "Concurrence",
  override: "Veto override",
  cloture: "Cloture",
  reconsider: "Reconsider",
  other: null,
};

/**
 * A roll call's plain label from the stored fields: "Veto override on SB 661, Failed, 84 to 216"
 * (K-605, finding F19). A vote with no bill or no counts keeps the source's own motion words.
 */
export function gridVoteLabel(v: VoteGrid["votes"][number]): string {
  const kind = v.motionKind ? MOTION_KIND_WORDS[v.motionKind] : null;
  const counts = (v.aye ?? 0) + (v.nay ?? 0) > 0;
  if (!kind || !v.billIdentifier || !counts) return v.motion;
  const result = v.result === "pass" ? "Passed" : v.result === "fail" ? "Failed" : null;
  return `${kind} on ${v.billIdentifier}, ${[result, `${formatCount(v.aye ?? 0)} to ${formatCount(v.nay ?? 0)}`]
    .filter(Boolean)
    .join(", ")}`;
}

export function VoteGridTable({
  members,
  grid,
  olderHref,
  newestHref,
}: {
  members: Member[];
  grid: VoteGrid;
  /** The page of older roll calls, when there is one. */
  olderHref?: string | null;
  /** Back to the first page, when this is not it. */
  newestHref?: string | null;
}) {
  if (grid.votes.length === 0) {
    return (
      <>
        <p className="empty box">
          {grid.total === 0
            ? "No roll calls are recorded for these legislators this session."
            : "No older roll calls on this page."}{" "}
          {newestHref ? (
            <Link href={newestHref} scroll={false} data-keep-scroll="">
              Back to the newest roll calls
            </Link>
          ) : null}
        </p>
        <SourceLine sources={grid.sources} timeZone={sharedZone(members.map((m) => ({ legislature: m.jurisdictionId, timeZone: m.timeZone })))} />
      </>
    );
  }
  const first = grid.skipped + 1;
  return (
    <>
      <div className="grid-scroll scroll-x pp-flat">
        <table className="t">
          <thead>
            <tr>
              <th>Date</th>
              <th>Vote</th>
              {/* Each column names its member as every name link does: linked, with the party letter (Neon N-14). */}
              {members.map((m) => (
                <th key={m.personId}>
                  <PersonName id={m.personId} name={m.name} party={m.party} prefetch={false} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {grid.votes.map((v) => {
              const casts = grid.casts.get(v.voteId);
              return (
                <tr key={v.voteId}>
                  <td className="nowrap">{formatDate(v.votedOn)}</td>
                  <td>
                    {v.billPath ? (
                      <Link className="bill-no" href={v.billPath} prefetch={false}>
                        {v.billIdentifier}
                      </Link>
                    ) : null}{" "}
                    <Link href={`/votes/${v.voteId}`} prefetch={false}>{gridVoteLabel(v)}</Link>
                    <span className="note">, {v.chamberName}</span>
                  </td>
                  {members.map((m) => {
                    const p = casts?.get(m.personId);
                    // A member of the other chamber had no vote here: one muted en dash, named for
                    // screen readers, never the words repeated down the column (audit finding 16).
                    const other = m.chamberId !== v.chamberId;
                    return (
                      <td key={m.personId}>
                        {p ? (
                          <VoteMark position={p} />
                        ) : other ? (
                          <span className="note" aria-label="Different chamber">
                            –
                          </span>
                        ) : (
                          <span className="note">No record</span>
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <Pager
        summary={rangeSummary({ one: "Roll call", many: "Roll calls" }, first, grid.votes.length, grid.total)}
        firstHref={newestHref}
        firstLabel="Newest roll calls"
        nextHref={olderHref}
        nextLabel="Show older roll calls"
      />
      <SourceLine sources={grid.sources} timeZone={sharedZone(members.map((m) => ({ legislature: m.jurisdictionId, timeZone: m.timeZone })))} />
    </>
  );
}
