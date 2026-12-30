// The tables of the law pages (K-168, decision 0599): a node's titles, chapters, or sections, and
// the bills that change it. Every bill count links to the list of those bills (AGENTS.md section
// 8), on the node's own page.
import Link from "next/link";
import type { ReactNode } from "react";
import { formatCount, formatDate } from "@/lib/format";
import { rangeSummary } from "@/lib/paging";
import { stageLabel, type Stage } from "@/lib/stages";
import {
  KIND_LABELS,
  displayHeading,
  statutePath,
  type ChildNode,
  type StatuteBill,
} from "@/lib/data/statutes";
import { Pager } from "./Pager";
import { PhoneRows } from "./PhoneRows";
import { later } from "@/lib/phoneRows";

const LEVEL_WORDS: Record<string, string> = {
  title: "Title",
  subtitle: "Subtitle",
  division: "Division",
  part: "Part",
  subpart: "Subpart",
  chapter: "Chapter",
  subchapter: "Subchapter",
  article: "Article",
  subdivision: "Subdivision",
  section: "Section",
};
const CHILD_WORDS: Record<string, string> = {
  title: "Chapters",
  subtitle: "Divisions",
  division: "Parts",
  part: "Subparts",
  subpart: "Chapters",
  chapter: "Sections",
  subchapter: "Sections",
  article: "Sections",
  subdivision: "Sections",
  section: "",
};

/** "RCW 49.46.020" without its prefix: "49.46.020". */
export function citeNumber(cite: string): string {
  return cite.replace(/^RCW /, "");
}

/** A cite the way its code writes it short: "49.46.020" for the RCW, the full cite for the U.S. Code. */
export function citeNumberFor(abbr: string, cite: string): string {
  return abbr === "wa" ? citeNumber(cite) : cite;
}

export function StatuteChildren({ abbr, nodes, label }: { abbr: string; nodes: ChildNode[]; label: string }) {
  const level = nodes[0]?.level ?? "section";
  const childWord = CHILD_WORDS[level] ?? "";
  return (
    <div className="scroll-x">
      <table className="t stack statute-list" aria-label={label}>
        <thead>
          <tr>
            <th className="col-cite">{LEVEL_WORDS[level] ?? "Cite"}</th>
            <th>Heading</th>
            {childWord ? <th className="num">{childWord}</th> : null}
            <th className="num">Bills</th>
          </tr>
        </thead>
        <tbody>
          {nodes.map((n) => {
            const href = statutePath(abbr, n.cite);
            return (
              <tr key={n.cite}>
                <td className="nowrap">
                  <Link href={href} prefetch={false}>
                    {citeNumberFor(abbr, n.cite)}
                  </Link>
                </td>
                <td data-label="Heading">
                  <Link href={href} prefetch={false}>
                    {displayHeading(n.heading) ?? citeNumberFor(abbr, n.cite)}
                  </Link>
                </td>
                {childWord ? (
                  <td data-label={childWord} className="num">
                    {formatCount(n.children)}
                  </td>
                ) : null}
                <td data-label="Bills" className="num">
                  {n.bills > 0 ? (
                    <Link href={`${href}#bills`} prefetch={false}>
                      {formatCount(n.bills)}
                    </Link>
                  ) : (
                    "0"
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** `places`: the legislatures' names, when the list crosses legislatures; each bill then names its own. */
export function StatuteBills({ bills, abbr, places }: { bills: (StatuteBill & { abbr?: string })[]; abbr: string; places?: Map<string, string> }) {
  return (
    <PhoneRows total={bills.length} noun="bills on this page">
      <div className="scroll-x">
        <table className="t stack statute-bills">
          <thead>
            <tr>
              <th className="col-bill">Bill</th>
              <th>Title</th>
              <th>What it does</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {bills.map((b, i) => (
              <tr key={b.billId} {...later(i)}>
                <td className="nowrap">
                  <Link className="bill-no" href={b.path} prefetch={false}>
                    {b.identifier}
                  </Link>
                  {places ? <div className="note">{places.get(b.abbr ?? "") ?? (b.abbr ?? "").toUpperCase()}</div> : null}
                  <div className="note">{b.session}</div>
                </td>
                <td data-label="Title">
                  <Link href={b.path} prefetch={false}>
                    {b.title}
                  </Link>
                </td>
                <td data-label="What it does">
                  {b.kinds.map((k) => KIND_LABELS[k] ?? k).join(", ")}
                  <div className="note">
                    <Link href={`${b.path}/text?version=${b.versionId}#sec-${b.sectionOrdinal}`} prefetch={false}>
                      {b.versionLabel}, {b.heading.replace(/\.$/, "")}
                    </Link>
                  </div>
                </td>
                <td data-label="Status">
                  {stageLabel(b.stage as Stage, b.abbr ?? abbr)}
                  {b.lastActionOn ? <div className="note">Last action {formatDate(b.lastActionOn)}</div> : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </PhoneRows>
  );
}

/**
 * One page of a code's bills and the pager under it (design spec section 4; audit 2026-12-06,
 * finding 24): 50 rows at a time, keyset-paged by the last row shown, in the ruled bill-row layout.
 */
export function StatuteBillsList({
  bills,
  abbr,
  total,
  start,
  nextHref,
  firstHref,
  note,
}: {
  bills: StatuteBill[];
  abbr: string;
  total: number;
  /** The row number of the first bill here; it only labels the page. */
  start: number;
  nextHref?: string | null;
  firstHref?: string | null;
  note?: ReactNode;
}) {
  return (
    <>
      {note ? <p className="note">{note}</p> : null}
      {bills.length === 0 ? (
        <p className="empty">No bill on file changes this code this session.</p>
      ) : (
        <StatuteBills bills={bills} abbr={abbr} />
      )}
      <Pager
        summary={rangeSummary({ one: "Bill", many: "Bills" }, start, bills.length, total)}
        firstHref={firstHref}
        nextHref={nextHref}
        nextLabel="Next 50 bills"
      />
    </>
  );
}

/**
 * A paragraph of a section's text with each cite Kestrel stores linked to its section page
 * (audit 2026-12-06, finding 26; K-652). Washington keeps its "RCW nn.nn.nnn" pattern, byte for
 * byte. Every other code links the cites the loader stored in core.statute_references: the stored
 * cite is matched in the text (whitespace free), so the web holds no per-state pattern. A cite
 * Kestrel does not store stays plain text, so no link leads to a missing page.
 */
export function CiteText({ text, abbr, cites }: { text: string; abbr: string; cites: string[] }) {
  const known = new Set(cites);
  if (known.size === 0) return <>{text}</>;
  if (abbr === "wa") {
    const out: ReactNode[] = [];
    let last = 0;
    for (const match of text.matchAll(/RCW\s+\d{1,3}[A-Z]?(?:\.\d{1,3}[A-Z]?){1,2}/g)) {
      const cite = match[0].replace(/\s+/g, " ");
      const at = match.index ?? 0;
      out.push(text.slice(last, at));
      out.push(
        known.has(cite) ? (
          <Link key={`${cite}-${at}`} href={statutePath(abbr, cite)} prefetch={false}>
            {match[0]}
          </Link>
        ) : (
          match[0]
        ),
      );
      last = at + match[0].length;
    }
    out.push(text.slice(last));
    return <>{out}</>;
  }

  const canonical = new Map([...known].map((cite) => [cite.toLowerCase().replace(/\s+/g, ""), cite]));
  const escape = (cite: string) => cite.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s*");
  const pattern = new RegExp(`(?:${[...known].sort((a, b) => b.length - a.length).map(escape).join("|")})`, "gi");
  const out: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    const cite = canonical.get(match[0].toLowerCase().replace(/\s+/g, ""));
    const at = match.index ?? 0;
    out.push(text.slice(last, at));
    out.push(
      cite ? (
        <Link key={`${cite}-${at}`} href={statutePath(abbr, cite)} prefetch={false}>
          {match[0]}
        </Link>
      ) : (
        match[0]
      ),
    );
    last = at + match[0].length;
  }
  out.push(text.slice(last));
  return <>{out}</>;
}
