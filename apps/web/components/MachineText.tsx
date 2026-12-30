// The detailed summary and the related bills on the public bill page (K-54, decision 0065). The
// text worker writes both; the page only reads the stored rows. Each box says it is
// machine-written, names what it describes, and carries its as-of time and source (AGENTS.md
// section 8). With no row, the page draws neither box: never a placeholder or mock text.
import { directionLabel } from "@/lib/policyDirection";
import { sourceListPhrase } from "@/lib/sources";
import { overlapLabel } from "@/lib/overlap";
import Link from "next/link";
import { More } from "@/components/More";
import { SourceLine } from "@/components/SourceLine";
import { coveredPercent, formatDate } from "@/lib/format";
import type { DetailedSummary, RelatedBill } from "@/lib/data/machineText";

/** Related bills shown in each group before the rest fold under "Show". */
export const RELATED_SHOWN = 5;

function List({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <>
      <h3>{title}</h3>
      <ul>
        {items.map((item, i) => (
          <li key={i}>{item}</li>
        ))}
      </ul>
    </>
  );
}

export function DetailedSummaryBox({ summary, timeZone }: { summary: DetailedSummary; timeZone?: string }) {
  const { body, policy } = summary;
  const label = directionLabel(policy ?? null);
  const partial = summary.inputChars < summary.textChars;
  const sectionsPresent = [
    body.changes.length > 0 ? "what it changes" : null,
    body.affected.length > 0 ? "who it affects" : null,
    body.money.length > 0 ? "fiscal impact" : null,
    body.dates.length > 0 ? "dates" : null,
    body.sections.length > 0 ? "sections changed" : null,
  ].filter((s): s is string => s !== null);
  const hasMore = sectionsPresent.length > 0;
  return (
    <>
    <div className="box">
      <div className="pad">
        <p className="note m-0">
          <strong>Machine-written.</strong> Describes {summary.versionLabel}
          {summary.versionDate ? `, ${formatDate(summary.versionDate)}` : ""}.
          {partial ? ` Covers the first ${coveredPercent(summary.inputChars, summary.textChars)}% of this version's text.` : ""}
        </p>
        {label && policy ? (
          <p>
            <strong>{label}</strong>
            <span className="block note">{sourceListPhrase("policy-direction", policy.as_of, timeZone)}.</span>
          </p>
        ) : null}
        <p className="summary">{body.overview}</p>
      </div>
      {hasMore ? (
        <More label={`Show details (${sectionsPresent.join(", ")})`}>
          <div className="pad">
            <List title="What it changes" items={body.changes} />
            <List title="Who it affects" items={body.affected} />
            <List title="Fiscal impact" items={body.money} />
            <List title="Dates" items={body.dates} />
            {body.sections.length > 0 ? (
              <>
                <h3>Sections changed</h3>
                <ul>
                  {body.sections.map((s, i) => (
                    <li key={i}>
                      <strong>{s.section}</strong>
                      {s.cite ? ` (${s.cite})` : ""}: {s.change}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </div>
        </More>
      ) : null}
      <div className="pad">
        <p className="note m-0">
          Machine-written summaries can miss or misstate details. Check the official text before relying on this summary.
        </p>
      </div>
    </div>
    <SourceLine sources={[{ adapter: "bill-detail", asOf: summary.createdAt }]} timeZone={timeZone} />
    </>
  );
}

function RelatedItem({ bill, showState, title }: { bill: RelatedBill; showState: boolean; title: string }) {
  return (
    <li>
      <Link className="bill-no" href={bill.href}>
        {showState ? `${bill.abbr.toUpperCase()} ` : ""}
        {bill.identifier}
      </Link>
      <span className="note">
        , {bill.sessionName}, {bill.policy ? (bill.similarity >= 0.95 ? "Very close" : "Close") : overlapLabel(bill.similarity, title, bill.title)}
        {bill.policyMatch ? `, ${bill.policyMatch.label}` : ""}
      </span>
      <span className="block">{bill.title}</span>
    </li>
  );
}

function Group({ title, bills, showState, billTitle }: { title: string; bills: RelatedBill[]; showState: boolean; billTitle: string }) {
  if (bills.length === 0) return null;
  const item = (b: RelatedBill) => <RelatedItem key={b.billId} bill={b} showState={showState} title={billTitle} />;
  return (
    <>
      <h4>{title}</h4>
      {bills[0]?.policy ? (
        <p className="note m-0">Machine-matched by meaning. These bills address the same subject; they may not share any text.</p>
      ) : null}
      <ul>{bills.slice(0, RELATED_SHOWN).map(item)}</ul>
      {bills.length > RELATED_SHOWN ? (
        <More label={`Show all ${bills.length} bills`}>
          <ul>{bills.slice(RELATED_SHOWN).map(item)}</ul>
        </More>
      ) : null}
    </>
  );
}

export function RelatedBillsBox({
  related,
  title = "",
  jurisdictionName,
  timeZone,
}: {
  related: RelatedBill[];
  /** This bill's title, so a boilerplate match on an unrelated subject reads "High overlap" (W15). */
  title?: string;
  jurisdictionName: string;
  timeZone?: string;
}) {
  if (related.length === 0) return null;
  const policySources = related.flatMap(({ policyMatch }) =>
    policyMatch ? [{ adapter: "policy-direction", asOf: new Date(policyMatch.asOf) }] : [],
  );
  const shared = related.filter((r) => !r.policy);
  const policy = related.filter((r) => r.policy);
  return (
    <>
      <div className="box pad">
        <h3>Related bills</h3>
        {shared.length > 0 ? (
          <p className="note m-0">
            <strong>Machine-matched.</strong> Bills that share text with the latest version of this bill, highest overlap first. Shared
            wording does not mean the same policy.
          </p>
        ) : null}
        <Group title={`In ${jurisdictionName}`} bills={shared.filter((r) => r.sameJurisdiction)} showState={false} billTitle={title} />
        <Group title="Other legislatures" bills={shared.filter((r) => !r.sameJurisdiction)} showState billTitle={title} />
        <Group title="Similar policy" bills={policy} showState billTitle={title} />
      </div>
      <SourceLine sources={related.map((r) => ({
        adapter: r.policy ? "policy-matches" : "related-bills", asOf: r.computedAt,
      })).concat(policySources)} timeZone={timeZone} />
    </>
  );
}
