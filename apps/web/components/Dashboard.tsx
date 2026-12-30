// Building blocks for the public dashboards (K-11, spec section 7 display rules):
// - every panel ends with its as-of time and its source (PanelSource);
// - every number is a link to the bills (or members) behind it (Fig);
// - a chart with fewer than 20 bills behind it shows a table instead (BarChart).
// Charts are plain SVG drawn here. Words that are not counts but contain digits (a session name,
// a date) carry `data-label` or sit in <time>, so the dashboard tests can tell them from numbers.
import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";
import type { Figure, Panel, PanelName } from "@/lib/data/dashboards";
import { figureHref } from "@/lib/figureHref";
import { formatDate, formatDateTime } from "@/lib/format";
import { formatValue, PANEL_TITLES } from "@/lib/dashboardFormat";
import { distinctReads, readSpanPhrase, sourcePhrase } from "@/lib/sources";
import { SourceList } from "./SourceLine";
import { partyKey } from "@/lib/party";

// The page's figure format and panel titles live in a React-free module so the facts builders
// (K-726) print a figure exactly as the page does. Re-exported here for the page's own importers.
export { formatPace, formatValue, pacePlaces, PANEL_TITLES } from "@/lib/dashboardFormat";

/** Fewer bills than this behind a chart, and the panel shows a table (spec section 7). */
export const MIN_CHART_BILLS = 20;

/** True when a figure reads "1" as shown, so its words stay singular ("1 action", not "1 actions"). */
export function showsOne(f: Pick<Figure, "measure" | "value">): boolean {
  return formatValue(f) === "1";
}

/**
 * A number as a link to the list behind it. Figures sit in dense grids (the legislature table
 * alone has hundreds), so they do not prefetch (K-325).
 */
export function Fig({ f, children }: { f: Pick<Figure, "id" | "measure" | "value">; children?: ReactNode }) {
  return (
    <Link className="fig" href={figureHref(f.id)} prefetch={false}>
      {children ?? formatValue(f)}
    </Link>
  );
}

/** "Democratic" to "Democrats"; a count of one stays singular. */
export function partyPlural(party: string, n = 2): string {
  const k = partyKey(party);
  if (k === "dem") return n === 1 ? "Democrat" : "Democrats";
  if (k === "rep") return n === 1 ? "Republican" : "Republicans";
  if (/^independent/i.test(party)) return n === 1 ? "Independent" : "Independents";
  return n === 1 ? `${party} member` : `${party} members`;
}

/**
 * The sources a source line cites for the figures shown. The Census estimates are a source of the
 * summary panel only for its residents-per-seat figures, which only the national map and their own
 * figure pages show, so every other line leaves them out (decision 0413).
 */
export function shownSources(sources: Panel["sources"], shown: readonly Pick<Figure, "measure">[]): Panel["sources"] {
  return shown.some((f) => f.measure === "residents_per_seat") ? sources : sources.filter((s) => s.adapter !== "census-population");
}

/** The session the panel describes (decision 0266), "As of <time>, from <source>" for the source
 * behind the figures shown (`shown`, when the line is under one figure), then when it was counted.
 * With several sources the line cites the newest, and the rest follow one a line, as the home
 * page's list does (K-426, decision 0484). */
export function PanelSource({ panel, shown = [] }: { panel: Panel | null; shown?: readonly Pick<Figure, "measure">[] }) {
  if (!panel) {
    return <p className="source">Not counted yet: the dashboard job has not run since this panel was added.</p>;
  }
  const reads = distinctReads(shownSources(panel.sources, shown));
  if (reads.length <= 1) {
    const only = reads[0];
    return (
      <p className="source" data-source="">
        {panel.sessionName ? `${panel.sessionName}. ` : null}
        {only ? <span>{sourcePhrase(only.adapter, only.asOf, panel.timeZone)}. </span> : "No source is recorded yet. "}
        Counted {formatDateTime(panel.computedAt, panel.timeZone)}.
      </p>
    );
  }
  const span = readSpanPhrase(reads, panel.timeZone);
  return (
    <>
      <p className="source" data-source="">
        {panel.sessionName ? `${panel.sessionName}. ` : null}
        <span>{span ? `${span}. ` : `From ${reads.length} sources. `}</span>
        Counted {formatDateTime(panel.computedAt, panel.timeZone)}.
      </p>
      <SourceList reads={reads} timeZone={panel.timeZone} />
    </>
  );
}

/** One dashboard panel: a section with a heading and its note on one line (the State board's head,
 * K-378), its content, and its source line. */
export function PanelSection({
  name,
  panel,
  note,
  children,
}: {
  name: PanelName;
  panel: Panel | null;
  note?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="section panel" data-panel={name} aria-labelledby={`panel-${name}`}>
      <div className="section-head k-head">
        <h2 id={`panel-${name}`}>{PANEL_TITLES[name]}</h2>
        {note ? <span className="note">{note}</span> : null}
      </div>
      {children}
      <PanelSource panel={panel} />
    </section>
  );
}

/** A date as a <time> element, so it reads as a date and not as a count. */
export function DateText({ d }: { d: string }) {
  return <time dateTime={d}>{formatDate(d)}</time>;
}

export type BarRow = {
  fig: Figure;
  label: string;
  /** Where the label links (a member or a committee), if anywhere. */
  href?: string;
  /** A party suffix after the label, such as D-15, colored by party. */
  suffix?: { text: string; party: string | null };
  /** The label names a member or a committee, so its link takes the name style; a topic does not. */
  entity?: boolean;
};

/** The link class of a row's label: the name style for a member (it has a suffix) or a committee. */
function labelClass(r: BarRow): string | undefined {
  return r.suffix || r.entity ? "person-link" : undefined;
}

/** Words for comparing a label with a measure's words: lower case, small numbers spelled, no plural s. */
function wordsOf(s: string): string[] {
  const nums: Record<string, string> = { "4": "four", "7": "seven", "30": "thirty" };
  return s
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter(Boolean)
    .map((w) => (nums[w] ?? w).replace(/s$/, ""));
}

/**
 * A figure's title, "<label>: <value> <words>", without the label when the measure words already
 * say it: "12 bills acted on in the last seven days", not "Bills acted on in the last 7 days: 12
 * bills acted on in the last seven days" (decision 0406).
 */
export function figureTitle(label: string, value: string, words: string): string {
  const have = new Set(wordsOf(words));
  const repeats = label.trim() !== "" && wordsOf(label).every((w) => have.has(w));
  return repeats || label.trim() === "" ? `${value} ${words}` : `${label}: ${value} ${words}`;
}

/**
 * A horizontal bar chart, or the same rows as a table when fewer than 20 bills stand behind it. The bars
 * are HTML, not a scaled SVG, so the labels keep their size at phone width, where each label sits over
 * its bar (decision 0083).
 */
export function BarChart({
  rows,
  billCount,
  caption,
  valueHeading,
}: {
  rows: BarRow[];
  billCount: number;
  caption: string;
  valueHeading: string;
}) {
  if (rows.length === 0) return null;
  if (billCount < MIN_CHART_BILLS) return <FigureTable rows={rows} caption={caption} valueHeading={valueHeading} />;
  const max = Math.max(...rows.map((r) => r.fig.value), 1);
  return (
    <figure className="chart box pad" data-chart="">
      <ol className="bars">
        {rows.map((r) => {
          const name = `${r.label}${r.suffix ? ` (${r.suffix.text})` : ""}`;
          // A name as PersonName draws it (K-321): the link holds the name only, and the party suffix
          // follows it outside the link, in the party's color.
          return (
            <li key={r.fig.id} className="bar-row">
              <span className="bar-label" data-label="" title={name}>
                {r.href ? (
                  <Link className={labelClass(r)} href={r.href}>
                    {r.label}
                  </Link>
                ) : (
                  r.label
                )}
                {r.suffix ? <span className={partyKey(r.suffix.party)}> {r.suffix.text}</span> : null}
              </span>
              <span className="bar-track">
                <span className="bar" style={{ "--w": Math.max(0.005, r.fig.value / max) } as CSSProperties} />
                <Link href={figureHref(r.fig.id)} className="fig bar-value" prefetch={false}>
                  {formatValue(r.fig)}
                </Link>
              </span>
            </li>
          );
        })}
      </ol>
      {/* The heading and the panel note say what the chart counts; the caption is for screen readers. */}
      <figcaption className="sr-only">{caption}</figcaption>
    </figure>
  );
}

/** The table a small chart turns into. */
export function FigureTable({ rows, caption, valueHeading }: { rows: BarRow[]; caption: string; valueHeading: string }) {
  return (
    <div className="box scroll-x">
      <table className="t" data-chart-table="">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Name</th>
            <th scope="col" className="num">
              {valueHeading}
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.fig.id}>
              <td data-label="">
                {r.href ? (
                  <Link href={r.href} className={labelClass(r)}>
                    {r.label}
                  </Link>
                ) : (
                  r.label
                )}
                {r.suffix ? <span className={partyKey(r.suffix.party)}> {r.suffix.text}</span> : null}
              </td>
              <td className="num">
                <Fig f={r.fig} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Bills behind one chart, as the job counted them (facts.billCounts, "<chamber>|<measure>"). */
export function billCount(panel: Panel, chamberId: string | null, measure: string): number {
  const counts = (panel.facts.billCounts ?? {}) as Record<string, number>;
  return Number(counts[`${chamberId ?? ""}|${measure}`] ?? 0);
}

/** Up to four equal bins of bills sponsored, lightest first (the navy scale, design spec section 3). */
export function bins(max: number): { lo: number; hi: number; cls: string }[] {
  if (max <= 0) return [];
  const step = Math.max(1, Math.ceil(max / 4));
  const out: { lo: number; hi: number; cls: string }[] = [];
  for (let i = 0; i < 4 && i * step + 1 <= max; i++) {
    out.push({ lo: i * step + 1, hi: Math.min(max, (i + 1) * step), cls: `s${i + 1}` });
  }
  return out;
}
