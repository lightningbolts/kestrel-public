// My legislators' record (design spec section 9; spec section 18, B10): one row per bill the
// reader follows, one column per legislator, the member's Aye or Nay in each cell. Each cell links
// to the roll call it comes from. The table is the reader's own and never shared.
import Link from "next/link";
import type { Member } from "@/lib/data/people";
import type { MyRecord } from "@/lib/data/myRecord";
import { formatCount, formatDate, sharedZone } from "@/lib/format";
import { rangeSummary, slicePage, TABLE_PAGE_SIZE } from "@/lib/paging";
import { Pager } from "./Pager";
import { PersonName } from "./PersonName";
import { SourceLine } from "./SourceLine";
import { VoteMark } from "./Votes";

export function MyRecordTable({
  members,
  record,
  page,
  pageHref,
}: {
  members: Member[];
  record: MyRecord;
  /** The 1-based page of bills. */
  page: number;
  /** The address of another page of this table. */
  pageHref: (page: number) => string;
}) {
  const zone = sharedZone(members.map((m) => ({ legislature: m.jurisdictionId, timeZone: m.timeZone })));
  const unvoted =
    record.unvoted > 0 ? (
      <p className="note mt-3">
        {record.unvoted === 1
          ? "1 other bill you track has no floor vote by your legislators yet."
          : `${formatCount(record.unvoted)} other bills you track have no floor vote by your legislators yet.`}
      </p>
    ) : null;
  if (record.rows.length === 0) {
    return (
      <>
        <p className="empty box">
          {record.unvoted > 0
            ? "Your legislators have no floor votes yet on the bills you track."
            : "You track no bills yet. Track a bill from its page, or set a position on it, to see how your legislators voted on it here."}
        </p>
        <SourceLine sources={record.sources} timeZone={zone} />
      </>
    );
  }
  const slice = slicePage(record.rows, page, TABLE_PAGE_SIZE);
  return (
    <>
      <div className="grid-scroll scroll-x pp-flat">
        <table className="t">
          <thead>
            <tr>
              <th>Bill</th>
              <th>Latest vote shown</th>
              {members.map((m) => (
                <th key={m.personId}>
                  <PersonName id={m.personId} name={m.name} party={m.party} prefetch={false} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {slice.rows.map((r) => (
              <tr key={r.billId}>
                <td>
                  <Link className="bill-no" href={r.billPath} prefetch={false}>
                    {r.billIdentifier}
                  </Link>
                  {r.title ? <div className="note">{r.title}</div> : null}
                </td>
                <td className="nowrap">{formatDate(r.lastVotedOn)}</td>
                {members.map((m) => {
                  const cast = r.casts.get(m.personId);
                  return (
                    <td key={m.personId}>
                      {cast ? (
                        <Link href={`/votes/${cast.voteId}`} title={`Roll call of ${formatDate(cast.votedOn)}`} prefetch={false}>
                          <VoteMark position={cast.position} />
                        </Link>
                      ) : (
                        <span className="note">No floor vote</span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pager
        summary={rangeSummary({ one: "Bill", many: "Bills" }, slice.first, slice.rows.length, record.rows.length)}
        firstHref={slice.page > 1 ? pageHref(1) : null}
        prevHref={slice.page > 1 ? pageHref(slice.page - 1) : null}
        nextHref={slice.page < slice.pages ? pageHref(slice.page + 1) : null}
      />
      {unvoted}
      <SourceLine sources={record.sources} timeZone={zone} />
    </>
  );
}
