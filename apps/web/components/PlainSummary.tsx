// The plain-English summary of one bill version (K-53, decision 0064). The text worker writes it
// with a language model (decision 0010); the page only reads the stored row. The box names the
// version it describes, says it is machine-written, and carries its as-of time and source
// (AGENTS.md section 8). With no stored summary nothing is drawn: never a placeholder or mock text.
import { CitedSummaryBody } from "@/components/CitedSummary";
import { SourceLine } from "@/components/SourceLine";
import { formatDate } from "@/lib/format";
import { billSummaryAdapter } from "@/lib/sources";
import type { Summary, Version } from "@/lib/data/versions";

/** The plain summary of each version, keyed by version id. */
export function plainSummaries(summaries: Summary[]): Map<string, Summary> {
  return new Map(summaries.filter((s) => s.style === "plain").map((s) => [s.versionId, s] as const));
}

/**
 * The newest version (versions run oldest first) that has a plain summary, with that summary, or
 * null when no version has one.
 */
export function newestPlainSummary(
  versions: Version[],
  summaries: Summary[],
): { version: Version; summary: Summary } | null {
  const plain = plainSummaries(summaries);
  for (let i = versions.length - 1; i >= 0; i--) {
    const version = versions[i]!;
    const summary = plain.get(version.id);
    if (summary) return { version, summary };
  }
  return null;
}

function describes(version: Version): string {
  return `${version.label}${version.versionDate ? `, ${formatDate(version.versionDate)}` : ""}`;
}

/** The summary body and the machine-written label in one box, its source line under it. */
export function PlainSummaryBox({
  version,
  summary,
  timeZone,
  abbr,
}: {
  version: Version;
  summary: Summary;
  timeZone?: string;
  /** The legislature's abbreviation: a federal bill's summary cites govinfo's text (K-344). */
  abbr?: string;
}) {
  return (
    <>
    <div className="box pad">
      <p className="note m-0">
        <strong>Machine-written</strong> from {describes(version)}.
      </p>
      {summary.sentences ? (
        // A cited summary (K-72): the box is on the text page, above this version's text.
        <CitedSummaryBody sentences={summary.sentences} spanish={summary.spanish} textHref="" officialUrl={version.url} />
      ) : (
        <p className="summary">{summary.body}</p>
      )}
      <p className="note m-0">
        Generated with {summary.model}. Machine summaries can miss or misstate details; check the official text before relying on it.
      </p>
    </div>
    <SourceLine sources={[{ adapter: billSummaryAdapter(abbr), asOf: summary.createdAt }]} timeZone={timeZone} />
    </>
  );
}
