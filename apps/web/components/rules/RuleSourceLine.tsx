// The rules pages' source line (K-941, decision 0842; K-954): SourceLine's wording, plus the
// plain note shown while a first load is still storing older filings. When no run has finished,
// readTimes uses the latest stored filing's time and marks the read loadingOlder, so the panel
// names that time instead of saying the last read time is not recorded.
import { SourceList } from "@/components/SourceLine";
import { distinctReads, readSpanPhrase, sourcePhrase } from "@/lib/sources";
import type { RuleRead } from "@/lib/data/rules";

export function RuleSourceLine({
  sources,
  timeZone,
  fallback,
}: {
  sources: RuleRead[];
  timeZone?: string;
  fallback?: RuleRead | null;
}) {
  const loading = sources.some((r) => r.loadingOlder);
  const note = loading ? " Still loading older filings." : "";
  const reads = distinctReads(sources.length === 0 && fallback ? [fallback] : sources);
  if (reads.length === 0) return <p className="source">No source is recorded yet.</p>;
  if (reads.length === 1) {
    return (
      <p className="source">
        {sourcePhrase(reads[0]!.adapter, reads[0]!.asOf, timeZone)}.{note}
      </p>
    );
  }
  const span = readSpanPhrase(reads, timeZone);
  const summary = span ? `${span}.${note}` : `From ${reads.length} sources.${note}`;
  return <SourceList reads={reads} timeZone={timeZone} summary={summary} />;
}
