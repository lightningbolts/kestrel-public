// The Rules section on a statute page (K-941, decision 0842): the rule sections and filings that
// name this statute as authority or implementation, linked both ways. The data arrives inside the
// statute page's own shared read, so this adds no cache lookup.
import Link from "next/link";
import { RuleSourceLine } from "@/components/rules/RuleSourceLine";
import { formatDate, plural } from "@/lib/format";
import { displayHeading } from "@/lib/data/statutes";
import { kindLabel, naturalAgencyName, registerName, ruleAgencyPath, ruleFilingPath, rulePath } from "@/lib/data/rulesKinds";
import type { StatuteRulesData } from "@/lib/data/rules";

export function RulesForStatute({
  data,
  abbr,
  cite,
}: {
  data: StatuteRulesData;
  abbr: string;
  cite: string;
}) {
  const { sections, sectionsTotal, filings, filingsTotal, reads } = data;
  const empty = sections.length === 0 && filings.length === 0;
  return (
    <section className="section" id="rules" aria-labelledby="rules-h">
      <div className="section-head">
        <h2 id="rules-h">Rules</h2>
        {sectionsTotal > 0 ? <span className="note head-count">{plural(sectionsTotal, "section")}</span> : null}
        <RuleSourceLine
          sources={[reads.code, reads.filings]}
          timeZone={abbr.toLowerCase() === "us" ? "America/New_York" : "America/Los_Angeles"}
        />
      </div>
      {empty ? (
        <p className="empty">
          {reads.filings.asOf == null
            ? `The ${registerName(abbr)} filings are not loaded yet.`
            : `No rule on file is made under ${cite}.`}
        </p>
      ) : (
        <div className="rules-statute">
          {sections.length > 0 ? (
            <>
              <h3>Rule sections</h3>
              <ul className="rules-cite-list">
                {sections.map((s, i) => (
                  <li key={`${s.code}-${s.cite}-${s.kind}-${i}`}>
                    <Link href={rulePath(abbr, s.cite)} prefetch={false}>
                      {s.cite}
                    </Link>
                    {s.heading ? <> {displayHeading(s.heading)?.replace(/\.$/, "")}</> : null}
                    <span className="note">
                      {" "}
                      {s.kind === "authority" ? "statutory authority" : "cites this statute"}
                      {s.status === "repealed" ? ", repealed" : ""}
                    </span>
                  </li>
                ))}
              </ul>
              {sectionsTotal > sections.length ? (
                <p className="note rules-cut">
                  Showing the first {sections.length} of {sectionsTotal} rule sections.{" "}
                  <Link href={`/rules/${abbr}`} prefetch={false}>
                    Browse the {abbr === "us" ? "CFR" : "code"}
                  </Link>
                </p>
              ) : null}
            </>
          ) : null}
          {filings.length > 0 ? (
            <>
              <h3>Rule filings</h3>
              <ul className="rules-cite-list">
                {filings.map((f) => (
                  <li key={f.id}>
                    <Link href={ruleFilingPath(f.id)} prefetch={false}>
                      {f.documentNumber}
                    </Link>{" "}
                    <span className="rules-kind-inline">{kindLabel(f.kind, f.jurisdictionAbbr, f.action)}</span>
                    {", "}
                    <Link href={ruleFilingPath(f.id)} prefetch={false}>
                      {f.title ?? "Rule filing"}
                    </Link>
                    {f.agencyId && f.agencyName ? (
                      <>
                        {" "}
                        by <Link href={ruleAgencyPath(f.agencyId)} prefetch={false}>{naturalAgencyName(f.agencyName)}</Link>
                      </>
                    ) : null}
                    {f.filedOn ? <span className="note"> Filed {formatDate(f.filedOn)}.</span> : null}
                  </li>
                ))}
              </ul>
              {filingsTotal > filings.length ? (
                <p className="note rules-cut">
                  Showing the first {filings.length} of {filingsTotal} rule filings.{" "}
                  <Link href={`/rules?state=${abbr}#new-filings`} prefetch={false}>
                    Show all rule filings
                  </Link>
                </p>
              ) : null}
            </>
          ) : null}
        </div>
      )}
    </section>
  );
}
