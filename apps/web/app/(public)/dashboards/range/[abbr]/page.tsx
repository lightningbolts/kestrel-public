// The bills behind a figure of the dashboards map's time slider (K-475, decision 0527): the bills one
// legislature introduced, enacted, or acted on between two dates, as the dashboard job stored them by
// week (ml.dashboard_weeks), so the number on the map and the length of this list agree.
import type { Metadata } from "next";
import Link from "next/link";
import { perRequest } from "@/lib/requestCache";
import { notFound } from "next/navigation";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { PageShell } from "@/components/PageShell";
import { Pager } from "@/components/Pager";
import { StageBar } from "@/components/StageBar";
import { rangeSummary } from "@/lib/paging";
import { rangeBills } from "@/lib/data/dashboardWeeks";
import { clampedPage, dayParam, lastPageOf, pageParam } from "@/lib/params";
import { formatDate, formatDateTime } from "@/lib/format";
import { isStage } from "@/lib/stages";
import { BILL_TYPE_LABELS, readBillType, type BillTypeGroup } from "@/lib/map/billTypes";
import { RANGE_MEASURES, type RangeMeasure } from "@/lib/map/range";

export const dynamic = "force-dynamic";

type SP = Record<string, string | string[] | undefined>;

const WORDS: Record<RangeMeasure, { one: string; many: string }> = {
  introduced: { one: "bill introduced", many: "bills introduced" },
  enacted: { one: "bill enacted", many: "bills enacted" },
  acted: { one: "bill acted on", many: "bills acted on" },
};

type Asked = { abbr: string; measure: RangeMeasure; from: string; to: string; type: BillTypeGroup };

/** The address values, checked before any read; null for one that names no list. */
function asked(abbr: string, sp: SP): Asked | null {
  const m = typeof sp.measure === "string" ? sp.measure : "";
  const from = dayParam(sp.from, { min: "2000-01-01" });
  const to = dayParam(sp.to, { min: "2000-01-01" });
  if (!/^[a-z]{2}$/.test(abbr) || !(RANGE_MEASURES as readonly string[]).includes(m) || !from || !to || from > to) return null;
  return { abbr, measure: m as RangeMeasure, from, to, type: readBillType(sp.type) };
}

function query(a: Asked, page = 1): string {
  const q = new URLSearchParams({ measure: a.measure, from: a.from, to: a.to });
  if (a.type !== "all") q.set("type", a.type);
  if (page > 1) q.set("page", String(page));
  return `/dashboards/range/${a.abbr}?${q.toString()}`;
}

const loadPage = perRequest(
  (abbr: string, measure: RangeMeasure, from: string, to: string, type: BillTypeGroup, page: number) =>
    sharedRead(["map-range", abbr, measure, from, to, type, page], (client) =>
      rangeBills(client, abbr, measure, from, to, type, page),
    ),
);
const load = perRequest(
  (abbr: string, measure: RangeMeasure, from: string, to: string, type: BillTypeGroup, page: number) =>
    clampedPage(
      page,
      (p) => loadPage(abbr, measure, from, to, type, p),
      (d) => lastPageOf(d.total, d.pageSize),
    ),
);

function title(a: Asked, total: number): string {
  const w = WORDS[a.measure];
  return `${total.toLocaleString("en-US")} ${total === 1 ? w.one : w.many}`;
}

export async function generateMetadata({ params, searchParams }: { params: Promise<{ abbr: string }>; searchParams: Promise<SP> }): Promise<Metadata> {
  const sp = await searchParams;
  const a = asked((await params).abbr, sp);
  const data = a ? (await load(a.abbr, a.measure, a.from, a.to, a.type, pageParam(sp.page))).data : null;
  if (!a || !data) return { title: "Figure not found" };
  return { title: `${data.name}: ${title(a, data.total)}` };
}

export default route.public(async function RangePage({ params, searchParams }: { params: Promise<{ abbr: string }>; searchParams: Promise<SP> }) {
  const sp = await searchParams;
  const a = asked((await params).abbr, sp);
  if (!a) notFound();
  const { page, data } = await load(a.abbr, a.measure, a.from, a.to, a.type, pageParam(sp.page));
  if (!data) notFound();
  const back = `/dashboards${a.type === "all" ? "" : `?type=${a.type}`}`;
  const pages = Math.max(1, Math.ceil(data.total / data.pageSize));
  const first = (page - 1) * data.pageSize + 1;
  const last = Math.min(data.total, page * data.pageSize);
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href={back}>Dashboards</Link> / {data.name}
        </>
      }
      eyebrow={[`From ${formatDate(a.from)} to ${formatDate(a.to)}`, a.type === "all" ? null : BILL_TYPE_LABELS[a.type]]}
      title={title(a, data.total)}
    >
      <div className="dash">
        <section>
          {data.total === 0 ? (
            <p className="empty box">
              No bills match this figure. <Link href={back}>Back to the dashboard</Link>.
            </p>
          ) : (
            <div className="box scroll-x">
              <table className="t">
                <thead>
                  <tr>
                    <th scope="col">Bill</th>
                    <th scope="col">Title</th>
                    <th scope="col">Stage</th>
                    <th scope="col">Last action</th>
                  </tr>
                </thead>
                <tbody>
                  {data.bills.map((b) => (
                    <tr key={b.id}>
                      <td>
                        <Link className="bill-no" href={b.path}>
                          {b.identifier}
                        </Link>
                      </td>
                      <td>
                        <span className="clamp-3" title={b.title}>
                          {b.title}
                        </span>
                      </td>
                      <td>{isStage(b.stage) ? <StageBar stage={b.stage} lastLive={b.lastLive} abbr={b.abbr} /> : b.stage}</td>
                      <td>{formatDate(b.lastActionOn)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {pages > 1 ? (
            <Pager
              summary={rangeSummary({ one: "Bill", many: "Bills" }, first, last - first + 1, data.total)}
              firstHref={page > 1 ? query(a) : null}
              prevHref={page > 1 ? query(a, page - 1) : null}
              nextHref={page < pages ? query(a, page + 1) : null}
            />
          ) : null}
          <p className="source">
            {data.computedAt ? `Counted ${formatDateTime(data.computedAt, data.timeZone)}.` : "Not counted yet."}
          </p>
        </section>
      </div>
    </PageShell>
  );
});
