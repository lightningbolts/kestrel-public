// The Activity view of a workspace folder (design spec section 7): events grouped under serif day
// headings, newest first, in the board's columns (K-382): bill number (with Alerted under it when
// the reader got an alert), the event text (linked to its vote for a vote), title, position, client.
import type { Activity } from "@/lib/data/activity";
import { SponsorNames } from "@/components/SponsorNames";
import { condenseActivity, eventHref, eventSource, eventText, SECTION_ANCHORS, sponsorOf, sponsorsLine } from "@/lib/eventText";
import { formatDate } from "@/lib/format";
import { isNewEvent, type BillNews } from "@/lib/data/seen";
import { PositionText } from "./PositionSelect";
import { BillNo } from "./BillNo";
import Link from "next/link";
import { feedDays } from "@/lib/feedDays";
import { ActedOn } from "./ActedOn";
import { PhoneRows } from "./PhoneRows";
import { later } from "@/lib/phoneRows";

/** "An action was withdrawn from the record, 3 times" (W6). */
function shownText(e: Activity): string {
  const sponsor = sponsorOf(e);
  if (sponsor && e.sponsorNames) return sponsorsLine(sponsor.change, e.sponsorNames);
  const text = eventText(e);
  return (e.count ?? 1) > 1 ? `${text}, ${e.count} times` : text;
}

export function ActivityFeed({
  events,
  slug,
  paged,
  news,
}: {
  events: Activity[];
  slug: string;
  paged: boolean;
  news: Map<string, BillNews>;
}) {
  if (events.length === 0) {
    return (
      <p className="empty box">
        {paged ? "No older activity." : "No activity on these bills yet. New actions, votes, and stage changes appear here."}
      </p>
    );
  }
  // One table, one header, and shared columns, so a title starts at the same x under every day
  // (W5). Repeated identical rows are one row with a count (W6).
  // Headings are the day Kestrel saw each event, the feed's own order (decision 0510), and say so;
  // a row whose legislature acted on another day shows that date beside it (W6).
  const days = feedDays(condenseActivity(events));
  // K-931: a column that would be empty on every row is left out, as in the bill table.
  const hasClient = events.some((e) => Boolean(e.clientName));
  let before = 0;
  const rows = days.reduce((n, d) => n + d.items.length, 0);
  return (
    <PhoneRows total={rows} noun="actions on this page">
      <div className="box scroll-x">
        <table className="t feed">
          <colgroup>
            <col className="col-bill" />
            <col className="col-action" />
            <col className="col-title" />
            <col className="col-position" />
            {hasClient ? <col className="col-client" /> : null}
          </colgroup>
          <thead>
            <tr>
              <th scope="col" className="col-bill">Bill</th>
              <th scope="col" className="col-action">Action</th>
              <th scope="col" className="col-title">Title</th>
              <th scope="col" className="col-position">Position</th>
              {hasClient ? <th scope="col" className="col-client">Client</th> : null}
            </tr>
          </thead>
          {days.map(({ day, items }) => {
            // The row's place across every day, so a phone folds the feed and not each day.
            const first = before;
            before += items.length;
            return (
            <tbody key={day} className="feed-day" {...later(first)}>
              <tr className="feed-day-head">
                <th scope="colgroup" colSpan={hasClient ? 5 : 4}>
                  <h2 className="day-rule">{`Seen ${formatDate(day, { weekday: true })}`}</h2>
                </th>
              </tr>
              {items.map((e, i) => (
                <tr key={e.eventId} {...later(first + i)}>
                  <td className="col-bill">
                    <BillNo
                      href={SECTION_ANCHORS[e.type] ? eventHref(slug, e.billId, null, e.type) : `/w/${slug}/bills/${e.billId}`}
                      identifier={e.identifier}
                      isNew={isNewEvent(e.detectedAt, news.get(e.billId))}
                      prefetch={false}
                    />
                  </td>
                  <td className="col-action">
                    {e.voteId ? <Link href={`/w/${slug}/votes/${e.voteId}`}>{shownText(e)}</Link> : shownText(e)}
                    <SponsorNames names={e.sponsorNames} />
                    <ActedOn occurredOn={e.occurredOn} day={day} />
                    {eventSource(e) ? <div className="note">{eventSource(e)}</div> : null}
                  </td>
                  <td className="col-title">
                    <span className="feed-title" title={e.title}>
                      {e.title}
                    </span>
                  </td>
                  <td className="col-position">
                    <PositionText value={e.position} />
                  </td>
                  {hasClient ? <td className="col-client">{e.clientName ?? ""}</td> : null}
                </tr>
              ))}
            </tbody>
            );
          })}
        </table>
      </div>
    </PhoneRows>
  );
}
