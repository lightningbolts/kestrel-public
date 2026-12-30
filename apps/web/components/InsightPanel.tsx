// One panel of the workspace dashboard (K-16): a heading, its content, and the line every panel
// must end with, the as-of time of each source and when the job counted it (AGENTS.md section 8).
// Counts link to the bills behind them through InsightCount.
import Link from "next/link";
import type { ReactNode } from "react";
import { figureHref, INSIGHT_TITLES, QUIET_WORDS, sourcesOf, type Insights, type QuietPanel, type FigureQuery, type InsightPanel, type PanelMeta } from "@/lib/data/insights";
import { formatCount } from "@/lib/format";
import { PositionText } from "./PositionSelect";
import { SourceLine } from "./SourceLine";

export function InsightPanelSection({
  name,
  meta,
  note,
  hideSource = false,
  children,
}: {
  name: InsightPanel;
  meta: PanelMeta;
  note?: ReactNode;
  /** An empty panel prints no source line (K-600, audit W13). */
  hideSource?: boolean;
  children: ReactNode;
}) {
  return (
    <section className="section panel" data-panel={name} aria-labelledby={`panel-${name}`}>
      <div className="section-head k-head">
        <h2 id={`panel-${name}`}>{INSIGHT_TITLES[name]}</h2>
        {note ? <span className="note">{note}</span> : null}
      </div>
      {children}
      {hideSource ? null : meta.computedAt ? (
        // "Updated" appears once, in the page head (K-600, audit W12); each panel keeps its source.
        <SourceLine sources={meta.sources} timeZone={meta.timeZone} />
      ) : (
        <p className="source">Not counted yet: the dashboard job has not run for this workspace.</p>
      )}
    </section>
  );
}

/**
 * The panels with nothing in them, one line each and one source line (K-1063, decision 0927): six
 * empty titled sections used to stand between the reader and the panels that hold something.
 */
export function QuietPanels({ panels, meta }: { panels: readonly QuietPanel[]; meta: Insights["meta"] }) {
  if (panels.length === 0) return null;
  const metas = panels.map((p) => meta[p]);
  const counted = metas.filter((m) => m.computedAt);
  return (
    <section className="section panel quiet-panels" data-panel="quiet" aria-labelledby="panel-quiet">
      <div className="section-head k-head">
        <h2 id="panel-quiet">Nothing to report</h2>
      </div>
      <dl className="quiet-list">
        {panels.map((p) => (
          <div key={p} data-quiet={p}>
            <dt>{INSIGHT_TITLES[p]}</dt>
            <dd>{meta[p].computedAt ? QUIET_WORDS[p] : "Not counted yet: the dashboard job has not run for this workspace."}</dd>
          </div>
        ))}
      </dl>
      {counted.length > 0 ? <SourceLine sources={sourcesOf(counted)} timeZone={counted[0]!.timeZone} /> : null}
    </section>
  );
}

/** A position, with the client that holds it when it is not the workspace's own (K-600, audit W2). */
export function PositionFor({ value, clientName }: { value: string; clientName?: string | null }) {
  return (
    <>
      <PositionText value={value} />
      {clientName ? `, for ${clientName}` : null}
    </>
  );
}

/** A count as a link to the bills behind it; zero is plain text. */
export function InsightCount({ slug, q, n }: { slug: string; q: FigureQuery; n: number }) {
  if (n === 0) return <span className="note">0</span>;
  return (
    <Link className="fig" href={figureHref(slug, q)}>
      {formatCount(n)}
    </Link>
  );
}
