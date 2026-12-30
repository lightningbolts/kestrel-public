// The comparison page's parts and the bill page's "Where this policy spread" (K-58, decision
// 0069). Every panel says what made it and carries its as-of time and source (AGENTS.md section
// 8). With no rows, a panel says so or is left out: never placeholder or mock text.
import type { ReactNode } from "react";
import Link from "next/link";
import { SourceLine } from "@/components/SourceLine";
import { formatDate, formatDay } from "@/lib/format";
import { StageBar } from "@/components/StageBar";
import {
  compareDefaults,
  compareHref,
  spreadSentence,
  type CompareBill,
  type MatchRow,
  type SpreadBill,
  type Synthesis,
} from "@/lib/data/compare";

/** "WA HB 1000": the legislature's abbreviation and the bill's number. */
export function billLabel(b: { abbr: string; identifier: string }): string {
  return `${b.abbr.toUpperCase()} ${b.identifier}`;
}

/**
 * Where a policy spread: the bill and the similar bills in other legislatures, earliest first.
 * At most 11 bills (the bill and 10 related ones), so it is always a table, never a chart (a chart
 * needs 20 bills or more, AGENTS.md section 8).
 */
export function PolicySpread({ billId, spread, timeZone }: { billId: string; spread: SpreadBill[]; timeZone?: string }) {
  if (spread.length === 0) return null;
  const asOf = spread.reduce<Date | null>((a, r) => {
    if (!r.computedAt) return a;
    const d = new Date(r.computedAt);
    return !a || d > a ? d : a;
  }, null);
  return (
    <>
    <div className="box">
      <div className="pad">
        <p className="m-0">{spreadSentence(spread, (d) => formatDate(d))}</p>
        <p className="note m-0">
          <strong>Machine-matched.</strong> Bills in other legislatures with overlapping text, in
          the order they were introduced. Shared text does not always mean the same policy.
        </p>
      </div>
      <div className="scroll-x">
        <table className="t">
          <thead>
            <tr>
              <th>Introduced</th>
              <th>Legislature</th>
              <th>Bill</th>
              <th>Stage</th>
              <th>Shared text</th>
            </tr>
          </thead>
          <tbody>
            {spread.map((s) => (
              <tr key={s.billId}>
                <td className="nowrap">{s.startedOn ? formatDate(s.startedOn) : <span className="note">Not recorded</span>}</td>
                <td>{s.jurisdictionName}</td>
                <td>
                  {s.self ? (
                    <strong>
                      <span className="bill-no">{billLabel(s)}</span>, this bill
                    </strong>
                  ) : (
                    <Link className="bill-no" href={s.href}>
                      {billLabel(s)}
                    </Link>
                  )}
                  <span className="block note">{s.title}</span>
                </td>
                <td>
                  <StageBar stage={s.stage} abbr={s.abbr} />
                </td>
                <td className="nowrap">{s.similarity === null ? "" : `${Math.round(s.similarity * 100)}%`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="pad">
        <p className="row-actions m-0">
          <Link className="btn" href={compareHref(compareDefaults(billId, spread))}>
            Compare with similar bills
          </Link>
        </p>
      </div>
    </div>
    <SourceLine sources={[{ adapter: "related-bills", asOf }]} timeZone={timeZone} />
    </>
  );
}

/** The sentence over a comparison with nothing written yet (finding F32). */
export const TEXT_FALLBACK_COPY = "These bills do not have a summary or comparison yet, so their text is shown side by side.";

type BillText = { bill: CompareBill; label: string | null; text: string; asOf: Date | string | null };

/**
 * Bills with no summary or comparison, shown by their latest text side by side. On a phone each
 * bill is its own block (findings F2 and F32). It names the text's source when one is known, and
 * never prints an empty "No source is recorded yet." line.
 */
export function TextFallback({ bills, texts, timeZone }: { bills: CompareBill[]; texts: BillText[]; timeZone?: string }) {
  const sources = texts
    .filter((t) => t.asOf)
    .map((t) => ({ adapter: t.bill.abbr === "us" ? "bill-text-us" : "bill-text", asOf: t.asOf }));
  return (
    <section className="section" id="text">
      <h2>Text</h2>
      <p>{TEXT_FALLBACK_COPY}</p>
      <div className="compare-text">
        {bills.map((bill) => {
          const t = texts.find((x) => x.bill.id === bill.id);
          return (
            <article key={bill.id} className="compare-bill-block">
              <h3>
                <Link className="bill-no" href={bill.href}>
                  {billLabel(bill)}
                </Link>
                {t?.label ? <span className="note">, {t.label}</span> : null}
              </h3>
              {t?.text ? (
                <div className="bill-body">
                  {t.text.split(/\n{2,}/).map((p, i) => (
                    <p key={i}>{p}</p>
                  ))}
                </div>
              ) : (
                <p className="note">No text is readable on Kestrel for this bill yet.</p>
              )}
            </article>
          );
        })}
      </div>
      {sources.length > 0 ? <SourceLine sources={sources} timeZone={timeZone} /> : null}
    </section>
  );
}

function Items({ items }: { items: string[] }) {
  if (items.length === 0) return <span className="note">None listed</span>;
  return (
    <ul className="m-0">
      {items.map((x, i) => (
        <li key={i}>{x}</li>
      ))}
    </ul>
  );
}

/** One row of the summaries table: a part of each bill's detailed summary. */
export function summaryRows(bills: CompareBill[]) {
  const parts: { label: string; cell: (b: CompareBill) => ReactNode }[] = [
    { label: "Plain-English summary", cell: (b) => (b.plain ? b.plain.body : <span className="note">No summary yet</span>) },
    { label: "Overview", cell: (b) => (b.detail ? b.detail.body.overview : <span className="note">No detailed summary yet</span>) },
    { label: "What it changes", cell: (b) => (b.detail ? <Items items={b.detail.body.changes} /> : null) },
    { label: "Who it affects", cell: (b) => (b.detail ? <Items items={b.detail.body.affected} /> : null) },
    { label: "Money", cell: (b) => (b.detail ? <Items items={b.detail.body.money} /> : null) },
    { label: "Dates", cell: (b) => (b.detail ? <Items items={b.detail.body.dates} /> : null) },
  ];
  // Detailed parts no bill has are left out.
  return bills.some((b) => b.detail) ? parts : parts.slice(0, 1);
}

/** What each bill does, section by section, with matched sections on one row. */
export function MatchedSections({ bills, rows }: { bills: CompareBill[]; rows: MatchRow[] }) {
  if (rows.length === 0) {
    return <p className="empty box">None of these bills has a section-by-section summary yet.</p>;
  }
  return (
    <div className="box scroll-x">
      <table className="t">
        <thead>
          <tr>
            <th>Shared terms</th>
            {bills.map((b) => (
              <th key={b.id}>
                <span className="bill-no">{billLabel(b)}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td>{r.shared.length ? r.shared.join(", ") : <span className="note">Only in one bill</span>}</td>
              {bills.map((b) => (
                <td key={b.id}>
                  {(r.cells[b.id] ?? []).map((s, j) => (
                    <p className="m-0" key={j}>
                      <strong>{s.section}</strong>
                      {s.cite ? ` (${s.cite})` : ""}: {s.change}
                    </p>
                  ))}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The stored synthesis, labeled as AI-generated with its model and date. */
export function SynthesisBox({
  synthesis,
  bills,
  stale,
  timeZone,
}: {
  synthesis: Synthesis;
  bills: CompareBill[];
  stale: CompareBill[];
  timeZone?: string;
}) {
  return (
    <>
    <div className="box">
      <div className="pad">
        <p className="note m-0">
          <strong>AI-generated.</strong> Written by a language model ({synthesis.model}) on{" "}
          {formatDay(synthesis.createdAt, timeZone)} from the summaries of these bills,
          not their full text. It can miss or misstate details; check each bill before you rely on it.
        </p>
        {stale.length > 0 ? (
          <p className="note m-0">
            Out of date: newer summaries are available for {stale.map(billLabel).join(", ")}.
          </p>
        ) : null}
        <p className="summary">{synthesis.overview}</p>
        {synthesis.common.length > 0 ? (
          <>
            <h3>What they share</h3>
            <ul>
              {synthesis.common.map((c, i) => (
                <li key={i}>{c}</li>
              ))}
            </ul>
          </>
        ) : null}
      </div>
      {synthesis.differences.length > 0 ? (
        <div className="scroll-x">
          <table className="t">
            <thead>
              <tr>
                <th>Where they differ</th>
                {bills.map((b) => (
                  <th key={b.id}>
                <span className="bill-no">{billLabel(b)}</span>
              </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {synthesis.differences.map((d, i) => (
                <tr key={i}>
                  <td>{d.topic}</td>
                  {bills.map((b) => (
                    <td key={b.id}>{d.bills.find((x) => x.billId === b.id)?.approach ?? ""}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
    <SourceLine sources={[{ adapter: "bill-compare", asOf: synthesis.createdAt }]} timeZone={timeZone} />
    </>
  );
}
