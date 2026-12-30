// Comment deadlines and rule hearings, soonest first (K-944, decision 0845), for the hearings
// page and Needs attention, with the registers they were read from.
import Link from "next/link";
import { SourceLine } from "@/components/SourceLine";
import type { RuleDate } from "@/lib/data/ruleDates";
import { formatRuleTime, naturalAgencyName } from "@/lib/data/rulesKinds";
import { formatDate, sharedZone } from "@/lib/format";

export function RuleDatesList({
  title,
  rows,
  reads,
  empty,
}: {
  title: string;
  rows: RuleDate[];
  reads: { adapter: string; asOf: Date | null }[];
  empty: string;
}) {
  return (
    <section className="section" aria-labelledby="rule-dates">
      <div className="section-head">
        <h2 id="rule-dates">{title}</h2>
        <SourceLine sources={reads} timeZone={sharedZone(rows.map((r) => ({ legislature: r.abbr, timeZone: r.timeZone })))} />
      </div>
      {rows.length === 0 ? (
        <p className="empty box">{empty}</p>
      ) : (
        <ul className="row-list">
          {rows.map((r) => (
            <li key={`${r.kind}:${r.filingId}:${r.ordinal}`}>
              {r.kind === "comments" ? "Comments close" : "Rule hearing"} {formatDate(r.on)}
              {r.time24 ? ` at ${formatRuleTime(r.time24)}` : ""}:{" "}
              <Link className="tap" href={r.path} prefetch={false}>
                {r.number}, {r.title}
              </Link>
              <span className="note">
                {r.agency ? ` ${naturalAgencyName(r.agency)}.` : ""}
                {r.place ? ` ${r.place}.` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
