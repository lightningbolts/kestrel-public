// The bill's path through its versions, on the bill text page (K-84, decision 0099): one ordered
// list that is both the version switch and the comparison switch. Each version is a link that
// shows its text; between two versions, the step is a link that shows what changed, with its
// stored word counts. Only the version-to-version steps are offered (decision 0056).
//
// The links replace the history entry instead of adding one, so the Back link (and the browser's
// back button) leaves the text page however many versions the reader opened. Without JavaScript
// they are plain links.
//
// The text page draws the rail twice on a wide screen: beside the text, and again beside "What
// changed" (K-719, decision 0698), so a reader deep in the comparison picks another step without
// scrolling back up. That second rail is `inPlace`: its step links do not jump to #diff, and they
// are marked (data-diff-step) so DiffPlace puts the new comparison's start under the toolbar.
import Link from "next/link";
import type { ReactNode } from "react";
import { formatCount, formatDate } from "@/lib/format";
import { adjacentSteps, scanStep, withChoice, type StepCount, type Version } from "@/lib/data/versions";

function words(n: number): string {
  return `${formatCount(n)} ${n === 1 ? "word" : "words"}`;
}

/** The short label of one step: its word counts, or why there are none. */
export function stepLabel(count: StepCount | undefined, scan = false): string {
  if (scan) return "Not compared (scan)";
  if (!count) return "Not compared yet";
  if (count.wordsAdded === 0 && count.wordsRemoved === 0) return "Same wording";
  return `${words(count.wordsAdded)} added, ${formatCount(count.wordsRemoved)} removed`;
}

export function VersionPath({
  href,
  versions,
  shown,
  pair,
  steps,
  keep,
  inPlace = false,
}: {
  href: string;
  versions: Version[];
  /** The version whose text the page shows. */
  shown: Version | null;
  /** The pair the page compares. */
  pair: [Version, Version] | null;
  steps: StepCount[];
  /** The choices in the address, kept when the reader picks a version or a step. */
  keep: { version: string | null; from: string | null; to: string | null };
  /** The rail beside the comparison: its step links update the comparison where the reader is. */
  inPlace?: boolean;
}) {
  const withText = versions.filter((v) => v.hasText);
  if (withText.length < 2) return null;
  const counts = new Map(steps.map((s) => [`${s.fromId}:${s.toId}`, s] as const));
  const rows: ReactNode[] = [];
  const pairs = adjacentSteps(versions);
  withText.forEach((v, i) => {
    const current = shown?.id === v.id;
    rows.push(
      <li key={v.id} className="vp-version" aria-current={current ? "true" : undefined}>
        <Link replace href={`${withChoice(href, { version: v.id }, { from: keep.from, to: keep.to })}#text`}>
          {v.label}
        </Link>
        {v.versionDate ? <span className="note nowrap">{formatDate(v.versionDate)}</span> : null}
      </li>,
    );
    const step = pairs[i];
    if (!step) return;
    const [a, b] = step;
    const count = counts.get(`${a.id}:${b.id}`);
    const label = stepLabel(count, scanStep(step));
    const picked = pair?.[0].id === a.id && pair?.[1].id === b.id;
    rows.push(
      <li key={`${a.id}:${b.id}`} className="vp-step" aria-current={picked ? "true" : undefined}>
        {count ? (
          <Link
            replace
            scroll={inPlace ? false : undefined}
            // A toggle of the comparison: a click before the page hydrates waits for the router
            // instead of loading the page at #diff (K-645, lib/toggleGuard.ts).
            data-keep-scroll={inPlace ? "" : undefined}
            href={`${withChoice(href, { from: a.id, to: b.id }, { version: keep.version })}#diff`}
            aria-label={`What changed from ${a.label} to ${b.label}: ${label}`}
          >
            {label}
          </Link>
        ) : (
          <span>{label}</span>
        )}
      </li>,
    );
  });
  return (
    <nav aria-label={inPlace ? "Versions beside the comparison" : "Versions and what changed"} data-diff-step={inPlace ? "" : undefined}>
      <ol className="vpath">{rows}</ol>
    </nav>
  );
}
