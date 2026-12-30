// The stored code sections a bill's latest version changes (K-574, K-593, decision 0621): the RCW
// for a Washington bill, the U.S. Code for a Congress bill, any code Kestrel stores for the rest.
// Grouped by kind (amends, adds, repeals, recodifies); a long list shows its first rows and folds
// the rest, so a technical-corrections bill with hundreds of sections does not swamp the page.
import Link from "next/link";
import { More } from "@/components/More";
import { SourceLine } from "@/components/SourceLine";
import { formatCount, plural } from "@/lib/format";
import { codeFor, KIND_LABELS, type SectionStatute } from "@/lib/data/statutes";

/** The kinds in the order a reader weighs them. */
const KIND_ORDER = ["amends", "adds", "repeals", "recodifies"] as const;
/** How many sections of one kind show before the rest fold under "Show all". */
export const CODE_CHANGES_SHOWN = 12;

type Source = { adapter: string | null; asOf: Date | string | null };

/**
 * Cites in the order a lawyer reads a code: by title, then section, numbers compared as numbers, so
 * 5 U.S.C. 8414 comes before 10 U.S.C. 1144 and RCW 48.43.005 before RCW 48.43.010 (K-614).
 */
const CITE_ORDER = new Intl.Collator("en-US", { numeric: true, sensitivity: "base" });

export function groupCodeChanges(changes: SectionStatute[]): { kind: string; rows: SectionStatute[] }[] {
  const by = new Map<string, SectionStatute[]>();
  for (const c of [...changes].sort((a, b) => CITE_ORDER.compare(a.cite, b.cite))) by.set(c.kind, [...(by.get(c.kind) ?? []), c]);
  const known = KIND_ORDER.filter((k) => by.has(k));
  const other = [...by.keys()].filter((k) => !(KIND_ORDER as readonly string[]).includes(k)).sort();
  return [...known, ...other].map((kind) => ({ kind, rows: by.get(kind)! }));
}

function CiteList({ rows }: { rows: SectionStatute[] }) {
  return (
    <ul className="law-cites">
      {rows.map((c) => (
        <li key={`${c.cite}-${c.kind}`}>
          <Link href={c.path} prefetch={false}>
            {c.cite}
          </Link>
        </li>
      ))}
    </ul>
  );
}

export function BillCodeChanges({
  abbr,
  changes,
  sources,
  timeZone,
}: {
  abbr: string;
  changes: SectionStatute[];
  sources: Source[];
  timeZone: string;
}) {
  if (changes.length === 0) return null;
  // A state bill can cite the U.S. Code too; name the bill's own code when every link is to it.
  // The code's short name rides on each read row, so the heading is the same on the first paint even
  // before any law page has loaded the process-wide code list (K-946).
  const names = new Set(
    changes.map((c) => c.short ?? (c.path.startsWith("/law/us/") ? codeFor("us")?.short : codeFor(abbr)?.short) ?? null),
  );
  const name = names.size === 1 ? [...names][0] : null;
  const heading = name ? `${name} sections this bill changes` : "Code sections this bill changes";
  return (
    <section className="section" id="code-changes">
      <div className="section-head">
        <h2>{heading}</h2>
        <span className="note head-count">{plural(changes.length, "section")}</span>
        <SourceLine sources={sources} timeZone={timeZone} />
      </div>
      <div className="law-changes">
        {groupCodeChanges(changes).map(({ kind, rows }) => (
          <div key={kind} className="law-change-group">
            <h3>
              {KIND_LABELS[kind] ?? kind} <span className="note">{formatCount(rows.length)}</span>
            </h3>
            <CiteList rows={rows.slice(0, CODE_CHANGES_SHOWN)} />
            {rows.length > CODE_CHANGES_SHOWN ? (
              <More label={`Show all ${formatCount(rows.length)}`}>
                <CiteList rows={rows.slice(CODE_CHANGES_SHOWN)} />
              </More>
            ) : null}
          </div>
        ))}
      </div>
    </section>
  );
}
