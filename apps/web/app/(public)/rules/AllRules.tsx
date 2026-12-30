// Every legislature's rules (K-1049, decision 0918): the rules page with "All legislatures" chosen, which
// it is until a reader picks one. Each code Kestrel has loaded has a row with its size and read times, and
// the newest filings of every register follow. An agency and a stage belong to one register, so those
// menus wait until a legislature is chosen, as do its open comment periods and hearings; the words of a
// title and a filing date search every register.
import Link from "next/link";
import { sharedRead } from "@/lib/cache";
import { PageShell } from "@/components/PageShell";
import { FilingsTable } from "@/components/rules/RuleParts";
import { RuleSourceLine } from "@/components/rules/RuleSourceLine";
import { RulesFilters } from "@/components/rules/RulesFilters";
import { ALL_FILINGS_SHOWN, loadAllRules } from "@/lib/data/rulesAll";
import { RULES_PATH, isIncompleteRuleCode, registerName, type RulesFilters as Filters, type parseRulesFilters } from "@/lib/data/rulesKinds";
import { ACROSS_LEGISLATURES_ZONE, formatAsOf, formatCount, plural } from "@/lib/format";
import { withQuery } from "@/lib/paging";

export async function AllRules({ parsed }: { parsed: ReturnType<typeof parseRulesFilters> }) {
  const f: Filters = { ...parsed.filters, state: null, agency: null, stage: null, bill: null, page: 1 };
  const { codes, filings, more } = await sharedRead(["rules-all", f.title, f.date ?? ""], (client) => loadAllRules(client, f));
  // Only an address that asks for all of them by name gets here with one of these (rulesPlace).
  const { agency, stage, bill } = parsed.filters;
  const errors = agency || stage || bill ? [...parsed.errors, "Choose a legislature to filter by agency, stage or bill."] : parsed.errors;
  const filtered = Boolean(f.title || f.date);
  // One legislature can have more than one code, and one menu item.
  const places = new Map(codes.map((c) => [c.jurisdictionId, { abbr: c.abbr, name: c.jurisdictionName }]));
  const sentence = filtered
    ? filings.length === 0
      ? "No rule filing matches these filters."
      : more
        ? `The newest ${ALL_FILINGS_SHOWN} filings that match these filters.`
        : `${plural(filings.length, "filing")} match${filings.length === 1 ? "es" : ""} these filters.`
    : `Rules from ${plural(codes.length, "code")}.`;
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / Rules
        </>
      }
      title="Rules"
      meta="Agency rulemaking: open comment periods, upcoming rule hearings, and new filings from the registers and administrative codes."
    >
      {codes.length === 0 ? (
        <p className="empty">No rules are loaded yet. Kestrel adds a jurisdiction once its code and register are loaded.</p>
      ) : (
        <RulesFilters
          filters={f}
          jurisdictions={[...places.values()].map((p) => ({ value: p.abbr, label: p.name }))}
          agencies={null}
          stages={null}
          typed={parsed.typed}
          errors={errors}
          clearHref={filtered ? RULES_PATH : null}
          sentence={sentence}
          browse={null}
        >
          <section className="section" aria-labelledby="rule-codes-h">
            <div className="section-head">
              <h2 id="rule-codes-h">Codes</h2>
              <RuleSourceLine sources={codes.flatMap((c) => [c.codeRead, c.filingsRead])} timeZone={ACROSS_LEGISLATURES_ZONE} />
            </div>
            <div className="scroll-x">
              <table className="t stack rules-table">
                <thead>
                  <tr>
                    <th scope="col">Legislature</th>
                    <th scope="col">Code</th>
                    <th scope="col" className="num">
                      Sections
                    </th>
                    <th scope="col">Code as of</th>
                    <th scope="col">Filings as of</th>
                  </tr>
                </thead>
                <tbody>
                  {codes.map((c) => (
                    <tr key={c.code}>
                      <td>
                        <Link href={withQuery(RULES_PATH, { state: c.abbr, title: f.title || undefined, date: f.date ?? undefined }, {})} prefetch={false}>
                          {c.jurisdictionName}
                        </Link>
                      </td>
                      <td data-label="Code">
                        <Link href={`/rules/${c.abbr}`} prefetch={false}>
                          {c.name}
                        </Link>
                        {isIncompleteRuleCode(c.code) ? <span className="note block">Still loading: some chapters are missing.</span> : null}
                      </td>
                      <td className="num" data-label="Sections">
                        {formatCount(c.sectionCount)}
                      </td>
                      <td data-label="Code as of">{c.codeRead.asOf ? formatAsOf(c.codeRead.asOf, c.timezone) : "Not recorded"}</td>
                      <td data-label="Filings as of">
                        {c.filingsRead.asOf ? formatAsOf(c.filingsRead.asOf, c.timezone) : `The ${registerName(c.abbr)} is not loaded yet.`}
                        {c.filingsRead.loadingOlder ? <span className="note block">Still loading older filings.</span> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="section" id="new-filings" aria-labelledby="new-filings-h">
            <div className="section-head">
              <h2 id="new-filings-h">{filtered ? "Filings" : "Newest filings"}</h2>
              <RuleSourceLine sources={codes.map((c) => c.filingsRead)} timeZone={ACROSS_LEGISLATURES_ZONE} />
            </div>
            {filings.length === 0 ? (
              <p className="empty">{filtered ? "No rule filings match these filters." : "No rule filings are loaded yet."}</p>
            ) : (
              <>
                <FilingsTable rows={filings} places={places} />
                <p className="note rules-cut">
                  {more ? `The newest ${ALL_FILINGS_SHOWN}. ` : null}Choose a legislature to see all of its filings, open comment periods and rule hearings.
                </p>
              </>
            )}
          </section>
        </RulesFilters>
      )}
    </PageShell>
  );
}
