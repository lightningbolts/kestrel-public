// The topic comparison body shared by the public page and its workspace version (K-951). The
// public page passes no workspace; a workspace adds saving, alerts, list adds, side-by-side states
// and export. All reads live in lib/topics/reads.ts; the components below only draw them.
import Link from "next/link";
import { Suspense, type ReactNode } from "react";
import { InPlace } from "@/components/InPlace";
import { CardMenu } from "@/components/CardMenu";
import { Segmented } from "@/components/Segmented";
import { Pager } from "@/components/Pager";
import { SourceLine } from "@/components/SourceLine";
import { OtherSources } from "@/components/OtherLegislatures";
import { PhoneRows } from "@/components/PhoneRows";
import { later } from "@/lib/phoneRows";
import { StageBar } from "@/components/StageBar";
import { RevealState } from "@/components/topics/RevealState";
import { TopicForm } from "@/components/topics/TopicForm";
import { WiderTopics } from "@/components/topics/WiderTopics";
import { SourcesLoading, TopicLoading, TopicResultsLoading } from "@/components/topics/TopicLoading";
import { TopicPolicies, currentPolicy } from "@/components/topics/TopicPolicies";
import { PolicyProposals } from "@/components/topics/PolicyProposals";
import { policyTopic } from "@/lib/topics/policies";
import { CompareLaw } from "@/components/topics/CompareLaw";
import { lawLabel } from "@/lib/topics/law/key";
import { asPolicyTopic, freshIn } from "@/lib/topics/law/compare";
import type { LawRead } from "@/lib/topics/law/read";
import { TopicPeoplePanel } from "@/components/topics/TopicPeople";
import { TopicMap, type TopicMapRow } from "@/components/topics/TopicMap";
import {
  ALL,
  ALL_LEGISLATURES,
  ALL_SECTIONS,
  ALL_YEARS,
  COPY,
  HOUSE,
  NO_HEADINGS,
  NOT_LOADED,
  SENATE,
  fill,
} from "@/lib/topics/copy";
import {
  billsListHref,
  closeStateHref,
  filtersOf,
  statePanelHref,
  termsInWords,
  topicHref,
  type TopicAddress,
  type TopicFilters,
  type TopicSort,
} from "@/lib/topics/address";
import {
  stateRows,
  topicBills,
  topicSections,
  type StateRow,
  type TopicCube,
  type TopicHeadings,
} from "@/lib/data/topicCompare";
import type { TextHit } from "@/lib/data/textSearch";
import { legislatureName } from "@/lib/congress";
import { formatCount, formatDate, plural, sharedZone } from "@/lib/format";
import { rangeSummary } from "@/lib/paging";
import type { Stage } from "@/lib/stages";
import type { Topic } from "@/lib/topics/interpret";
import { widerTopics } from "@/lib/topics/interpret";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import {
  filterWords,
  headingName,
  joinNames,
  placeLabel,
} from "@/lib/topics/display";
import {
  onOneConnection,
  publicConnection,
  sharedRead,
  type PublicConnection,
} from "@/lib/cache";
import {
  readCube,
  sourcesAsOf,
  readFulltext,
  readHeadings,
  readPartCounts,
  readPeople,
  readProposals,
  readSources,
  readStateSources,
  settleRest,
  timed,
  topicToday,
  type ReadResult,
  type SourceRead,
} from "@/lib/topics/reads";

export type TopicStateAdd = {
  canEdit: boolean;
  formId: string;
  render: (rowCount: number) => ReactNode;
};

export type TopicPageViewProps = {
  /** Full-width bands behind the sections: the public frame only, since they would cross the workspace menu. */
  bands?: boolean;
  addr: TopicAddress;
  /** Workspace extras, built by the workspace page so public pages never import them. */
  topActions?: ReactNode;
  savedPanel?: ReactNode;
  sideBySide?: (loaded: TopicCube["loaded"], sources: ReactNode) => ReactNode;
  stateAdd?: TopicStateAdd;
  billBase?: string;
  billsListBase?: string;
  /** What readers' models have read of the law on this topic (K-1082); null when it is not offered. */
  lawRead?: LawRead | null;
};

// --- Shared display helpers --------------------------------------------------------------------

function timeoutPanel() {
  return (
    <section className="section panel">
      <p className="empty box" role="status">
        {COPY.timeout}
      </p>
    </section>
  );
}

function noMatchPanel() {
  return (
    <section className="section panel">
      <div className="section-head k-head">
        <h2>{COPY.no_match_title}</h2>
      </div>
      <p className="empty box">{COPY.no_match_body}</p>
    </section>
  );
}

// --- The answer --------------------------------------------------------------------------------

const OUTCOMES = [
  { status: "enacted", label: COPY.group_enacted },
  { status: "open", label: COPY.group_open },
  { status: "ended", label: COPY.group_ended },
] as const;

/**
 * What the search found, before any map or table (K-1064, decision 0928): how many bills in how many
 * legislatures, what became of them, and where most of them are. The outcomes are the status filter,
 * so a count and the way to see only those bills are one control.
 */
function TopicAnswer({
  addr,
  rows,
  every,
  windows,
}: {
  addr: TopicAddress;
  /** Rows under the filters in force, and under all of them but the status. */
  rows: StateRow[];
  every: StateRow[];
  windows: readonly string[];
}) {
  const total = rows.reduce((n, r) => n + r.total, 0);
  const withBills = rows.filter((r) => r.total > 0);
  const top = [...withBills].sort((a, b) => b.total - a.total || a.name.localeCompare(b.name)).slice(0, 3);
  const sum = (k: "enacted" | "open" | "ended") => every.reduce((n, r) => n + r[k], 0);
  const counts = { enacted: sum("enacted"), open: sum("open"), ended: sum("ended") };
  const all = counts.enacted + counts.open + counts.ended;
  let x = 0;
  return (
    <>
      <div className="section-head k-head">
        <h2 id="topic-answer-title">{`${plural(total, "bill")} in ${plural(withBills.length, "legislature")}`}</h2>
        <TopicFilters addr={addr} windows={windows} />
      </div>
      {/* The outcomes' shares, for the eye; the links under it carry the numbers. */}
      <svg className="topic-split" viewBox="0 0 100 1" preserveAspectRatio="none" aria-hidden="true">
        {OUTCOMES.map(({ status }) => {
          const w = all ? (counts[status] / all) * 100 : 0;
          const at = x;
          x += w;
          return <rect key={status} className={`topic-split-${status}`} x={at} y="0" width={w} height="1" />;
        })}
      </svg>
      <ul className="topic-outcomes" aria-label="Status" data-hold-nav="">
        <li>
          <Link
            href={topicHref(addr, { status: null })}
            aria-current={addr.status ? undefined : "true"}
            scroll={false}
            data-keep-scroll=""
            prefetch={false}
          >
            <strong>{formatCount(all)}</strong> <span>{ALL}</span>
          </Link>
        </li>
        {OUTCOMES.map(({ status, label }) => (
          <li key={status}>
            <Link
              href={topicHref(addr, { status })}
              aria-current={addr.status === status ? "true" : undefined}
              scroll={false}
              data-keep-scroll=""
              prefetch={false}
            >
              <strong>{formatCount(counts[status])}</strong>{" "}
              <span>
                <i className={`swatch topic-split-${status}`} aria-hidden="true" />
                {label}
              </span>
            </Link>
          </li>
        ))}
      </ul>
      {top.length > 0 ? (
        <p className="topic-most" data-topic-most="">
          {COPY.most_in}{" "}
          {top.map((r, i) => (
            <span key={r.abbr}>
              {i > 0 ? ", " : null}
              {legislatureName(r)}{" "}
              <Link className="fig" href={statePanelHref(addr, r.abbr)} prefetch={false} aria-label={`${legislatureName(r)}: ${plural(r.total, "bill")}`}>
                {formatCount(r.total)}
              </Link>
            </span>
          ))}
          .
        </p>
      ) : null}
    </>
  );
}

// --- Filters -----------------------------------------------------------------------------------

function TopicFilters({ addr, windows }: { addr: TopicAddress; windows: readonly string[] }) {
  const on = [addr.years, addr.chamber].filter(Boolean).length;
  const yearOptions = addr.years && !windows.includes(addr.years) ? [addr.years, ...windows] : [...windows];
  const years = [
    { value: "", label: ALL_YEARS, href: topicHref(addr, { years: null }) },
    ...yearOptions.map((w) => ({ value: w, label: w, href: topicHref(addr, { years: w }) })),
  ];
  const chambers = [
    { value: "", label: ALL, href: topicHref(addr, { chamber: null }) },
    { value: "lower", label: HOUSE, href: topicHref(addr, { chamber: "lower" }) },
    { value: "upper", label: SENATE, href: topicHref(addr, { chamber: "upper" }) },
  ];
  return (
    <div className="topic-filters" data-hold-nav="">
      {/* Closed until asked for (decision 0927), as a card under a button that never moves (K-1067).
          Status is the outcomes under the answer, and the table's heads set its order (decision 0928). */}
      <CardMenu className="topic-filter-card" label={on > 0 ? `Years and chamber (${on})` : "Years and chamber"}>
        <div className="topic-filter-row">
        <div className="topic-filter-field">
          <span className="label">Years</span>
          <Segmented label="Years" current={addr.years ?? ""} options={years} />
        </div>
        <div className="topic-filter-field">
          <span className="label">Chamber</span>
          <Segmented label="Chamber" current={addr.chamber ?? ""} options={chambers} />
        </div>
      </div>
      </CardMenu>
    </div>
  );
}

// --- Table panel -------------------------------------------------------------------------------

const SORT_COLUMN: Partial<Record<"name" | "total" | "enacted" | "open" | "recent", TopicSort>> = {
  name: "name",
  total: "total",
  enacted: "enacted",
  open: "open",
  recent: "recent",
};

function SortHead({
  label,
  sortKey,
  addr,
  className,
}: {
  label: string;
  sortKey?: TopicSort;
  addr: TopicAddress;
  className?: string;
}) {
  if (!sortKey) {
    return (
      <th scope="col" className={className}>
        {label}
      </th>
    );
  }
  const active = addr.sort === sortKey;
  const ariaSort = active ? (sortKey === "name" ? "ascending" : "descending") : undefined;
  return (
    <th scope="col" className={className} aria-sort={ariaSort}>
      <Link
        href={topicHref(addr, { sort: sortKey })}
        scroll={false}
        data-keep-scroll=""
        prefetch={false}
      >
        {label}
        {active ? (sortKey === "name" ? " ▲" : " ▼") : ""}
      </Link>
    </th>
  );
}

function TableHead({ addr }: { addr: TopicAddress }) {
  return (
    <thead>
      <tr>
        <SortHead label="Legislature" sortKey={SORT_COLUMN.name} addr={addr} />
        <SortHead label={COPY.total_column} sortKey={SORT_COLUMN.total} addr={addr} className="num" />
        <SortHead label={COPY.group_enacted} sortKey={SORT_COLUMN.enacted} addr={addr} className="num" />
        <SortHead label={COPY.group_open} sortKey={SORT_COLUMN.open} addr={addr} className="num" />
        <th scope="col" className="num">
          {COPY.group_ended}
        </th>
        <th scope="col" className="num">
          {COPY.headings_column}
        </th>
        <SortHead label="Latest action" sortKey={SORT_COLUMN.recent} addr={addr} />
      </tr>
    </thead>
  );
}

function CountCell({
  n,
  abbr,
  group,
  addr,
}: {
  n: number;
  abbr: string;
  group: "enacted" | "open" | "ended";
  addr: TopicAddress;
}) {
  if (n <= 0) return <span>{formatCount(n)}</span>;
  return (
    <Link
      className="fig"
      href={statePanelHref(addr, abbr, { group, show: "bills", page: 1 })}
      prefetch={false}
    >
      {formatCount(n)}
    </Link>
  );
}

function HeadingsCell({
  row,
  code,
  addr,
}: {
  row: StateRow;
  code: { abbr: string; sections: number | null; headed: boolean } | undefined;
  addr: TopicAddress;
}) {
  if (!code) return <span className="muted">{NOT_LOADED}</span>;
  if (!code.headed) return <span className="muted">{NO_HEADINGS}</span>;
  const n = row.headings ?? 0;
  if (n <= 0) return <span>{formatCount(n)}</span>;
  return (
    <Link
      className="fig"
      href={statePanelHref(addr, row.abbr, { show: "sections", page: 1 })}
      prefetch={false}
    >
      {formatCount(n)}
    </Link>
  );
}

function TableRows({
  rows,
  codeByAbbr,
  addr,
}: {
  rows: StateRow[];
  codeByAbbr: Map<string, { abbr: string; sections: number | null; headed: boolean }>;
  addr: TopicAddress;
}) {
  return (
    <tbody>
      {rows.map((row, i) => (
        <tr key={row.abbr} data-abbr={row.abbr} {...later(i)}>
          <td data-label="">
            <Link href={statePanelHref(addr, row.abbr)} prefetch={false}>
              {legislatureName(row)}
            </Link>
          </td>
          <td className="num" data-label={COPY.total_column}>
            {row.total > 0 ? (
              <Link className="fig" href={statePanelHref(addr, row.abbr, { show: "bills" })} prefetch={false}>
                {formatCount(row.total)}
              </Link>
            ) : (
              <span>0</span>
            )}
          </td>
          <td className="num" data-label={COPY.group_enacted}>
            <CountCell n={row.enacted} abbr={row.abbr} group="enacted" addr={addr} />
          </td>
          <td className="num" data-label={COPY.group_open}>
            <CountCell n={row.open} abbr={row.abbr} group="open" addr={addr} />
          </td>
          <td className="num" data-label={COPY.group_ended}>
            <CountCell n={row.ended} abbr={row.abbr} group="ended" addr={addr} />
          </td>
          <td className="num" data-label={COPY.headings_column}>
            <HeadingsCell row={row} code={codeByAbbr.get(row.abbr)} addr={addr} />
          </td>
          <td data-label="Latest action">
            {row.latest ? formatDate(row.latest) : <span className="muted">—</span>}
          </td>
        </tr>
      ))}
    </tbody>
  );
}

/** The legislatures the table shows before "Show N more". */
const TABLE_ROWS = 12;

async function TableBody({
  addr,
  cube,
  headingsPromise,
  sourcesPromise,
  filters,
}: {
  addr: TopicAddress;
  cube: TopicCube;
  headingsPromise: Promise<ReadResult<TopicHeadings>>;
  sourcesPromise: Promise<SourceRead[]>;
  filters: TopicFilters;
}) {
  const [headingsRes, sources] = await Promise.all([headingsPromise, sourcesPromise]);
  if (headingsRes.kind === "timeout") {
    return (
      <p className="empty box" role="status">
        {COPY.timeout}
      </p>
    );
  }
  const headings = headingsRes.value;
  const rows = stateRows(cube, headings, filters, addr.sort);
  const limited = addr.limitedPlaces;
  const shown = limited.length > 0 ? rows.filter((r) => limited.includes(r.abbr)) : rows;
  const mainRows = shown.filter((r) => r.total > 0);
  const zeroRows = shown.filter((r) => r.total === 0);
  // The first few are the answer; the rest are one click away in the same columns (K-1064). A fold
  // of two or three rows would cost more than it saves.
  const cut = mainRows.length > TABLE_ROWS + 3 ? TABLE_ROWS : mainRows.length;
  const restRows = mainRows.slice(cut);
  const hasFilters = Boolean(filters.window || filters.chamber || filters.status);
  const codeByAbbr = new Map(headings.codes.map((c) => [c.abbr, c] as const));
  const loadedByAbbr = new Map(cube.loaded.map((l) => [l.abbr, l] as const));
  const missingNames = headings.missing.map((m) => m.name);
  const unheadedNames = headings.codes
    .filter((c) => !c.headed)
    .map((c) => loadedByAbbr.get(c.abbr)?.name ?? TOPIC_PLACES[c.abbr] ?? c.abbr.toUpperCase());
  const timeZone = sharedZone(
    cube.loaded.map((l) => ({ legislature: l.abbr, timeZone: l.timeZone })),
  );
  return (
    <>
      {limited.length > 0 ? (
        <p className="note">
          {fill(COPY.places_only, {
            states: joinNames(limited.map((a) => placeLabel(a, loadedByAbbr.get(a)))),
          })}{" "}
          <Link href={topicHref(addr, { state: "all", page: 1 })} prefetch={false}>
            {ALL_LEGISLATURES}
          </Link>
        </p>
      ) : null}
      {/* No data-hold-nav here: the counts open the panel below, and the guard would scroll back up. */}
      <div>
        <PhoneRows total={cut} noun="legislatures">
          <div className="box scroll-x topic-table-wrap">
            <table className="t k-tbl stack" data-topic-table="">
              <TableHead addr={addr} />
              <TableRows rows={mainRows.slice(0, cut)} codeByAbbr={codeByAbbr} addr={addr} />
            </table>
          </div>
        </PhoneRows>
        {restRows.length > 0 ? (
          <details className="more topic-rest">
            <summary>{fill(COPY.rest, { count: formatCount(restRows.length) })}</summary>
            <div className="box scroll-x topic-table-wrap">
              <table className="t k-tbl stack" data-topic-table="">
                <TableHead addr={addr} />
                <TableRows rows={restRows} codeByAbbr={codeByAbbr} addr={addr} />
              </table>
            </div>
          </details>
        ) : null}
        {zeroRows.length > 0 ? (
          <details className="topic-others">
            <summary>
              {fill(hasFilters ? COPY.others_filtered : COPY.others_none, {
                count: formatCount(zeroRows.length),
              })}
            </summary>
            <div className="box scroll-x topic-table-wrap">
              <table className="t k-tbl stack" data-topic-table="">
                <TableHead addr={addr} />
                <TableRows rows={zeroRows} codeByAbbr={codeByAbbr} addr={addr} />
              </table>
            </div>
          </details>
        ) : null}
      </div>
      <details className="more topic-notes">
        <summary>{COPY.how_counted}</summary>
        <p className="note">{COPY.group_ended_help}</p>
        <p className="note">{COPY.headings_help}</p>
        <p className="note">{COPY.coverage_note}</p>
        {missingNames.length > 0 ? (
          <p className="note">{fill(COPY.codes_missing, { states: joinNames(missingNames) })}</p>
        ) : null}
        {unheadedNames.length > 0 ? (
          <p className="note">{fill(COPY.codes_unheaded, { states: joinNames(unheadedNames) })}</p>
        ) : null}
        {addr.active.parts.some((p) => p.local) ? <p className="note">{COPY.local_note}</p> : null}
      </details>
      <OtherSources sources={sources} timeZone={timeZone} />
    </>
  );
}

// --- State panel -------------------------------------------------------------------------------

function billHref(b: { id: string; href: string }, billBase?: string): string {
  return billBase ? `${billBase}/${b.id}` : b.href;
}

async function StatePanel({
  addr,
  cube,
  topic,
  stateAdd,
  billBase,
}: {
  addr: TopicAddress;
  cube: TopicCube;
  topic: Topic;
  stateAdd?: TopicStateAdd;
  billBase?: string;
}) {
  const abbr = addr.state!;
  const filters = filtersOf(addr);
  const group = addr.group ?? filters.status;
  const billsPage = addr.show === "sections" ? 1 : addr.page;
  const sectionsPage = addr.show === "sections" ? addr.page : 1;
  const billsKey = [
    "topic-bills",
    topic.bills,
    abbr,
    filters.window ?? "",
    filters.chamber ?? "",
    group ?? "",
    String(billsPage),
  ];
  const sectionsKey = ["topic-sections", topic.headings, abbr, String(sectionsPage)];
  const sourceKey = ["topic-state-source", topic.bills, abbr];
  const on = publicConnection();
  const billsPromise = timed(
    sharedRead(
      billsKey,
      (client) =>
        topicBills(client, {
          q: topic.bills,
          abbr,
          group,
          window: filters.window,
          chamber: filters.chamber,
          page: billsPage,
          pageSize: 25,
          today: topicToday(),
        }),
      { on },
    ),
  );
  const sectionsPromise = timed(
    sharedRead(
      sectionsKey,
      (client) =>
        topicSections(client, {
          q: topic.headings,
          abbr,
          page: sectionsPage,
          pageSize: addr.show === "sections" ? 25 : 10,
        }),
      { on },
    ),
  );
  const sourcePromise = sharedRead(sourceKey, (client) => readStateSources(client, abbr), {
    on,
  }).catch(() => ({
    reads: [] as SourceRead[],
    timeZone: null as string | null,
  }));
  const [billsRes, sectionsRes, sourceRes] = await onOneConnection(on, [
    billsPromise,
    sectionsPromise,
    sourcePromise,
  ]);
  if (billsRes.kind === "timeout" || sectionsRes.kind === "timeout") return timeoutPanel();
  const bills = billsRes.value;
  const sections = sectionsRes.value;
  const loaded = cube.loaded.find((l) => l.abbr === abbr);
  const name = placeLabel(abbr, loaded);
  const timeZone = sourceRes?.timeZone ?? loaded?.timeZone;
  const hasFilters = Boolean(addr.years || addr.chamber || addr.status || addr.group);
  const billsPages = Math.max(1, Math.ceil(bills.total / 25));
  const billsStart = bills.total === 0 ? 0 : (billsPage - 1) * 25 + 1;
  const sectionsPages = Math.max(1, Math.ceil(sections.total / 25));
  const sectionsStart = sections.total === 0 ? 0 : (sectionsPage - 1) * 25 + 1;
  const showSections = addr.show === "sections";
  const closeHref = closeStateHref(addr);
  const addFormId = stateAdd ? stateAdd.formId : undefined;
  return (
    <section className="section panel topic-state" id="state" tabIndex={-1}>
      <RevealState stamp={`${abbr}:${addr.group ?? ""}:${addr.show}`} />
      <div className="topic-state-head">
        <div className="section-head k-head">
          <h2>{fill(COPY.state_bills_title, { state: name })}</h2>
        </div>
        <Link className="btn small" href={closeHref} prefetch={false} scroll={false} data-keep-scroll="">
          {COPY.close_state}
        </Link>
      </div>
      <p className="topic-state-filters">{filterWords(addr)}</p>
      {bills.total === 0 && sections.total === 0 ? (
        <p className="empty box">
          {hasFilters ? COPY.none_in_state_filtered : COPY.none_in_state}
        </p>
      ) : (
        <>
          {bills.total > 0 ? (
            <>
              <div className="box scroll-x topic-table-wrap">
                <table className="t k-tbl stack" data-topic-bills="">
                  <thead>
                    <tr>
                      {stateAdd?.canEdit ? (
                        <th scope="col" className="col-pick">
                          <span className="sr-only">Select</span>
                        </th>
                      ) : null}
                      <th scope="col">Bill</th>
                      <th scope="col">Title</th>
                      <th scope="col">Stage</th>
                      <th scope="col">Session</th>
                      <th scope="col">Last action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {bills.rows.map((b) => (
                      <tr key={b.id}>
                        {stateAdd?.canEdit ? (
                          // K-1044: the workspace bill table's pick column: the label fills the
                          // cell, so the box keeps its place and its focus ring clears the edge.
                          <td data-label="Select" className="col-pick">
                            <label className="bulk-pick">
                              <input
                                type="checkbox"
                                name="bill"
                                value={b.id}
                                form={addFormId}
                                aria-label={`${b.identifier}, ${b.session}`}
                              />
                            </label>
                          </td>
                        ) : null}
                        <td data-label="Bill">
                          <Link className="bill-no" href={billHref(b, billBase)} prefetch={false}>
                            {b.identifier}
                          </Link>
                        </td>
                        <td data-label="Title">
                          <span className="clamp-3">
                            {b.title}
                          </span>
                        </td>
                        <td data-label="Stage">
                          <StageBar stage={b.stage as Stage} abbr={abbr} />
                        </td>
                        <td data-label="Session" className="col-session">{b.session}</td>
                        <td data-label="Last action">
                          {b.lastAction ? (
                            <span className="clamp-3">
                              {b.lastAction}
                            </span>
                          ) : null}
                          {b.lastActionOn ? (
                            <span className="when">{formatDate(b.lastActionOn)}</span>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {stateAdd?.canEdit ? stateAdd.render(bills.rows.length) : null}
              <Pager
                summary={rangeSummary(
                  { one: "Bill", many: "Bills" },
                  billsStart,
                  bills.rows.length,
                  bills.total,
                )}
                firstHref={billsPage > 1 ? topicHref(addr, { show: "bills", page: 1 }) : null}
                prevHref={
                  billsPage > 1 ? topicHref(addr, { show: "bills", page: billsPage - 1 }) : null
                }
                nextHref={
                  billsPage < billsPages
                    ? topicHref(addr, { show: "bills", page: billsPage + 1 })
                    : null
                }
              />
            </>
          ) : null}
          {sections.total > 0 ? (
            <>
              <h3>{fill(COPY.state_sections_title, { state: name })}</h3>
              <ul className="topic-sections">
                {sections.rows.map((s) => (
                  <li key={s.id}>
                    <Link className="topic-cite" href={s.href} prefetch={false}>
                      {s.cite}
                    </Link>
                    <span className="topic-heading">{headingName(s.heading)}</span>
                  </li>
                ))}
              </ul>
              {showSections ? (
                <Pager
                  summary={rangeSummary(
                    { one: "Section", many: "Sections" },
                    sectionsStart,
                    sections.rows.length,
                    sections.total,
                  )}
                  firstHref={
                    sectionsPage > 1
                      ? topicHref(addr, { show: "sections", page: 1 })
                      : null
                  }
                  prevHref={
                    sectionsPage > 1
                      ? topicHref(addr, { show: "sections", page: sectionsPage - 1 })
                      : null
                  }
                  nextHref={
                    sectionsPage < sectionsPages
                      ? topicHref(addr, { show: "sections", page: sectionsPage + 1 })
                      : null
                  }
                />
              ) : (
                <p className="note">
                  <Link
                    href={topicHref(addr, { show: "sections", page: 1 }, { hash: "#state" })}
                    prefetch={false}
                  >
                    {ALL_SECTIONS} ({formatCount(sections.total)})
                  </Link>
                </p>
              )}
            </>
          ) : null}
        </>
      )}
      <SourceLine sources={sourceRes?.reads ?? []} timeZone={timeZone} />
    </section>
  );
}

// --- Full text panel ---------------------------------------------------------------------------

async function MapSources({
  sourcesPromise,
  timeZone,
}: {
  sourcesPromise: Promise<SourceRead[]>;
  timeZone: string;
}) {
  const sources = await sourcesPromise;
  return <OtherSources sources={sources} timeZone={timeZone} />;
}

async function FulltextPanel({
  promise,
  sourcesPromise,
  timeZone,
  billBase,
}: {
  promise: Promise<ReadResult<{ hits: TextHit[] }>>;
  sourcesPromise: Promise<SourceRead[]>;
  timeZone: string;
  billBase?: string;
}) {
  const res = await promise;
  if (res.kind === "timeout") return null;
  const hits = res.value.hits.slice(0, 10);
  if (hits.length === 0) return null;
  const sources = await sourcesPromise;
  return (
    <section className="section panel">
      <div className="section-head k-head">
        <h2>{COPY.fulltext_title}</h2>
      </div>
      <p className="note">{COPY.fulltext_help}</p>
      <ul className="topic-fulltext-list">
        {hits.map((hit) => (
          <li key={hit.billId}>
            <Link
              href={billBase ? `${billBase}/${hit.billId}` : hit.path}
              prefetch={false}
            >
              {hit.abbr.toUpperCase()} {hit.identifier}
            </Link>
            <span className="topic-fulltext-title">{hit.title}</span>
          </li>
        ))}
      </ul>
      <OtherSources sources={sources} timeZone={timeZone} />
    </section>
  );
}

// --- Results (streamed) ------------------------------------------------------------------------

async function NoMatchResults({
  addr,
  cube,
  headings,
  sourcesPromise,
  fulltextPromise,
  widerCounts,
  billBase,
}: {
  addr: TopicAddress;
  cube: TopicCube;
  headings: TopicHeadings;
  sourcesPromise: Promise<SourceRead[]>;
  fulltextPromise: Promise<ReadResult<{ hits: TextHit[] }>>;
  widerCounts: Promise<{ key: string; bills: number }[] | null> | null;
  billBase?: string;
}) {
  const loadedByAbbr = new Map(cube.loaded.map((l) => [l.abbr, l] as const));
  const missingNames = headings.missing.map((m) => m.name);
  const unheadedNames = headings.codes
    .filter((c) => !c.headed)
    .map((c) => loadedByAbbr.get(c.abbr)?.name ?? TOPIC_PLACES[c.abbr] ?? c.abbr.toUpperCase());
  const sources = await sourcesPromise;
  const timeZone = sharedZone(
    cube.loaded.map((l) => ({ legislature: l.abbr, timeZone: l.timeZone })),
  );
  return (
    <>
      <section className="section panel" data-in-place="">
        <div className="section-head k-head">
          <h2>{COPY.no_match_title}</h2>
        </div>
        <p className="empty box">{COPY.no_match_body}</p>
        <div className="topic-notes">
          {missingNames.length > 0 ? (
            <p className="note">{fill(COPY.codes_missing, { states: joinNames(missingNames) })}</p>
          ) : null}
          {unheadedNames.length > 0 ? (
            <p className="note">{fill(COPY.codes_unheaded, { states: joinNames(unheadedNames) })}</p>
          ) : null}
          {addr.active.parts.some((p) => p.local) ? (
            <p className="note">{COPY.local_note}</p>
          ) : null}
        </div>
        <OtherSources sources={sources} timeZone={timeZone} />
      </section>
      {widerCounts ? <WiderTopics topic={addr.topic} addr={addr} counts={widerCounts} /> : null}
      <Suspense fallback={<TopicLoading panel />}>
        <FulltextPanel
          promise={fulltextPromise}
          sourcesPromise={sourcesPromise}
          timeZone={timeZone}
          billBase={billBase}
        />
      </Suspense>
    </>
  );
}

async function TopicResults({
  addr,
  cubePromise,
  headingsPromise,
  sourcesPromise,
  cubeOn,
  restOn,
  sideBySide,
  stateAdd,
  billBase,
}: {
  addr: TopicAddress;
  cubePromise: Promise<ReadResult<TopicCube>>;
  headingsPromise: Promise<ReadResult<TopicHeadings>>;
  sourcesPromise: Promise<SourceRead[]>;
  cubeOn: PublicConnection;
  restOn: PublicConnection;
  sideBySide?: (loaded: TopicCube["loaded"], sources: ReactNode) => ReactNode;
  stateAdd?: TopicStateAdd;
  billBase?: string;
}) {
  const [cubeRes] = await onOneConnection(cubeOn, [cubePromise]);
  if (!cubeRes || cubeRes.kind === "timeout") {
    settleRest(restOn, [headingsPromise, sourcesPromise]);
    return timeoutPanel();
  }
  const cube = cubeRes.value;
  const filters = filtersOf(addr);
  const unfilteredTotal = cube.cells.reduce((n, c) => n + c.bills, 0);
  let headingsForTable = headingsPromise;

  if (unfilteredTotal === 0) {
    let headingsEarly: ReadResult<TopicHeadings>;
    try {
      headingsEarly = await headingsPromise;
    } catch (error) {
      settleRest(restOn, [sourcesPromise]);
      throw error;
    }
    const headingsTotal =
      headingsEarly.kind === "ok"
        ? headingsEarly.value.counts.reduce((n, c) => n + c.headings, 0)
        : -1;
    if (headingsTotal === 0 && headingsEarly.kind === "ok") {
      const fulltextPromise = readFulltext(addr.topic, restOn);
      const widerParts = widerTopics(addr.topic.parts);
      const widerCounts =
        widerParts.length > 0 ? readPartCounts(widerParts, filters, restOn) : null;
      settleRest(restOn, [
        headingsPromise,
        sourcesPromise,
        fulltextPromise,
        ...(widerCounts ? [widerCounts] : []),
      ]);
      return (
        <NoMatchResults
          addr={addr}
          cube={cube}
          headings={headingsEarly.value}
          sourcesPromise={sourcesPromise}
          fulltextPromise={fulltextPromise}
          widerCounts={widerCounts}
          billBase={billBase}
        />
      );
    }
    headingsForTable = Promise.resolve(headingsEarly);
  }

  return renderResults({
    addr,
    activeTopic: addr.topic,
    cube,
    headingsPromise: headingsForTable,
    originalHeadings: headingsPromise,
    sourcesPromise,
    filters,
    unfilteredTotal,
    restOn,
    sideBySide,
    stateAdd,
    billBase,
  });
}

function renderResults({
  addr,
  activeTopic,
  cube,
  headingsPromise,
  originalHeadings,
  sourcesPromise,
  filters,
  unfilteredTotal,
  restOn,
  sideBySide,
  stateAdd,
  billBase,
}: {
  addr: TopicAddress;
  activeTopic: Topic;
  cube: TopicCube;
  headingsPromise: Promise<ReadResult<TopicHeadings>>;
  originalHeadings: Promise<ReadResult<TopicHeadings>>;
  sourcesPromise: Promise<SourceRead[]>;
  filters: TopicFilters;
  unfilteredTotal: number;
  restOn: PublicConnection;
  sideBySide?: (loaded: TopicCube["loaded"], sources: ReactNode) => ReactNode;
  stateAdd?: TopicStateAdd;
  billBase?: string;
}) {
  const mapRows = stateRows(cube, { counts: [], codes: [] }, filters, addr.sort);
  const totalBills = mapRows.reduce((n, r) => n + r.total, 0);
  const everyRow = addr.status ? stateRows(cube, { counts: [], codes: [] }, { ...filters, status: undefined }, addr.sort) : mapRows;
  const answer = <TopicAnswer addr={addr} rows={mapRows} every={everyRow} windows={cube.windows} />;
  const zone = sharedZone(cube.loaded.map((l) => ({ legislature: l.abbr, timeZone: l.timeZone })));
  if (unfilteredTotal > 0 && totalBills === 0) {
    settleRest(restOn, [originalHeadings, sourcesPromise]);
    const clearHref = topicHref(addr, {
      years: null,
      chamber: null,
      status: null,
      group: null,
      page: 1,
    });
    return (
      <>
        <section className="section panel topic-answer" data-in-place="">
          {answer}
          <p className="empty box">{COPY.no_match_filtered}</p>
          <p className="note">
            <Link href={clearHref} prefetch={false}>
              {COPY.clear_filters}
            </Link>
          </p>
        </section>
      </>
    );
  }
  const wantFulltext = activeTopic.parts.length > 1 || totalBills < 20;
  const fulltextPromise = wantFulltext ? readFulltext(activeTopic, restOn) : null;
  const widerParts = totalBills < 20 ? widerTopics(activeTopic.parts) : [];
  const widerCounts =
    widerParts.length > 0 ? readPartCounts(widerParts, filters, restOn) : null;
  settleRest(restOn, [
    originalHeadings,
    sourcesPromise,
    ...(fulltextPromise ? [fulltextPromise] : []),
    ...(widerCounts ? [widerCounts] : []),
  ]);
  const mapData: TopicMapRow[] = mapRows.map((r) => ({
    abbr: r.abbr,
    name: r.name,
    kind: r.kind,
    total: r.total,
  }));
  return (
    <>
      <section className="section panel topic-answer" data-in-place="">
        {answer}
        <TopicMap rows={mapData} totalBills={totalBills} addr={addr} />
        <Suspense fallback={<SourcesLoading />}>
          <MapSources sourcesPromise={sourcesPromise} timeZone={zone} />
        </Suspense>
      </section>
      {addr.state ? (
        <Suspense key={addr.state} fallback={<TopicLoading panel reveal={addr.state} />}>
          <StatePanel addr={addr} cube={cube} topic={activeTopic} stateAdd={stateAdd} billBase={billBase} />
        </Suspense>
      ) : null}
      <section className="section panel" data-in-place="">
        <div className="section-head k-head">
          <h2 id="topic-table-title">{COPY.table_title}</h2>
        </div>
        <Suspense key={addr.q} fallback={<TopicLoading />}>
          <TableBody
            addr={addr}
            cube={cube}
            headingsPromise={headingsPromise}
            sourcesPromise={sourcesPromise}
            filters={filters}
          />
        </Suspense>
      </section>
      {sideBySide ? (
        <Suspense fallback={<TopicLoading panel />}>
          {sideBySide(
            cube.loaded,
            <Suspense fallback={<SourcesLoading />}>
              <MapSources sourcesPromise={sourcesPromise} timeZone={zone} />
            </Suspense>,
          )}
        </Suspense>
      ) : null}
      {widerCounts ? <WiderTopics topic={activeTopic} addr={addr} counts={widerCounts} /> : null}
      {fulltextPromise ? (
        <Suspense key={`text ${addr.q}`} fallback={<TopicLoading panel />}>
          <FulltextPanel
            promise={fulltextPromise}
            sourcesPromise={sourcesPromise}
            timeZone={zone}
            billBase={billBase}
          />
        </Suspense>
      ) : null}
    </>
  );
}

const THINKING = { search: COPY.thinking_search, filter: COPY.thinking_filter, later: COPY.thinking_later };

// --- Page body ---------------------------------------------------------------------------------

export function TopicPageView({
  addr,
  topActions,
  savedPanel,
  sideBySide,
  stateAdd,
  billBase,
  billsListBase,
  bands = true,
  lawRead = null,
}: TopicPageViewProps) {
  const hasResults = Boolean(addr.q) && addr.topic.parts.length > 0;
  // The law was read on this connection already, before the page began (readTopicLaw).
  const cubeOn = hasResults ? (lawRead?.on ?? publicConnection()) : null;
  const restOn = hasResults ? publicConnection() : null;
  const cubePromise = cubeOn ? readCube(addr.active.bills, cubeOn) : null;
  const headingsPromise = restOn ? readHeadings(addr.active.headings, restOn) : null;
  // A broad topic's counts may be kept for hours (K-1093): no source line may claim to be newer.
  const allSources = restOn ? readSources(addr.active.bills, restOn) : null;
  const sourcesPromise = allSources ? sourcesAsOf(allSources, cubePromise!) : null;
  // Its own connection: the slowest read of the page must not hold back the counts or the sources.
  const peopleOn = hasResults ? publicConnection() : null;
  const people = peopleOn ? readPeople(addr.active.bills, peopleOn, cubePromise!) : null;
  if (peopleOn && people) settleRest(peopleOn, Object.values(people));
  const own = hasResults ? policyTopic(addr.topic.parts) : null;
  const stored = lawRead?.law ?? null;
  const law = own ?? (stored && stored.states.length > 0 ? asPolicyTopic(stored) : null);
  const compare = !own && hasResults && lawRead?.canCompare
    ? <CompareLaw q={addr.q} name={stored?.plan.name ?? lawLabel(addr.topic)} read={stored?.again?.read ?? freshIn(stored)} held={lawRead.held} again={stored?.again !== undefined} bare={law !== null} />
    : null;
  // The bills on the question shown, or on the whole topic where the question has no search of its own (K-1205).
  const policy = law ? currentPolicy(law, addr) : null;
  const billsOn = policy?.bills ?? addr.active.bills;
  const proposals = policy && allSources ? (() => {
    const promise = readProposals(billsOn);
    return (
      <div className="topic-proposals">
        <Suspense key={`bills ${billsOn}`} fallback={<TopicLoading />}>
          <PolicyProposals
            policy={policy}
            q={billsOn}
            promise={promise}
            billBase={billBase}
            billsListBase={billsListBase}
            sources={<Suspense fallback={<SourcesLoading />}><MapSources sourcesPromise={sourcesAsOf(allSources, promise.then((r) => (r.kind === "ok" ? { kind: "ok" as const, value: r.value.cube } : r)))} timeZone="America/New_York" /></Suspense>}
          />
        </Suspense>
      </div>
    );
  })() : null;
  const billsHref = billsListBase
    ? billsListHref(addr.active.bills, billsListBase)
    : billsListHref(addr.active.bills);
  return (
    <div className={bands ? "dash dash-bands topic-page" : "dash topic-page"}>
      <section className="section panel topic-box">
        <InPlace thinking={THINKING} />
        <TopicForm defaultValue={addr.q} basePath={addr.base} inPlace />
        {addr.topic.parts.length > 0 ? (
          <div className="topic-searched">
            <p>{fill(COPY.searched_for, { terms: termsInWords(addr.active.parts) })}</p>
            <div className="topic-actions">
              <Link className="btn small" href={billsHref} prefetch={false}>
                {COPY.bills_link}
              </Link>
              {topActions}
            </div>
          </div>
        ) : null}
        {savedPanel}
      </section>
      {!addr.q ? (
        <section className="section panel" data-in-place="">
          <p className="empty box">{COPY.empty_prompt}</p>
        </section>
      ) : addr.topic.parts.length === 0 ? (
        noMatchPanel()
      ) : (
        <>
          {law ? <TopicPolicies topic={law} addr={addr} action={compare} proposals={proposals} /> : compare}
          {/* The first search shows the results' shape. After it a new topic or filter keeps what is on
              screen, dimmed, until the new results arrive (InPlace, K-1067), so nothing jumps. */}
          <Suspense fallback={<TopicResultsLoading q={addr.q} />}>
            <TopicResults
              addr={addr}
              cubePromise={cubePromise!}
              headingsPromise={headingsPromise!}
              sourcesPromise={sourcesPromise!}
              cubeOn={cubeOn!}
              restOn={restOn!}
              sideBySide={sideBySide}
              stateAdd={stateAdd}
              billBase={billBase}
            />
          </Suspense>
          {/* The slowest read of the page, last on it. A new topic shows its place loading rather than hold
              the counts back until it is done (K-1130). */}
          <Suspense key={`people ${addr.q}`} fallback={<TopicLoading panel words={COPY.thinking_people} />}>
            <TopicPeoplePanel
              reads={people!}
              addr={addr}
              billBase={billBase}
              billsListBase={billsListBase}
              sources={<Suspense fallback={<SourcesLoading />}><MapSources sourcesPromise={sourcesAsOf(allSources!, people!.sponsors)} timeZone="America/New_York" /></Suspense>}
            />
          </Suspense>
        </>
      )}
    </div>
  );
}
