// Executive orders from the President and governors (K-60, decision 0071): one table, filtered by
// jurisdiction, status, and the date signed, and sorted by date or title. "Issued by" and "Status"
// take several values each (`j=us,wa&status=in_effect,expired`): several values of one filter are
// OR, and the filters are AND. Every setting is in the address, so it survives paging and Back; each
// control applies on its own (components/OrderFilters.tsx), and the page reads no cookie, so it
// comes from the shared cache keyed by the parsed filters alone.
import { distinctStatus } from "@/lib/orderStatus";
import type { Metadata } from "next";
import Link from "next/link";
import { perRequest } from "@/lib/requestCache";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { OrderFilterPanel } from "@/components/OrderFilters";
import { FollowButton } from "@/lib/workspace-slots/client";
import { followProps } from "@/lib/workspace-slots/server";
import { PageShell } from "@/components/PageShell";
import { Pager } from "@/components/Pager";
import { SourceLine } from "@/components/SourceLine";
import {
  hasOrderFilters,
  issuerWord,
  ORDER_PAGE_SIZE,
  ORDER_SORTS,
  ORDER_STATUSES,
  orderJurisdictions,
  orderList,
  orderPath,
  orderQuery,
  parseOrderFilters,
  statusLabel,
} from "@/lib/data/orders";
import { formatDate, plural, sharedZone } from "@/lib/format";
import { rangeSummary, withQuery } from "@/lib/paging";
import { clampedPage, lastPageOf } from "@/lib/params";
import { knownLegislatures } from "@/lib/data/known";
import { placeLabel, placeName } from "@/lib/congress";

export const dynamic = "force-dynamic";

const DESCRIPTION = "Executive orders signed by the President and governors, with status, date signed, and full text.";

const PATH = "/executive-orders";

type Search = Record<string, string | string[] | undefined>;

/** The filters and the one shared read behind the page, so the tab title reads the same cached entry. */
function loadOrders(sp: Search) {
  return loadOrdersOnce(JSON.stringify(sp));
}

/**
 * One read per request for the tab title and the page (decision 0414). React `cache` compares
 * arguments by identity, so the search parameters are passed as their JSON text.
 */
const loadOrdersOnce = perRequest(async (query: string) => {
  const sp = JSON.parse(query) as Search;
  const parsed = parseOrderFilters(sp);
  const { typed, errors } = parsed;
  // Only legislatures Kestrel covers reach the key and the query (K-413); others are dropped.
  const known = await knownLegislatures();
  const f = { ...parsed.filters, j: parsed.filters.j.filter((a) => known.includes(a)) };
  // The key sorts each filter's values, so `j=wa,us` and `j=us,wa` share one entry.
  const key = orderQuery({ ...f, j: [...f.j].sort(), status: [...f.status].sort() });
  // A page past the last shows the last page, read under that page's own key (K-413).
  const { data } = await clampedPage(
    f.page,
    (page) =>
      sharedRead(["executive-orders", ...Object.values({ ...key, page: page > 1 ? String(page) : undefined })], async (client) => {
        const places = await orderJurisdictions(client);
        const list = await orderList(client, { ...f, page });
        return { places, ...list };
      }),
    (d) => lastPageOf(d.total, ORDER_PAGE_SIZE),
  );
  // The chosen jurisdictions Kestrel covers; an unknown value is dropped from the address, unless
  // every value is unknown, so the list stays empty and says so.
  const chosen = f.j.flatMap((abbr) => data.places.filter((p) => p.abbr === abbr));
  return { f, typed, errors, data, chosen, one: chosen.length === 1 ? chosen[0]! : null };
});

/**
 * "Washington executive orders", "District of Columbia executive orders" (the place-name helper,
 * decision 0406), and the President's as "Executive orders of the President", never "United
 * States executive orders" (decision 0407).
 */
const ordersTitle = (one: { abbr: string; name: string; kind: string } | null) =>
  !one ? "Executive orders" : one.kind === "federal" ? "Executive orders of the President" : `${placeLabel(one)} executive orders`;

export async function generateMetadata({ searchParams }: { searchParams: Promise<Search> }): Promise<Metadata> {
  const { one } = await loadOrders(await searchParams);
  return { title: ordersTitle(one), description: DESCRIPTION };
}

type Place = { abbr: string; name: string; kind: string; orders: number };
/** A jurisdiction as a sentence names it: "the President", "Washington", "the District of Columbia". */
const issuerPlace = (p: Place) => (p.kind === "federal" ? "the President" : placeName(p));
/** "a", "a and b", "a, b, and c"; past three, the first two and a count: "a, b, and 3 more". */
function nameList(names: string[]): string {
  if (names.length > 3) return `${names[0]}, ${names[1]}, and ${names.length - 2} more`;
  if (names.length === 3) return `${names[0]}, ${names[1]}, and ${names[2]}`;
  return names.join(" and ");
}

export default route.public(async function ExecutiveOrdersPage({
  searchParams,
}: {
  searchParams: Promise<Search>;
}) {
  const { f, typed, errors, data, chosen, one } = await loadOrders(await searchParams);
  const unknown = f.j.length > 0 && chosen.length === 0;
  const withOrders = data.places.filter((p) => p.orders > 0);
  const current = orderQuery({ ...f, j: unknown ? f.j : chosen.map((p) => p.abbr), page: data.page });
  const pages = Math.max(1, Math.ceil(data.total / ORDER_PAGE_SIZE));
  const pageHref = (n: number) => withQuery(PATH, current, { page: n > 1 ? String(n) : null }) + "#orders";
  const clearHref = withQuery(PATH, { sort: current.sort }, {});
  const first = (data.page - 1) * ORDER_PAGE_SIZE + 1;

  const readFrom = withOrders.length > 0 ? (
    <>
      Orders are on file from{" "}
      {withOrders.map((p, i) => (
        <span key={p.abbr}>
          {i > 0 ? (i === withOrders.length - 1 ? (withOrders.length > 2 ? ", and " : " and ") : ", ") : ""}
          <Link href={withQuery(PATH, {}, { j: p.abbr })} data-hold-nav="">
            {issuerPlace(p)}
          </Link>
        </span>
      ))}{" "}
      so far.
    </>
  ) : null;
  let empty: React.ReactNode = (
    <>
      No executive orders match these filters.{" "}
      <Link href={clearHref} data-hold-nav="">
        Clear filters
      </Link>
      .
    </>
  );
  if (unknown)
    empty = (
      <>
        Kestrel does not cover {f.j.length > 1 ? "those jurisdictions" : "that jurisdiction"} yet.{" "}
        <Link href={PATH} data-hold-nav="">
          See all executive orders
        </Link>
        .
      </>
    );
  else if (one && one.orders === 0)
    empty = (
      <>
        No executive orders are on file for {placeName(one)} yet. {readFrom}
      </>
    );
  else if (chosen.length > 1 && chosen.every((p) => p.orders === 0))
    empty = (
      <>
        None of these jurisdictions has executive orders on file yet. {readFrom}
      </>
    );
  const chosenOrders = chosen.reduce((n, p) => n + p.orders, 0);

  const follow = one && one.orders > 0 ? await followProps({ kind: "orders", target: one.abbr }, withQuery("/executive-orders", {}, { j: one.abbr })) : null;
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / Executive orders
        </>
      }
      title={ordersTitle(one)}
      actions={follow ? <FollowButton small {...follow} name={ordersTitle(one)} /> : null}
      meta={
        one
          ? `Orders signed by ${issuerWord(one.kind)}${one.orders ? `: ${plural(one.orders, "order")} on file` : ""}.`
          : chosen.length > 1
            ? `Orders from ${nameList(chosen.map(issuerPlace))}${chosenOrders ? `: ${plural(chosenOrders, "order")} on file` : ""}.`
            : `Orders signed by the President and governors: ${plural(
                withOrders.reduce((n, p) => n + p.orders, 0),
                "order",
              )} from ${plural(withOrders.length, "jurisdiction")}.`
      }
    >
      {/* The dashboards' look, from the State board (K-378, decision 0449). */}
      <div className="dash">
      <OrderFilterPanel
        current={current}
        typed={typed}
        places={[...data.places].sort((a, b) => Number(!!b.orders) - Number(!!a.orders)).map((p) => ({
          value: p.abbr,
          label: p.kind === "federal" ? "The President" : p.name,
          help: p.orders ? plural(p.orders, "order") : "None on file",
        }))}
        statuses={ORDER_STATUSES.map((s) => ({ value: s.value, label: s.label }))}
        sorts={ORDER_SORTS.map((s) => ({ value: s.value, label: s.label }))}
        sentence={`${plural(data.total, "order")}${hasOrderFilters(f) ? (data.total === 1 ? " matches these filters." : " match these filters.") : "."}`}
        clearHref={hasOrderFilters(f) ? clearHref : null}
        errors={errors}
      >
        {data.rows.length === 0 ? (
          <p className="empty box">{empty}</p>
        ) : (
          <div className="box scroll-x">
            <table className="t stack order-list">
              <thead>
                <tr>
                  <th className="col-order">Order</th>
                  <th className="col-title">Title</th>
                  {one ? null : <th className="col-issuer">Issued by</th>}
                  <th className="col-signed">Signed</th>
                  <th className="col-status">Status</th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r) => (
                  <tr key={`${r.abbr}-${r.number}`}>
                    <td className="nowrap">
                      <Link href={orderPath(r.abbr, r.number)} prefetch={false}>{r.number}</Link>
                    </td>
                    <td data-label="Title">
                      <Link href={orderPath(r.abbr, r.number)} prefetch={false}>{r.title}</Link>
                    </td>
                    {one ? null : (
                      <td data-label="Issued by">
                        {r.kind === "federal" ? "The President" : r.jurisdictionName}
                        {r.issuedBy ? <div className="note">{r.issuedBy}</div> : null}
                      </td>
                    )}
                    <td data-label="Signed" className="nowrap">
                      {formatDate(r.signedOn)}
                    </td>
                    <td data-label="Status">
                      {statusLabel(r.status)}
                      {r.sourceStatus && distinctStatus(statusLabel(r.status), r.sourceStatus) ? (
                        <div className="note">{r.sourceStatus}</div>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Pager
          summary={rangeSummary({ one: "Order", many: "Orders" }, first, data.rows.length, data.total)}
          firstHref={data.page > 1 ? pageHref(1) : null}
          prevHref={data.page > 1 ? pageHref(data.page - 1) : null}
          nextHref={data.page < pages ? pageHref(data.page + 1) : null}
        />
        {data.rows.length > 0 ? <SourceLine sources={data.rows} timeZone={sharedZone(data.rows.map((r) => ({ legislature: r.abbr, timeZone: r.timezone })))} /> : null}
      </OrderFilterPanel>
      </div>
    </PageShell>
  );
});
