// The chosen view of a workspace folder (design spec section 7), shared by all tracked bills, a
// list, and a client so each folder offers the same four views.
import Link from "next/link";
import type { ReactNode } from "react";
import type { FormAction } from "./ActionForm";
import type { Workspace } from "@/lib/db";
import type { Activity } from "@/lib/data/activity";
import type { BillRow } from "@/lib/data/bills";
import type { BillNews } from "@/lib/data/seen";
import type { TimelineData } from "@/lib/data/timeline";
import { NO_ACTIVITY_MATCH, NO_BILLS_IN_CHAMBER, NO_BILLS_MATCH,densityOf, isFiltered, type FolderQuery } from "@/lib/folderView";
import { ActivityFeed } from "./ActivityFeed";
import { BillTable, type TablePage } from "./BillTable";
import { Board } from "./Board";
import { FolderTimeline } from "./FolderTimeline";
import { Pager } from "./Pager";

export function FolderBody({
  ws,
  query,
  rows,
  news,
  activity,
  timeline,
  table,
  allChambersHref,
  clearFiltersHref,
  source,
}: {
  ws: Workspace;
  query: FolderQuery;
  /** The folder's bills, already filtered by chamber and sorted. */
  rows: BillRow[];
  news: Map<string, BillNews>;
  activity: { events: Activity[]; paged: boolean; firstHref: string | null; nextHref: string | null };
  timeline: TimelineData | null;
  table: {
    page: number;
    pageHref: (n: number) => string;
    removeAction?: FormAction;
    /** The rows are this page, read in SQL with the filters (K-916). */
    paged?: TablePage;
    /** The bulk bar's form id: the rows get checkboxes (a list, for an editor; K-916). */
    select?: string;
    /** The bulk bar itself, under the table. */
    bulk?: ReactNode;
  };
  /** The same folder with every chamber, for the empty chamber's way out (K-198). */
  allChambersHref?: string;
  /** The same folder with no filters, for the way out of a filter that matches nothing (K-916). */
  clearFiltersHref?: string;
  /** The folder's source line: on one line with Older activity in the Activity view, else under the view (K-382). */
  source?: ReactNode;
}) {
  if (query.view === "activity") {
    // A filter that keeps nothing says so, with the way out (K-927).
    if (activity.events.length === 0 && !activity.paged && isFiltered(query)) {
      return (
        <>
          <p className="empty box">
            {NO_ACTIVITY_MATCH}
            {clearFiltersHref ? (
              <>
                {" "}
                <Link href={clearFiltersHref} scroll={false} data-keep-scroll="">
                  Clear filters
                </Link>
              </>
            ) : null}
          </p>
          {source}
        </>
      );
    }
    return (
      <>
        <ActivityFeed events={activity.events} slug={ws.slug} paged={activity.paged} news={news} />
        <div className="feed-foot">
          {source}
          <Pager
            firstHref={activity.firstHref}
            firstLabel="Newest activity"
            nextHref={activity.nextHref}
            nextLabel="Older activity"
          />
        </div>
      </>
    );
  }
  if (rows.length === 0 && isFiltered(query)) {
    return (
      <>
        <p className="empty box">
          {NO_BILLS_MATCH}
          {clearFiltersHref ? (
            <>
              {" "}
              <Link href={clearFiltersHref} scroll={false} data-keep-scroll="">
                Clear filters
              </Link>
            </>
          ) : null}
        </p>
        {source}
      </>
    );
  }
  if (rows.length === 0) {
    return (
      <>
        <p className="empty box">
          {NO_BILLS_IN_CHAMBER}
          {allChambersHref ? (
            <>
              {" "}
              <Link href={allChambersHref} scroll={false} data-keep-scroll="">
                Show all chambers
              </Link>
            </>
          ) : null}
        </p>
        {source}
      </>
    );
  }
  const density = densityOf(query, table.paged?.total ?? rows.length);
  let view: ReactNode;
  if (query.view === "board") view = <Board rows={rows} slug={ws.slug} news={news} density={density} />;
  else if (query.view === "timeline" && timeline) {
    view = (
      <FolderTimeline rows={rows} data={timeline} slug={ws.slug} news={news} density={density} />
    );
  } else {
    view = (
      <BillTable
        rows={rows}
        ws={ws}
        news={news}
        removeAction={table.removeAction}
        page={table.page}
        pageHref={table.pageHref}
        paged={table.paged}
        select={table.select}
      />
    );
  }
  return (
    <>
      {/* K-946: the bulk bar floats only inside this zone, which starts at the table, so it can never
          slide up over the filters, Saved views, or the column headings (decision 0817, design spec 10). */}
      {query.view === "table" && table.bulk ? (
        <div className="bulk-zone">
          {view}
          {table.bulk}
        </div>
      ) : (
        view
      )}
      {source}
    </>
  );
}
