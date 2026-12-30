// The Recently viewed list (K-159, decision 0155): bills under serif day headings by last visit,
// newest first. Each row: the bill number (highlighted when something happened since the last
// visit), title and last action, stage, what changed since, how often and since when it was
// opened, the time of the last visit, and either who opened it (Team) or a Remove button (Yours).
import Link from "next/link";
import { clearViewsAction } from "@/lib/actions/views";
import type { ViewedBill } from "@/lib/data/views";
import { formatDate, formatDay, formatTime, plural } from "@/lib/format";
import { BillNo } from "./BillNo";
import { StageBar } from "./StageBar";
import { initials } from "./FolderToolbar";
import { ActionForm } from "./ActionForm";

/** The calendar day of a moment in a zone, as YYYY-MM-DD, for grouping. */
function dayKey(at: Date | string, timeZone: string): string {
  return new Date(at).toLocaleDateString("en-CA", { timeZone });
}

/** "Today", "Yesterday", or "Monday, Nov 23, 2026". */
function dayHeading(key: string, timeZone: string, now: Date): string {
  if (key === dayKey(now, timeZone)) return "Today";
  if (key === dayKey(new Date(now.getTime() - 86_400_000), timeZone)) return "Yesterday";
  return formatDate(key, { weekday: true });
}

export function ViewHistory({
  slug,
  rows,
  team,
  timeZone,
  keep,
}: {
  slug: string;
  rows: ViewedBill[];
  team: boolean;
  timeZone: string;
  /** The address's view, filter, and search, so Remove comes back to the same view. */
  keep: Record<string, string | undefined>;
}) {
  const now = new Date();
  const days = new Map<string, ViewedBill[]>();
  for (const r of rows) {
    const key = dayKey(r.lastViewedAt, timeZone);
    days.set(key, [...(days.get(key) ?? []), r]);
  }
  return (
    <div className="vh">
      {[...days].map(([key, list]) => (
        <section key={key} className="mb-5" aria-labelledby={`vh-${key}`}>
          <h2 id={`vh-${key}`} className="day-rule vh-day">
            {dayHeading(key, timeZone, now)}
            <span className="note">{plural(list.length, "bill")}</span>
          </h2>
          <div className="box scroll-x">
            <table className="t vh-table">
              <thead className="sr-only">
                <tr>
                  <th>Bill</th>
                  <th>Title and last action</th>
                  <th>Stage</th>
                  <th>Since the last visit</th>
                  <th>Visits</th>
                  <th>{team ? "Opened by" : "Last visit"}</th>
                  {team ? null : <th>Remove</th>}
                </tr>
              </thead>
              <tbody>
                {list.map((r) => {
                  const href = `/w/${slug}/bills/${r.billId}`;
                  return (
                    <tr key={r.billId}>
                      <td className="col-bill">
                        <BillNo href={href} identifier={r.identifier} isNew={r.newSince > 0} prefetch={false} />
                        <div className="note vh-abbr">{r.abbr.toUpperCase()}</div>
                      </td>
                      <td className="vh-title">
                        <Link className="vh-title-link" href={href} prefetch={false}>
                          {r.title}
                        </Link>
                        {r.lastAction ? (
                          <div className="note">
                            {formatDate(r.lastActionOn)}: {r.lastAction}
                          </div>
                        ) : null}
                      </td>
                      <td className="vh-stage">
                        <StageBar stage={r.stage} abbr={r.abbr} />
                      </td>
                      <td className="vh-since">
                        {r.newSince > 0 ? (
                          <Link className="vh-new" href={href} prefetch={false}>
                            {plural(r.newSince, "new action")}
                          </Link>
                        ) : (
                          <span className="note">No change</span>
                        )}
                        <div className="note">{r.tracked ? "Tracked" : "Not tracked"}</div>
                      </td>
                      <td className="vh-visits num">
                        <span className="vh-count">{plural(r.visits, "visit")}</span>
                        <div className="note">Since {formatDay(r.firstViewedAt, timeZone)}</div>
                      </td>
                      <td className="vh-when">
                        {team ? (
                          <span
                            className="initials vh-who"
                            role="img"
                            aria-label={`Opened by ${r.viewers.map((v) => v.name ?? v.email).join(", ")}`}
                          >
                            {r.viewers.slice(0, 4).map((v) => (
                              <span
                                key={v.userId}
                                aria-hidden="true"
                                title={`${v.name ?? v.email}: ${plural(v.visits, "visit")}, last ${formatDay(v.lastViewedAt, timeZone)} ${formatTime(v.lastViewedAt, timeZone)}`}
                              >
                                {v.avatarUrl ? (
                                  // eslint-disable-next-line @next/next/no-img-element
                                  <img src={v.avatarUrl} alt="" referrerPolicy="no-referrer" />
                                ) : (
                                  initials({ name: v.name, email: v.email })
                                )}
                              </span>
                            ))}
                            {r.viewers.length > 4 ? <span aria-hidden="true">+{r.viewers.length - 4}</span> : null}
                          </span>
                        ) : null}
                        <div className={team ? "note" : undefined}>{formatTime(r.lastViewedAt, timeZone)}</div>
                      </td>
                      {team ? null : (
                        <td className="vh-remove">
                          <ActionForm remove action={clearViewsAction.bind(null, slug)}>
                            <input type="hidden" name="billId" value={r.billId} />
                            <input type="hidden" name="identifier" value={r.identifier} />
                            {Object.entries(keep).map(([k, v]) => (v ? <input key={k} type="hidden" name={k} value={v} /> : null))}
                            <button className="btn small" type="submit" aria-label={`Remove ${r.identifier} from your history`}>
                              Remove
                            </button>
                          </ActionForm>
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      ))}
    </div>
  );
}
