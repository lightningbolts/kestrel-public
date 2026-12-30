// A bill's history, newest first (design spec section 4, decision 0058): date, where, and the
// action, with the first 10 rows shown and the rest folded under "Show all N actions". The public
// bill page and the workspace bill page both use it.
//
// K-98 (decision 0142): actions are grouped by day. The date prints once, on the day's first row,
// with a stronger rule above it; later rows of that day carry the date for screen readers only.
import type { Action } from "@/lib/data/bills";
import { formatCount, formatDate } from "@/lib/format";
import { executiveName, laneOf } from "./Timeline";
import { More } from "./More";

export const HISTORY_SHOWN = 10;

export function HistoryLog({
  actions,
  originChamberId,
  abbr,
  chamberName,
}: {
  /** Oldest first, as the bill's loaders return them. */
  actions: Action[];
  originChamberId: string | null;
  abbr: string;
  chamberName: Map<string, string>;
}) {
  const rows = [...actions].reverse();
  const where = (a: Action) =>
    laneOf(a, originChamberId) === 2 ? executiveName(abbr) : (a.chamberId && chamberName.get(a.chamberId)) || "";
  const table = (part: Action[], offset: number) => (
    <table role="table" className="t log fixed history">
      <colgroup>
        <col className="col-date" />
        <col className="col-where" />
        <col />
      </colgroup>
      <thead role="rowgroup">
        <tr role="row">
          <th role="columnheader">Date</th>
          <th role="columnheader">Where</th>
          <th role="columnheader">Action</th>
        </tr>
      </thead>
      <tbody role="rowgroup">
        {part.map((a, i) => {
          const prev = rows[offset + i - 1];
          const sameDay = prev?.actedOn === a.actedOn;
          return (
            <tr role="row" key={a.id} className={sameDay ? "same-day" : offset + i > 0 ? "new-day" : undefined}>
              <td role="cell" className="nowrap">
                {sameDay ? <span className="sr-only">{formatDate(a.actedOn)}</span> : formatDate(a.actedOn)}
              </td>
              <td role="cell">{where(a)}</td>
              <td role="cell" className="log-main">
                {a.description}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
  return (
    <div className="box scroll-x">
      {table(rows.slice(0, HISTORY_SHOWN), 0)}
      {rows.length > HISTORY_SHOWN ? (
        <More label={`Show all ${formatCount(rows.length)} actions`}>{table(rows.slice(HISTORY_SHOWN), HISTORY_SHOWN)}</More>
      ) : null}
    </div>
  );
}
