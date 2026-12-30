import { distinctReads, readSpanPhrase, sourceListPhrase, sourcePhrase } from "@/lib/sources";

type Read = { adapter: string | null; asOf: Date | string | null };

/** How many sources are shown inline before folding; 0 means all fold under one clean disclosure. */
export const SOURCES_SHOWN = 0;

/**
 * Several sources behind one consistent, no-JS disclosure: a single summary toggle ("View all N
 * sources" / "Hide sources") that expands a bordered, scrollable provenance list. Never splits
 * items awkwardly above and below the toggle or shows an off-by-one count.
 */
export function SourceList({
  reads,
  timeZone,
  summary,
}: {
  reads: Read[];
  timeZone?: string;
  /** Optional summary line shown beside/above the disclosure toggle. */
  summary?: string | null;
}) {
  return <SourceRows rows={reads.map((r) => ({ key: r.adapter ?? "", text: sourceListPhrase(r.adapter, r.asOf, timeZone) }))} summary={summary} />;
}

/** The same disclosure over rows already in words, for a panel whose sources each have their own zone (K-1049). */
export function SourceRows({ rows, summary }: { rows: { key: string; text: string }[]; summary?: string | null }) {
  if (rows.length === 0) return null;
  return (
    <div className="source source-list">
      <details className="source-disclosure">
        <summary className="source-toggle-row">
          {summary ? <span className="source-summary">{summary}</span> : null}
          <span className="source-toggle">
            <span className="source-toggle-open">View all {rows.length} sources</span>
            <span className="source-toggle-close">Hide sources</span>
          </span>
        </summary>
        <ul className="source-drawer">
          {rows.map((r) => (
            <li key={r.key}>{r.text}</li>
          ))}
        </ul>
      </details>
    </div>
  );
}

/** "As of <time>, from <source>": required on every panel (AGENTS.md section 8). */
export function SourceLine({
  sources,
  timeZone,
  fallback,
}: {
  sources: Read[];
  /** The jurisdiction's zone for the times; Washington's when not given. */
  timeZone?: string;
  /**
   * The source a panel reads when it found no rows: the newest read of the legislature, so an
   * empty panel still says when it last looked and where (AGENTS.md section 8).
   */
  fallback?: Read | null;
}) {
  // The newest read time each source has, whatever order the rows are in (Neon N-01).
  const reads = distinctReads(sources.length === 0 && fallback ? [fallback] : sources);
  if (reads.length === 0) return <p className="source">No source is recorded yet.</p>;
  if (reads.length === 1) return <p className="source">{sourcePhrase(reads[0]!.adapter, reads[0]!.asOf, timeZone)}.</p>;
  const span = readSpanPhrase(reads, timeZone);
  const summary = span ? `${span}.` : `From ${reads.length} sources.`;
  return <SourceList reads={reads} timeZone={timeZone} summary={summary} />;
}
