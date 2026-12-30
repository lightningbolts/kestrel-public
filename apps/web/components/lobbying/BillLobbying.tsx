"use client";

// The bill pages' Lobbying section (K-939, decision 0840): the organizations whose Washington PDC or
// federal LDA reports name this bill, the periods, and a link to each filing. It asks for its rows
// after the page has loaded (GET /lobbying/bills/[id]), so a first visit to the bill waits on no
// extra lookup (decision 0836). This says support or oppose only as a
// state's reports state it (SOURCE_STATES_POSITIONS). A state
// whose lobbying source names no bills, or that has none, has no section (K-978, decision 0875):
// nothing there could say who lobbied on this bill.
//
// Every organization is reachable, 25 to a page (K-976, decision 0873). The page is in the address
// (?lobbying=3), so a link opens it and Back works, and a click asks only for that page's rows: the
// bill page itself is not loaded again. Pages already read are kept while they are of one version
// of the list; when an answer is of another, they start again from it, and a line under the rows says
// so. The pager sits above the rows, so rows of any height never move it, and it answers a click at
// once, before the rows arrive.
import Link from "next/link";
import { noPositionNote } from "@/lib/data/lobbyingLabels";
import { usePathname, useSearchParams } from "next/navigation";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { useEffect, useLayoutEffect, useRef, useState, type MouseEvent } from "react";
import { entryKey } from "@/components/BackLink";
import { displayFiler } from "@/lib/filerName";
import { More } from "@/components/More";
import { OutLink } from "@/components/OutLink";
import { Pager } from "@/components/Pager";
import { Swap } from "@/components/Swap";
import { Grow } from "@/components/Unfold";
import { LdaNotice, LobbySource } from "@/components/lobbying/LobbySource";
import { ReportedPositions } from "@/components/lobbying/ReportedPositions";
import { formatCount, formatDate, plural } from "@/lib/format";
import { countNouns, filingLabel, orgHref, periodRange, type LobbyPlace } from "@/lib/data/lobbyingLabels";
import type { BillLobbying as Data, BillRegistration } from "@/lib/data/lobbyingPublic";
import { capitalizeFirst } from "@/lib/sources";
import { pageNumber, rangeSummary } from "@/lib/paging";
import { isPlainClick } from "@/lib/panel";
import { safeExternalUrl } from "@/lib/url";
import { useHeld } from "@/lib/useHeld";
import { recall, remember } from "@/lib/tabMemory";

/** The rows on screen, which stay until the next page's rows arrive. */
type State = { status: "loading" | "error" | "done"; data: Data | null };

/**
 * Keep a page beside the ones already read. Pages of another version of the list are dropped first:
 * an organization that moved between them would show twice or not at all. Says whether it did.
 */
function keep(seen: Map<number, Data>, page: number, data: Data): boolean {
  const other = [...seen.values()].some((d) => d.version !== data.version);
  if (other) seen.clear();
  seen.set(page, data);
  return other;
}

/** Each history entry's rows as the reader left them (K-1029): at most ROWS_KEPT, newest last. */
const rowsKept = new Map<string, { minHeight: string; open: number[] }>();
const ROWS_KEPT = 30;
function noteRows(key: string, v: { minHeight: string; open: number[] }) {
  rowsKept.delete(key);
  rowsKept.set(key, v);
  while (rowsKept.size > ROWS_KEPT) rowsKept.delete(rowsKept.keys().next().value!);
}

/** Firms named in a row before the rest are folded. */
const FIRMS_SHOWN = 3;
/** The query parameter that holds the page. */
const PARAM = "lobbying";
/** How long a page waits before it is asked for when the page before it has not arrived yet. */
const SETTLE_MS = 150;

/** The address of one page of a bill's organizations: the request, and its key in the tab's memory. */
const pageUrl = (billId: string, page: number) => `/lobbying/bills/${billId}${page > 1 ? `?page=${page}` : ""}`;

/** The request for it: from an alert, one that no cache answers. */
const askUrl = (billId: string, page: number, event: string | null) =>
  event ? `/lobbying/bills/${billId}?${page > 1 ? `page=${page}&` : ""}event=${encodeURIComponent(event)}` : pageUrl(billId, page);

const pageIn = (search: string) => pageNumber(new URLSearchParams(search).get(PARAM) ?? undefined);

/** This address with another page of organizations, every other parameter kept. */
function pageHref(pathname: string, search: string, n: number): string {
  const params = new URLSearchParams(search);
  if (n > 1) params.set(PARAM, String(n));
  else params.delete(PARAM);
  const query = params.toString();
  return `${pathname}${query ? `?${query}` : ""}#lobbying`;
}

export function BillLobbying({
  billId,
  abbr,
  named,
  className = "section",
}: {
  billId: string;
  abbr: string;
  /** The legislature's lobbying source names bills (`lobbyNamed` of the bill's detail). */
  named?: boolean;
  className?: string;
}) {
  // A bill cached before the detail carried `lobbyNamed` still has its section in the two built-in places.
  const place: LobbyPlace | null = named || abbr === "wa" || abbr === "us" ? abbr : null;
  const pathname = usePathname() ?? "";
  const search = useSearchParams()?.toString() ?? "";
  const [page, setPage] = useState(() => pageIn(search));
  // A page this tab has read starts drawn, so Back returns to the section at its full height
  // (K-1029, decision 0900).
  const [restored] = useState(() => (place ? recall<Data>(pageUrl(billId, pageIn(search))) : undefined));
  const [state, setState] = useState<State>(() => (restored ? { status: "done", data: restored.value } : { status: "loading", data: null }));
  // A restored page counts as read, so a newer list that replaces it is noticed; a stale one is
  // still asked for again below.
  const seen = useRef(new Map<number, Data>(restored ? [[pageIn(search), restored.value]] : []));
  const stale = useRef<Data | null>(restored && !restored.fresh ? restored.value : null);
  const waiting = useRef(false);
  // The list changed under the reader, who has not started from its first page since.
  const [changed, setChanged] = useState(false);
  const fresh = useRef(false);
  // Opened from an alert (?event=): the filing it names may be newer than any copy of the rows this
  // browser or the server holds, so they are read again (K-1041).
  const event = new URLSearchParams(search).get("event");
  const opened = useRef<string | null>(null);
  const box = useRef<HTMLDivElement>(null);

  // Back, Forward, or a link changed the address. The window's own address is read, because the
  // router's copy can still be a click behind.
  useEffect(() => setPage(pageIn(window.location.search)), [search]);

  // The rows of the page the reader is on. A click cancels the request before it, so a late answer
  // never replaces a newer page, and quick clicks ask only for the page they end on.
  useEffect(() => {
    if (!place) return;
    if (event && opened.current !== event) {
      opened.current = event;
      fresh.current = true;
      seen.current.clear();
    }
    const held = seen.current.get(page);
    if (held && held !== stale.current) {
      waiting.current = false;
      if (held.page === 1) setChanged(false);
      setState({ status: "done", data: held });
      return;
    }
    // A kept page is used only while it is of the list on screen: after a change, the tab's copies
    // are of the old list too, so they are asked for again, as the browser's are.
    const kept = recall<Data>(pageUrl(billId, page));
    const onScreen = seen.current.values().next().value?.version;
    if (kept?.fresh && !fresh.current && (onScreen === undefined || onScreen === kept.value.version)) {
      waiting.current = false;
      const other = keep(seen.current, page, kept.value);
      if (kept.value.page === 1) setChanged(false);
      else if (other) setChanged(true);
      setState((s) => (s.status === "done" && s.data === kept.value ? s : { status: "done", data: kept.value }));
      return;
    }
    const controller = new AbortController();
    const ask = () =>
      // After a change, or from an alert, the browser's own copies may be of the old list.
      fetch(askUrl(billId, page, fresh.current ? event : null), { signal: controller.signal, cache: fresh.current ? "reload" : "default" })
        .then((r) => (r.ok ? (r.json() as Promise<Data>) : Promise.reject(new Error(String(r.status)))))
        .then((data) => {
          if (controller.signal.aborted) return;
          waiting.current = false;
          stale.current = null;
          remember(pageUrl(billId, page), data);
          const other = keep(seen.current, page, data);
          if (other) fresh.current = true;
          if (data.page === 1) setChanged(false);
          else if (other) setChanged(true);
          setState({ status: "done", data });
        })
        .catch((error: unknown) => {
          if (controller.signal.aborted) return;
          console.warn("bill lobbying", error);
          waiting.current = false;
          setState((s) => ({ status: "error", data: s.data }));
        });
    setState((s) => ({ status: "loading", data: s.data }));
    const timer = setTimeout(ask, waiting.current ? SETTLE_MS : 0);
    waiting.current = true;
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [billId, place, page, event]);

  // The rows' box never gets shorter while a reader pages, so a short last page moves nothing under
  // it. A new width starts over, since every row wraps anew.
  useEffect(() => {
    let width = window.innerWidth;
    const reset = () => {
      if (window.innerWidth === width) return;
      width = window.innerWidth;
      if (box.current) box.current.style.minHeight = "";
    };
    window.addEventListener("resize", reset);
    return () => window.removeEventListener("resize", reset);
  }, []);

  // Back returns to the rows as they were: their held height (a short last page) and the filings
  // the reader opened. Noted for this history entry on any click, before a link leaves it, and set
  // again before the restored rows are painted (K-1029).
  useEffect(() => {
    const snap = () => {
      const el = box.current;
      if (!el) return;
      const open = [...el.querySelectorAll("details")].flatMap((d, i) => (d.open ? [i] : []));
      noteRows(`${entryKey()}|${billId}`, { minHeight: el.style.minHeight, open });
    };
    document.addEventListener("click", snap, true);
    window.addEventListener("pagehide", snap);
    return () => {
      document.removeEventListener("click", snap, true);
      window.removeEventListener("pagehide", snap);
    };
  }, [billId]);
  const placed = useRef(false);
  useLayoutEffect(() => {
    if (placed.current || !box.current) return;
    placed.current = true;
    const r = rowsKept.get(`${entryKey()}|${billId}`);
    if (!r) return;
    if (r.minHeight) box.current.style.minHeight = r.minHeight;
    const all = box.current.querySelectorAll("details");
    for (const i of r.open) if (all[i]) all[i].open = true;
  });

  function onPagerClick(e: MouseEvent<HTMLDivElement>) {
    const link = (e.target as Element).closest("a");
    if (!link || e.defaultPrevented || !isPlainClick(e)) return;
    e.preventDefault();
    const n = pageIn(new URL(link.href).search);
    if (box.current) box.current.style.minHeight = `${box.current.offsetHeight}px`;
    setPage(n);
    window.history.pushState(null, "", pageHref(window.location.pathname, window.location.search, n));
  }

  // A Back that reloads the page holds the section's old height until its rows are drawn (K-1029).
  const held = useHeld("bill-lobbying", state.data !== null || state.status === "error");
  // The place has no lobbying source: the section folds away as it was, and what is under it moves up
  // once (K-1051).
  const none = !place || Boolean(state.data && !state.data.place);
  const { data, status }: State = none ? { data: null, status: "loading" } : state;
  // Only read once there is a place: without one, nothing is drawn.
  const at: LobbyPlace = place ?? "wa";
  const whose = at === "us" ? "federal LDA" : at === "wa" ? "Washington PDC" : (data?.placeName ?? "");
  const stated = Boolean(data?.orgs.some((o) => o.positions?.length));
  const pages = data ? Math.max(1, Math.ceil(data.total / data.size)) : 1;
  const current = Math.min(page, pages);
  const first = data ? (current - 1) * data.size + 1 : 0;
  const registrations = data?.registrations ?? [];
  const registered = data?.registrationTotal ?? registrations.length;
  return (
    <Grow as="section" show={!none} className={className} id="lobbying" aria-labelledby="lobbying-h" aria-busy={status === "loading"} data-held="bill-lobbying" boxRef={held}>
      {/* K-1051: the waiting block gives way to what was found in one move; the heading stays. */}
      <Swap block still="h2" view={data ? (data.orgs.length === 0 ? "none" : "rows") : status === "loading" ? "wait" : "error"}>
        <div className="section-head">
          <h2 id="lobbying-h">Lobbying</h2>
          {data ? <LobbySource place={at} readAt={data.readAt} adapter={data.adapter} /> : null}
        </div>
        {!data && status === "loading" ? (
          <div className="lobby-wait" aria-hidden="true" />
        ) : !data ? (
          <p className="empty">Lobbying reports could not be loaded. Reload the page to try again.</p>
        ) : data.orgs.length === 0 ? (
          <p className="empty">
            {data.readAt
              ? `No ${whose} lobbying report names this bill.`
              : `The ${whose} lobbying reports are not ready to search by bill yet.`}{" "}
            <Link href={`/lobbying?j=${at}`}>See all lobbying</Link>.
          </p>
        ) : (
          <>
            <p className="note">
              {plural(data.total, "organization")} reported lobbying on this bill.{" "}
              {stated
                ? `A position is shown as ${whose}'s ${countNouns(at, "report").many} state it.`
                : noPositionNote([at], "the organizations shown", "A report names a bill; it does not say whether the organization supported or opposed it.")}
              {registered > 0 ? (
                <>
                  {" "}
                  <a href="#lobbying-registrations">See {plural(registered, "registration")}</a>.
                </>
              ) : null}
            </p>
            {pages > 1 ? (
              // No router inside: a pager link would otherwise fetch the whole bill page ahead.
              <AppRouterContext.Provider value={null}>
                <div onClick={onPagerClick}>
                  {/* On its own line, where it fits at every width, so no page's numbers wrap and move the rows. */}
                  <p className="note" data-range="" style={{ margin: "16px 0 -12px", whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>
                    {rangeSummary(
                      { one: "Organization", many: "Organizations" },
                      first,
                      Math.min(data.size, data.total - first + 1),
                      data.total,
                    )}
                  </p>
                  <Pager
                    label="Pages of organizations"
                    prevLabel="Previous"
                    nextLabel="Next"
                    pages={{ current, total: pages, href: (n) => pageHref(pathname, search, n) }}
                  />
                </div>
              </AppRouterContext.Provider>
            ) : null}
            <div ref={box} style={{ marginTop: pages > 1 ? 16 : undefined, opacity: data.page === current ? undefined : 0.55 }}>
              {status === "error" ? (
                <p className="empty">This page of organizations could not be loaded. Choose another page, or reload to try again.</p>
              ) : (
                <BillLobbyingTable place={at} data={data} />
              )}
            </div>
            {changed ? (
              <p className="note" role="status">
                This list changed while you were reading it. Start again from page 1 to see every organization once.
              </p>
            ) : null}
          </>
        )}
        {data && registrations.length > 0 ? <BillRegistrations rows={registrations} total={registered} /> : null}
        {data && at === "us" && (data.orgs.length > 0 || registrations.length > 0) ? <LdaNotice readAt={data.readAt} /> : null}
      </Swap>
    </Grow>
  );
}

/**
 * The organizations that named the bill when they registered to lobby (K-1041, decision 0911): what a
 * "New lobbying registration" alert is about. In a table of their own, since a registration reports
 * no period and no money.
 */
export function BillRegistrations({ rows, total }: { rows: BillRegistration[]; total: number }) {
  return (
    <div id="lobbying-registrations" style={{ marginTop: 24, scrollMarginTop: 96 }}>
      <h3 className="lobby-h3">Registrations</h3>
      <p className="note">
        {plural(total, "organization")} named this bill when registering to lobby. A registration reports no spending.
        {total > rows.length ? ` The newest ${rows.length} are listed.` : null}
      </p>
      <div className="scroll-x">
        <table className="t lobby-table stack" style={{ tableLayout: "fixed" }}>
          <thead>
            <tr>
              <th scope="col">Organization</th>
              <th scope="col" style={{ width: "22%" }}>Posted</th>
              <th scope="col" style={{ width: "42%" }}>Registrations</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((o) => (
              <tr key={o.orgId}>
                <td>
                  {o.page ? (
                    <Link href={orgHref(o.orgId)} prefetch={false}>
                      {o.name}
                    </Link>
                  ) : (
                    o.name
                  )}
                </td>
                <td data-label="Posted">{formatDate(o.posted)}</td>
                <td data-label="Registrations">
                  {o.filings.map((f) => (
                    <span key={f.url} className="block">
                      <OutLink href={f.url} fallback={displayFiler(f.filer)}>
                        {displayFiler(f.filer)}
                      </OutLink>
                    </span>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

type Filing = Data["orgs"][number]["filings"][number];

function FilingLink({ filing }: { filing: Filing }) {
  return (
    <OutLink href={filing.url} fallback={displayFiler(filing.filer)}>
      {displayFiler(filing.filer)}
    </OutLink>
  );
}

/**
 * The firms that filed, each once with how many reports, linked to its newest one (K-978). The others
 * are folded with their months: every report with a link keeps it, and no firm is left unnamed.
 */
function FilingsCell({ place, filings, count }: { place: LobbyPlace; filings: Filing[]; count: number }) {
  const firms = new Map<string, Filing[]>();
  for (const f of filings) {
    const key = f.key || f.filer;
    firms.set(key, [...(firms.get(key) ?? []), f]);
  }
  const shown = [...firms.values()].slice(0, FIRMS_SHOWN);
  const inline = new Set(shown.map((list) => list[0]!));
  const rest = filings.filter((f) => !inline.has(f));
  const fold = firms.size > FIRMS_SHOWN || rest.some((f) => safeExternalUrl(f.url));
  return (
    <>
      {shown.map((list) => (
        <span key={list[0]!.key || list[0]!.filer} className="block">
          <FilingLink filing={list[0]!} />
          {list.length > 1 ? `, ${plural(list.length, countNouns(place, "report").one)}` : null}
        </span>
      ))}
      {fold ? (
        <More label={`Show all ${formatCount(count)} ${countNouns(place, "filing").many}`}>
          <ul className="lobby-list">
            {rest.map((f, i) => (
              <li key={`${f.url}-${i}`}>
                <FilingLink filing={f} />
                <span className="note">, {filingLabel(place, f.start, f.end)}</span>
              </li>
            ))}
          </ul>
        </More>
      ) : null}
    </>
  );
}

/** The organizations and every filing that names the bill, newest first. */
export function BillLobbyingTable({ place, data }: { place: LobbyPlace; data: Data }) {
  const stated = data.orgs.some((o) => o.positions?.length);
  const filed = capitalizeFirst(countNouns(place, "filing").many);
  return (
    <div className="scroll-x">
      {/* Fixed columns, so they stay where they are from page to page (K-976). */}
      <table className="t lobby-table stack" style={{ tableLayout: "fixed" }}>
        <thead>
          <tr>
            <th scope="col">Organization</th>
            {stated ? <th scope="col" style={{ width: "20%" }}>Position</th> : null}
            <th scope="col" style={{ width: stated ? "16%" : "22%" }}>Reported</th>
            <th scope="col" style={{ width: stated ? "34%" : "42%" }}>{filed}</th>
          </tr>
        </thead>
        <tbody>
          {data.orgs.map((o) => (
            <tr key={o.orgId}>
              <td>
                <Link href={orgHref(o.orgId)} prefetch={false}>
                  {o.name}
                </Link>
              </td>
              {stated ? (
                <td data-label="Position">
                  <ReportedPositions positions={o.positions} />
                </td>
              ) : null}
              <td data-label="Reported">
                {periodRange(place, o.first, o.last)}
              </td>
              <td data-label={filed}>
                <FilingsCell place={place} filings={o.filings} count={o.filingCount} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
