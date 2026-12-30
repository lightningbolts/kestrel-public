// Shared server-rendered parts of the rules pages (K-941, decision 0842): kind names with their
// plain definitions, the filing table, open comment periods, upcoming hearings, and the stage
// line from a preproposal to the final rule with the source's own dates.
import Link from "next/link";
import { formatDate, plural } from "@/lib/format";
import {
  FILING_KINDS,
  actionLabel,
  formatRuleTime,
  kindInfo,
  kindLabel,
  kindShowsCode,
  naturalAgencyName,
  ruleAgencyPath,
  ruleFilingPath,
  rulePath,
  type FilingKind,
} from "@/lib/data/rulesKinds";
import type {
  RuleChainRow,
  RuleFilingRow,
  RuleHearingRow,
} from "@/lib/data/rules";

export function KindLabel({
  kind,
  abbr = "wa",
  action,
}: {
  kind: string;
  abbr?: string;
  action?: string | null;
}) {
  const info = kindInfo(kind, abbr, action);
  const showCode = kindShowsCode(kind, abbr, action);
  return (
    <span className="rules-kind">
      {showCode ? (
        <>
          <b>{info.code}</b> <span className="rules-kind-name">{info.label}</span>
        </>
      ) : (
        <b>{info.label}</b>
      )}
    </span>
  );
}

export function KindKey({ abbr = "wa" }: { abbr?: string }) {
  return (
    <dl className="rules-kind-key">
      {FILING_KINDS.map((kind) => {
        const info = kindInfo(kind, abbr);
        return (
          <div key={kind}>
            <dt>{info.code}</dt>
            <dd>
              {kindShowsCode(kind, abbr) ? <b>{info.label}.</b> : null} {info.definition}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

function AgencyCell({ id, name }: { id: string | null; name: string | null }) {
  if (!id || !name) return <span className="muted">Not listed</span>;
  return (
    <Link href={ruleAgencyPath(id)} prefetch={false}>
      {naturalAgencyName(name)}
    </Link>
  );
}

export function OpenCommentsTable({ rows, abbr }: { rows: RuleFilingRow[]; abbr: string }) {
  return (
    <div className="scroll-x">
      <table className="t stack rules-table">
        <thead>
          <tr>
            <th>Comments close</th>
            <th>Filing</th>
            <th>Kind</th>
            <th className="rules-title-col">Title</th>
            <th className="rules-agency-col">Agency</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.id}-${r.commentsCloseOn}`}>
              <td data-label="Comments close" className="nowrap">
                <Link href={ruleFilingPath(r.id)} prefetch={false}>
                  {formatDate(r.commentsCloseOn)}
                </Link>
                <span className="note block">
                  <a href={`/rules/filings/${r.id}/ics?kind=comments`}>Add deadline to calendar</a>
                </span>
              </td>
              <td data-label="Filing" className="nowrap">
                <Link href={ruleFilingPath(r.id)} prefetch={false}>
                  {r.documentNumber}
                </Link>
              </td>
              <td data-label="Kind">
                <KindLabel kind={r.kind} abbr={abbr} action={r.action} />
              </td>
              <td data-label="Title">
                <Link href={ruleFilingPath(r.id)} prefetch={false}>
                  {r.title ?? r.sourceKind}
                </Link>
              </td>
              <td data-label="Agency">
                <AgencyCell id={r.agencyId} name={r.agencyName} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function HearingsTable({ rows, abbr }: { rows: RuleHearingRow[]; abbr: string }) {
  return (
    <div className="scroll-x">
      <table className="t stack rules-table">
        <thead>
          <tr>
            <th>Date</th>
            <th>Time</th>
            <th>Filing</th>
            <th>Kind</th>
            <th>Agency</th>
            <th>Place</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((h) => (
            <tr key={`${h.filingId}-${h.ordinal}`}>
              <td data-label="Date" className="nowrap">
                <Link href={ruleFilingPath(h.filingId)} prefetch={false}>
                  {formatDate(h.heldOn)}
                </Link>
                <span className="note block">
                  <a href={`/rules/filings/${h.filingId}/ics?kind=hearing&n=${h.ordinal}`}>
                    Add hearing to calendar
                  </a>
                </span>
              </td>
              <td data-label="Time" className="nowrap">
                {formatRuleTime(h.time24) ?? <span className="muted">Not stated</span>}
              </td>
              <td data-label="Filing" className="nowrap">
                <Link href={ruleFilingPath(h.filingId)} prefetch={false}>
                  {h.documentNumber}
                </Link>
              </td>
              <td data-label="Kind">
                <KindLabel kind={h.kind} abbr={abbr} action={h.action} />
              </td>
              <td data-label="Agency">
                <AgencyCell id={h.agencyId} name={h.agencyName} />
              </td>
              <td data-label="Place">{h.place ?? <span className="muted">Not stated</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * `abbr` names the one legislature the filings are from. With `places` (by jurisdiction id) they are from
 * several, and each row names its own.
 */
export function FilingsTable({ rows, abbr = "", places }: { rows: RuleFilingRow[]; abbr?: string; places?: Map<string, { abbr: string; name: string }> }) {
  return (
    <div className="scroll-x">
      <table className={`t stack rules-table rules-filings${places ? " rules-filings-all" : ""}`}>
        <thead>
          <tr>
            <th>Filed</th>
            {places ? <th>Legislature</th> : null}
            <th>Filing</th>
            <th>Kind</th>
            <th className="rules-title-col">Title</th>
            <th className="rules-agency-col">Agency</th>
            {places ? null : <th>Next date</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const next =
              r.commentsOperative && r.commentsCloseOn
                ? { label: "Comments close", on: r.commentsCloseOn }
                : r.effectiveOn
                  ? { label: "Effective", on: r.effectiveOn }
                  : r.expiresOn
                    ? { label: "Expires", on: r.expiresOn }
                    : null;
            return (
              <tr key={r.id}>
                <td data-label="Filed" className="nowrap">
                  {r.filedOn ? formatDate(r.filedOn) : <span className="muted">Not stated</span>}
                </td>
                {places ? <td data-label="Legislature">{places.get(r.jurisdictionId)?.name}</td> : null}
                <td data-label="Filing" className="nowrap">
                  <Link href={ruleFilingPath(r.id)} prefetch={false}>
                    {r.documentNumber}
                  </Link>
                </td>
                <td data-label="Kind">
                  <KindLabel kind={r.kind} abbr={places?.get(r.jurisdictionId)?.abbr ?? abbr} action={r.action} />
                </td>
                <td data-label="Title">
                  <Link href={ruleFilingPath(r.id)} prefetch={false}>
                    {r.title ?? r.sourceKind}
                  </Link>
                  {places && next ? (
                    <span className="note block">
                      {next.label} <span className="nowrap">{formatDate(next.on)}</span>
                    </span>
                  ) : null}
                </td>
                <td data-label="Agency">
                  <AgencyCell id={r.agencyId} name={r.agencyName} />
                </td>
                {places ? null : (
                  <td data-label="Next date">
                    {next ? (
                      <>
                        {next.label} <span className="nowrap">{formatDate(next.on)}</span>
                      </>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function StageLine({
  rows,
  currentId,
  abbr,
}: {
  rows: RuleChainRow[];
  currentId: string;
  abbr: string;
}) {
  return (
    <ol className="rules-stage">
      {rows.map((r) => {
        const info = kindInfo(r.kind, abbr, r.action);
        const showCode = kindShowsCode(r.kind, abbr, r.action);
        const current = r.id === currentId;
        const facts = [
          r.filedOn ? `Filed ${formatDate(r.filedOn)}` : "Filed date not stated",
          r.commentsOperative && r.commentsCloseOn
            ? `Comment deadline ${formatDate(r.commentsCloseOn)}`
            : null,
          r.intendedAdoptionOn ? `Intended adoption ${formatDate(r.intendedAdoptionOn)}` : null,
          r.effectiveOn ? `Effective ${formatDate(r.effectiveOn)}` : null,
        ].filter(Boolean) as string[];
        return (
          <li key={r.id} className="rules-stage-step" aria-current={current ? "step" : undefined}>
            <div className="rules-stage-head">
              <span className="rules-stage-kind">
                {showCode ? (
                  <>
                    <b>{info.code}</b> <span>{info.label}</span>
                  </>
                ) : (
                  <b>{info.label}</b>
                )}
              </span>
              <span className="rules-stage-doc">
                {current ? (
                  r.documentNumber
                ) : (
                  <Link href={ruleFilingPath(r.id)} prefetch={false}>
                    {r.documentNumber}
                  </Link>
                )}
              </span>
            </div>
            <p className="note m-0">{facts.join(", ")}.</p>
            {r.title ? <p className="rules-stage-title">{r.title}</p> : null}
          </li>
        );
      })}
    </ol>
  );
}

export function SectionsChangedTable({
  filingId,
  abbr,
  sections,
}: {
  filingId: string;
  abbr: string;
  sections: {
    code: string;
    short: string | null;
    cite: string;
    action: string;
    caption: string | null;
    heading: string | null;
    nodeExists: boolean;
  }[];
}) {
  void filingId;
  return (
    <div className="scroll-x">
      <table className="t stack rules-table">
        <thead>
          <tr>
            <th>Section</th>
            <th>Action</th>
            <th>Caption</th>
          </tr>
        </thead>
        <tbody>
          {sections.map((s) => (
            <tr key={`${s.cite}-${s.action}`}>
              <td data-label="Section">
                {s.nodeExists ? (
                  <Link href={rulePath(abbr, s.cite)} prefetch={false}>
                    {s.cite}
                  </Link>
                ) : (
                  s.cite
                )}
              </td>
              <td data-label="Action">{actionLabel(s.action)}</td>
              <td data-label="Caption">{s.caption ?? s.heading ?? <span className="muted">Not stated</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

type RuleBlock =
  | { kind: "paragraph"; text: string }
  | { kind: "table"; rows: string[][] };

/**
 * The K-938 parser stores one paragraph or table row per line; a table row's cells are apart by
 * " | ". Split the body into those paragraphs and tables so the page draws each as its own block
 * (and never needs white-space: pre-line to guess where a paragraph starts).
 */
export function ruleBodyBlocks(body: string): RuleBlock[] {
  const blocks: RuleBlock[] = [];
  let table: string[][] | null = null;
  const flush = () => {
    if (table) {
      blocks.push({ kind: "table", rows: table });
      table = null;
    }
  };
  for (const raw of body.split(/\r?\n/)) {
    const text = raw.trim();
    if (!text) {
      flush();
      continue;
    }
    const isRow = text.includes(" | ") || text.startsWith("| ") || text.endsWith(" |") || text === "|";
    if (isRow) {
      (table ??= []).push(text.split("|").map((cell) => cell.trim()));
    } else {
      flush();
      blocks.push({ kind: "paragraph", text });
    }
  }
  flush();
  return blocks;
}

/** One code section's text: paragraphs and tables, both readable without literal line breaks. */
export function RuleText({ body }: { body: string }) {
  const blocks = ruleBodyBlocks(body);
  return (
    <div className="rules-body">
      {blocks.map((block, i) => {
        if (block.kind === "paragraph") return <p key={i}>{block.text}</p>;
        const width = Math.max(...block.rows.map((row) => row.length), 1);
        return (
          <div className="scroll-x" key={i}>
            <table className="t rules-text-table">
              <tbody>
                {block.rows.map((row, r) => (
                  <tr key={r}>
                    {row.map((cell, c) => (
                      <td
                        key={c}
                        colSpan={c === row.length - 1 && row.length < width ? width - row.length + 1 : undefined}
                      >
                        {cell}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      })}
    </div>
  );
}

export function SectionHeading({
  id,
  title,
  count,
}: {
  id: string;
  title: string;
  count?: number;
}) {
  return (
    <div className="section-head">
      <h2 id={id}>{title}</h2>
      {count !== undefined && count > 0 ? <span className="note head-count">{plural(count, "filing")}</span> : null}
    </div>
  );
}

export type { FilingKind };
export { kindLabel };
