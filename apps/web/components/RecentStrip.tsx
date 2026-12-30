// "Pick up where you left off" on the workspace home (K-159, decision 0155): the reader's last few
// bills as cards, each with what changed since the visit. Hidden when the reader has opened none.
import Link from "next/link";
import type { ViewedBill } from "@/lib/data/views";
import { formatDateTime, formatTime, plural, sharedZone } from "@/lib/format";
import { stageLabel } from "@/lib/stages";

export function RecentStrip({ slug, rows: all }: { slug: string; rows: ViewedBill[] }) {
  // One row of at most three, so the bill list starts higher (W7).
  const rows = all.slice(0, 3);
  if (rows.length === 0) return null;
  const zone = sharedZone(rows.map((r) => ({ legislature: r.jurisdictionId, timeZone: r.timeZone })));
  const today = new Date().toLocaleDateString("en-CA", { timeZone: zone });
  return (
    <section className="recent" aria-labelledby="recent-head">
      <div className="recent-head">
        <h2 id="recent-head">Pick up where you left off</h2>
        <Link href={`/w/${slug}/history`}>Recently viewed</Link>
      </div>
      <ol className="recent-cards">
        {rows.map((r) => {
          const sameDay = new Date(r.lastViewedAt).toLocaleDateString("en-CA", { timeZone: zone }) === today;
          return (
            <li key={r.billId}>
              <Link className="recent-card" href={`/w/${slug}/bills/${r.billId}`} prefetch={false}>
                <span className={r.newSince > 0 ? "bill-no hl" : "bill-no"}>
                  {r.identifier}
                  {r.newSince > 0 ? <span className="sr-only"> (new since you last looked)</span> : null}
                </span>
                <span className="recent-title">{r.title}</span>
                <span className="recent-meta">
                  {r.newSince > 0 ? (
                    <b>{plural(r.newSince, "new action")}</b>
                  ) : (
                    <>{stageLabel(r.stage, r.abbr)}</>
                  )}
                  <span>
                    {/* Today, the time alone; before today, the date with the time (K-441). */}
                    {sameDay ? formatTime(r.lastViewedAt, zone) : formatDateTime(r.lastViewedAt, zone)}
                  </span>
                </span>
              </Link>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
