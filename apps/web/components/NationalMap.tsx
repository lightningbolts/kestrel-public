// The table under the dashboards map (K-51, K-27, spec section 7). It lists every legislature
// with every figure as a link to its bills, so it alone covers the map: the keyboard and
// screen-reader path, and the whole view when the browser cannot draw the map. The mode helpers
// the map uses are in lib/map/modes.ts. docs/decisions/0061-legislature-dashboards.md,
// docs/decisions/0082-maplibre-map.md
// The page renders it as a client component (components/LegislatureTables.tsx) from the same rows
// the map gets, so each row is sent to the browser once (K-415, decision 0473). A time's words can
// differ between the server's and a browser's Intl, so each <time> keeps the server's text.
import { legislatureName } from "@/lib/congress";
import Link from "next/link";
import type { SummaryMeasure } from "@/lib/data/dashboards";
import type { Legislature as FullLegislature } from "@/lib/data/dashboards";
import type { MapLegislature, MapSummary } from "@/lib/map/mapStates";

/** A table row: the map's copy of a legislature, plus the two fields only the table reads. */
export type Legislature = MapLegislature & Pick<FullLegislature, "kind" | "sessionName">;
import { sideLabel } from "@/lib/chambers";
import { formatAsOf, formatCount, plural } from "@/lib/format";
import { LAW_COPY, type LawLayer, type LawMeasure, type LayerSource } from "@/lib/map/law";
import { capitalizeFirst, newestBillRead, sourceName, type BehindSource } from "@/lib/sources";
import { NotCurrent } from "./NotCurrent";
import { control, MIN_BILLS, repFigure } from "@/lib/map/modes";
import { COPY } from "@/lib/map/copy";
import { MAP_KEYS } from "@/lib/map/state";
import { QueryLink } from "./QueryLink";
import { Fig } from "./Dashboard";
import { SeatBar } from "./SeatBar";
import { PhoneRows } from "./PhoneRows";
import { later } from "@/lib/phoneRows";

/** The table's columns, in order; each sorts the table. */
export const COLUMNS = [
  { key: "name", label: "Legislature" },
  // The Session column names the session these figures come from (UI test 2026-11-25, F-25).
  { key: "introduced", label: "Bills" },
  { key: "enacted", label: "Enacted" },
  { key: "enactment_rate", label: "Enactment rate" },
  { key: "acted_7d", label: "Acted on, last 7 days" },
  { key: "actions_per_week", label: "Actions a week" },
  { key: "median_days", label: "Median days to pass a chamber" },
  { key: "bipartisan_share", label: "Bipartisan share" },
  { key: "top_topic", label: "Rising topic" },
] as const;

/** The law layers' columns (K-594, decision 0622), after the bill figures and Residents per seat. */
export const LAW_COLUMNS = [
  { key: "orders_30d", label: "Orders, last 30 days" },
  { key: "orders_year", label: "Orders this year" },
  { key: "hearings_upcoming", label: "Hearings, next 14 days" },
  { key: "hearings_held", label: "Hearings held this session" },
  { key: "code_sections", label: "Code sections stored" },
  { key: "code_changed", label: "Code sections changed" },
] as const;

export type LawSortKey = (typeof LAW_COLUMNS)[number]["key"];
export type SortKey = (typeof COLUMNS)[number]["key"] | LawSortKey;

export function isLawSortKey(s: string | undefined): s is LawSortKey {
  return LAW_COLUMNS.some((c) => c.key === s);
}

export function isSortKey(s: string | undefined): s is SortKey {
  return COLUMNS.some((c) => c.key === s) || isLawSortKey(s);
}

/** The short column names a stacked phone row shows, next to its three figures (finding 28). */
const PHONE_LABELS: Partial<Record<SummaryMeasure, string>> = {
  introduced: "Bills",
  enacted: "Enacted",
  acted_7d: "Last 7 days",
};

/** One row's value under a sort key: a bill figure, or a law layer's count. */
function sortValue(l: Pick<Legislature, "figures" | "law">, key: Exclude<SortKey, "name">): number | undefined {
  return isLawSortKey(key) ? l.law?.figures[key as LawMeasure]?.value : l.figures[key as SummaryMeasure]?.value;
}

export function sortLegislatures<T extends Pick<Legislature, "name" | "figures" | "law">>(rows: T[], key: SortKey, dir: "asc" | "desc"): T[] {
  const sign = dir === "asc" ? 1 : -1;
  return [...rows].sort((a, b) => {
    if (key === "name") return sign * a.name.localeCompare(b.name);
    const x = sortValue(a, key);
    const y = sortValue(b, key);
    // A legislature without the figure goes last in either direction.
    if (x === undefined || y === undefined) return x === y ? a.name.localeCompare(b.name) : x === undefined ? 1 : -1;
    return x === y ? a.name.localeCompare(b.name) : sign * (x - y);
  });
}

function sortHref(query: string, key: SortKey, current: SortKey, dir: "asc" | "desc"): string {
  const next = key === current ? (dir === "asc" ? "desc" : "asc") : key === "name" ? "asc" : "desc";
  return `/dashboards?${query ? `${query}&` : ""}sort=${key}&dir=${next}`;
}

/**
 * A row's source cell: any source behind its freshness target first, named with its own last read,
 * then the newest read (UI test F-26). Times are in the legislature's own zone (decision 0114).
 */
function RowSource({
  src,
  behind,
  timeZone,
}: {
  src: { adapter: string | null; asOf: string | null } | null;
  behind: BehindSource[];
  timeZone: string;
}) {
  return (
    <>
      {behind.length > 0 ? (
        <strong className="not-current">
          <NotCurrent behind={behind} timeZone={timeZone} />{" "}
        </strong>
      ) : null}
      {src ? (
        <>
          {behind.length > 0 ? sourceName(src.adapter) : capitalizeFirst(sourceName(src.adapter))}, as of <time dateTime={String(src.asOf)} suppressHydrationWarning>{formatAsOf(src.asOf, timeZone)}</time>
        </>
      ) : (
        <span className="muted">No source yet</span>
      )}
    </>
  );
}

/** One law layer's count for a row, linked to the records behind it; "No data", never 0 (K-594). */
function LawCell({ l, measure }: { l: Legislature; measure: LawMeasure }) {
  const f = l.law?.figures[measure];
  if (!f) {
    return (
      <span className="muted" data-label="">
        {LAW_COPY.noData}
      </span>
    );
  }
  return f.href ? (
    <Link className="fig" href={f.href} prefetch={false}>
      {formatCount(f.value)}
    </Link>
  ) : (
    <span>{formatCount(f.value)}</span>
  );
}

/** The newest read behind a row's law layers, with its as-of time (K-594). */
function LawSource({ l }: { l: Legislature }) {
  const read = Object.entries(l.law?.sources ?? {})
    .filter(([, s]) => s?.asOf)
    .sort((a, b) => String(b[1]!.asOf).localeCompare(String(a[1]!.asOf)))[0];
  if (!read) return null;
  const [layer, src] = read as [LawLayer, LayerSource];
  return (
    <span className="note" data-law-source="">
      {" "}
      {LAW_COPY.layers[layer]}: {sourceName(src.adapter)}, as of{" "}
      <time dateTime={String(src.asOf)} suppressHydrationWarning>
        {formatAsOf(src.asOf, l.timeZone)}
      </time>
    </span>
  );
}

/** The row's bill figures cite the newest bill feed read, never the roster or the census (decision 0393). */
function newestSource(l: Legislature): { adapter: string | null; asOf: string | null } | null {
  return newestBillRead(l.sources);
}

/** The seats cite the newest read of the makeup panel's own sources. */
function newestSeatSource(sources: Legislature["sources"]): { adapter: string | null; asOf: string | null } | null {
  return [...sources].filter((x) => x.asOf).sort((a, b) => String(b.asOf).localeCompare(String(a.asOf)))[0] ?? null;
}

/** Every legislature, every figure as a link, sortable by any column; then the seats by party. */
export function LegislatureTable({
  rows,
  sort,
  dir,
  query = "",
  billType = "all",
}: {
  rows: Legislature[];
  sort: SortKey;
  dir: "asc" | "desc";
  /** The map's view and mode, kept when the table is sorted. */
  query?: string;
  /** The bill-type group the figures count (K-453), carried to each dashboard. */
  billType?: string;
}) {
  const typeQuery = billType === "all" ? "" : `?type=${billType}`;
  return (
    <>
      <FiguresTable rows={rows} sort={sort} dir={dir} query={query} typeQuery={typeQuery} />
      {/* Open by default: each chamber's seats are a bar now, not only numbers (K-163). */}
      <details className="kmap-seats-table" open>
        <summary>Seats by party in each chamber</summary>
        <ControlTable rows={rows} typeQuery={typeQuery} />
      </details>
    </>
  );
}

export function coverageNote(count: number, behind: boolean) {
  if (count < 50) return "Bill coverage may be incomplete";
  return behind ? "Source updates are behind" : null;
}

function FiguresTable({
  rows,
  sort,
  dir,
  query,
  typeQuery,
}: {
  rows: Legislature[];
  sort: SortKey;
  dir: "asc" | "desc";
  query: string;
  typeQuery: string;
}) {
  /** A sortable column heading. The map changes mode on the client, so the link reads the mode from the address. */
  const heading = (c: { key: SortKey; label: string }) => (
    <th
      key={c.key}
      scope="col"
      className={c.key === "name" ? undefined : "num"}
      aria-sort={c.key === sort ? (dir === "asc" ? "ascending" : "descending") : undefined}
    >
      <QueryLink href={sortHref(query, c.key, sort, dir)} keep={MAP_KEYS} scroll={false} data-keep-scroll="" data-label="">
        {c.label}
        {c.key === sort ? (dir === "asc" ? " ▲" : " ▼") : ""}
      </QueryLink>
    </th>
  );
  return (
    <PhoneRows total={rows.length} noun="legislatures">
      <div className="box scroll-x">
        <table className="t stack" data-legislatures="">
          <caption className="sr-only" data-label="">
            {COPY.tableCaption}
          </caption>
          <thead>
            <tr>
              {COLUMNS.map(heading)}
              <th scope="col" className="num">
                Residents per seat
              </th>
              {LAW_COLUMNS.map(heading)}
              <th scope="col">Session</th>
              <th scope="col">Source</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((l, i) => {
              const src = newestSource(l);
              const loaded = l.figures.introduced !== undefined;
              const note = loaded && !typeQuery ? coverageNote(l.figures.introduced!.value, l.notCurrent.length > 0) : null;
              return (
                <tr key={l.abbr} data-abbr={l.abbr} {...later(i)}>
                  <td>
                    <Link href={`/dashboards/${l.abbr}${typeQuery}`} prefetch={false}>{legislatureName(l)}</Link>
                    {note && <div className="note">{note}</div>}
                  </td>
                  {loaded ? (
                    COLUMNS.slice(1).map((c) => (
                      <td key={c.key} className="num" data-label={PHONE_LABELS[c.key as SummaryMeasure] ?? c.label}>
                        <FigureCell l={l} measure={c.key as SummaryMeasure} />
                      </td>
                    ))
                  ) : (
                    <td colSpan={COLUMNS.length - 1} className="muted">
                      {COPY.missing.notLoaded}
                    </td>
                  )}
                  <td className="num" data-representation="" data-label="Residents per seat">
                    <Representation l={l} />
                  </td>
                  {LAW_COLUMNS.map((c) => (
                    <td key={c.key} className="num" data-label={c.label}>
                      <LawCell l={l} measure={c.key} />
                    </td>
                  ))}
                  <td data-label="">{l.sessionName ?? ""}</td>
                  <td data-label="Source">
                    <RowSource src={src} behind={l.notCurrent} timeZone={l.timeZone} />
                    <LawSource l={l} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </PhoneRows>
  );
}

/**
 * True when no member of any chamber has a party (Nebraska): the same test as the dashboard job's
 * LABELLED_PARTY (maps.py), read from the seats the table already has, so it needs no query.
 */
export function nonpartisan(l: Legislature): boolean {
  const seats = l.chambers.flatMap((c) => c.seats);
  return seats.length > 0 && l.chambers.every((c) => c.seats.length > 0) && seats.every((f) => !f.grp?.trim() || /non.?partisan/i.test(f.grp));
}

/** The bipartisan share with fewer than MIN_BILLS bills with two or more sponsors behind it: the
 * figure that counts those bills. The enactment rate keeps its percentage, with the Bills column
 * beside it (decision 0395). */
function tooFew(l: Legislature, measure: SummaryMeasure): MapSummary | null {
  const behind = measure === "bipartisan_share" ? l.figures.multi_sponsor : undefined;
  return behind && behind.value < MIN_BILLS ? behind : null;
}

/** "{n} bills" (C-8 d), linked to the bills when there are any. "0 bills" has no list to link
 * to, so it is marked as words (data-label), like a session name (decision 0395). */
function BillCount({ f, n }: { f?: MapSummary; n: number }) {
  return f && n > 0 ? (
    <Fig f={f}>{plural(n, "bill")}</Fig>
  ) : (
    <span className="muted" data-label="">
      {plural(n, "bill")}
    </span>
  );
}

/**
 * One figure's cell (K-322): the figure, or for a percentage with fewer than 20 bills behind it
 * the count of those bills (AGENTS.md section 8), or what an empty cell means (copy C-8). A reason
 * the dashboard job does not store reads "Not loaded yet" (decision 0395).
 */
export function FigureCell({ l, measure }: { l: Legislature; measure: SummaryMeasure }) {
  const f = l.figures[measure];
  if (f) {
    const few = tooFew(l, measure);
    if (few) return <BillCount f={few} n={few.value} />;
    if (measure === "top_topic") {
      return (
        <>
          {f.label} <Fig f={f} />
        </>
      );
    }
    if (measure === "bipartisan_share" && l.figures.multi_sponsor) {
      return (
        <>
          <Fig f={f} /> of <Fig f={l.figures.multi_sponsor} />
        </>
      );
    }
    return <Fig f={f} />;
  }
  const reason = l.reasons[measure];
  if (measure === "bipartisan_share") {
    if (nonpartisan(l)) return <span className="muted">{COPY.missing.nonpartisan}</span>;
    // Members have parties, but none is a Democrat or a Republican (Puerto Rico).
    if (reason === "no_major_parties") return <span className="muted">{COPY.missing.no_major_parties}</span>;
    if (reason === "sponsors_unlinked" || reason === "prime_only") return <span className="muted">{COPY.missing[reason]}</span>;
    // No bill has two or more matched sponsors: a count of zero, not a gap.
    if (reason === "no_cosponsored_bills") return <BillCount f={l.figures.multi_sponsor} n={l.figures.multi_sponsor?.value ?? 0} />;
  }
  // No bill passed its first chamber, so no median.
  if (measure === "median_days" && reason === "no_passed_bills") return <BillCount n={0} />;
  // The row is loaded (FigureCell runs only then), so a missing topic is no rising topic.
  if (measure === "top_topic") return <span className="muted">{COPY.missing.noRisingTopic}</span>;
  return <span className="muted">{COPY.missing.notLoaded}</span>;
}

/** Residents per seat in each chamber, once population is loaded (the Representation mode).
 * Congress has none: the census figure is per state district (C-8 e). */
function Representation({ l }: { l: Legislature }) {
  const lower = repFigure(l, "lower");
  const upper = repFigure(l, "upper");
  if (!lower && !upper) {
    return <span className="muted">{l.kind === "federal" ? COPY.missing.stateDistricts : COPY.missing.notLoaded}</span>;
  }
  if (lower && upper && lower.id === upper.id) return <Fig f={lower} />;
  // Each chamber by its own name: "Assembly" in California, "House of Delegates" in Virginia.
  const name = (side: "lower" | "upper") =>
    sideLabel([l.chambers.find((c) => c.id.endsWith(`-${side}`))?.name], side);
  return (
    <>
      {lower ? (
        <>
          {name("lower")} <Fig f={lower} />
        </>
      ) : null}
      {lower && upper ? ", " : null}
      {upper ? (
        <>
          {name("upper")} <Fig f={upper} />
        </>
      ) : null}
    </>
  );
}

/** The makeup panel's newest source: the seats' source, not the bills'. */
function SourceCell({ l }: { l: Legislature }) {
  const src = l.makeup ? newestSeatSource(l.makeup.sources) : null;
  return (
    <td>
      <RowSource src={src} behind={l.makeup?.notCurrent ?? []} timeZone={l.timeZone} />
    </td>
  );
}

/** The Legislators mode's table: seats by party in each chamber as a stacked bar, each count and
 * share linking to its members. */
function ControlTable({ rows, typeQuery }: { rows: Legislature[]; typeQuery: string }) {
  return (
    <PhoneRows total={rows.length} noun="legislatures">
      <div className="box scroll-x">
        <table className="t" data-legislatures="">
          <caption className="sr-only">Every legislature, with seats by party in each chamber.</caption>
          <thead>
            <tr>
              <th scope="col">Legislature</th>
              <th scope="col">Seats by party</th>
              <th scope="col">Majority</th>
              <th scope="col">Source</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((l, i) => {
              const c = control(l.chambers);
              return (
                <tr key={l.abbr} data-seats-abbr={l.abbr} {...later(i)}>
                  <td>
                    <Link href={`/dashboards/${l.abbr}${typeQuery}`} prefetch={false}>{legislatureName(l)}</Link>
                  </td>
                  <td>
                    {l.chambers.every((ch) => ch.seats.length === 0) ? (
                      <span className="muted">{COPY.missing.notLoaded}</span>
                    ) : (
                      l.chambers.map((ch) => (
                        <div key={ch.id} className="seats-chamber">
                          <span className="seats-chamber-name">{ch.name}</span>
                          {ch.seats.length === 0 ? (
                            <>
                              : <span className="muted">{COPY.missing.notLoaded}</span>
                            </>
                          ) : (
                            <SeatBar seats={ch.seats} label={`${ch.name}: seats by party`} />
                          )}
                        </div>
                      ))
                    )}
                  </td>
                  <td>{c ? c.words.charAt(0).toUpperCase() + c.words.slice(1) : <span className="muted">{COPY.missing.notLoaded}</span>}</td>
                  <SourceCell l={l} />
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </PhoneRows>
  );
}
