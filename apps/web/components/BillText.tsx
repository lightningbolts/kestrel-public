// The full text of one bill version (design spec sections 4 and 9): the sections in one box in the
// serif bill-text face. The text page's list of versions (VersionPath, K-84) picks the version.
// The worker extracts the sections (kestrel_ingest.text); the page only reads them. A version
// longer than the page limit shows its first part and links to the official text for the rest
// (decision 0056). A version with no text yet is fetched when a reader opens it (TextFetch,
// decision 0221): `fetching` names it, and the box says the text is on its way.
import type { ReactNode } from "react";
import { displayBillText } from "@/lib/displayBillText";
import Form from "next/form";
import Link from "next/link";
import { MenuSelect } from "@/components/MenuSelect";
import { paragraphId } from "@/components/CitedSummary";
import { PlainSummaryBox } from "@/components/PlainSummary";
import { SourceLine } from "@/components/SourceLine";
import { TextFetch } from "@/components/TextFetch";
import { formatCount, formatDate } from "@/lib/format";
import { billTextAdapter, sourceName } from "@/lib/sources";
import { safeExternalUrl } from "@/lib/url";
import { storedOffset } from "@/lib/text/reflowView";
import type { TextFinal } from "@/lib/data/textRequests";
import type { Summary, Version, VersionText } from "@/lib/data/versions";
import { KIND_LABELS, type SectionStatute } from "@/lib/data/statutes";

/**
 * A paragraph of a bill section, with the stored offset of its first line and of every later line
 * it joined. The later offsets keep every cited line's anchor (K-72) even after the PDF's hard
 * line breaks are joined (K-603).
 */
export type BillParagraph = { text: string; at: number; inside: number[] };

/** A line that starts a new paragraph: "(a)", "(1)", or a section mark such as "SEC. 2." */
const SUBSECTION = /^\s*(?:\((?:\d+|[A-Za-z]|[ivxlcdmIVXLCDM]+)\)|(?:SEC|Sec|SECTION|Section)\.?\s)/;
/** A paragraph that is only a subsection mark, waiting for its text on the next line. */
const MARK_ONLY = /^(?:\([^)]{1,8}\)|(?:SEC|Sec|SECTION|Section)\.?\s*\d*\.?)$/;
const SENTENCE_END = /[.!?:;]["')\]]?$/;

/** Join a paragraph's printed lines; a line-end hyphen takes no space before the next word. */
function joinLineTexts(lines: readonly string[]): string {
  let text = lines[0] ?? "";
  for (let i = 1; i < lines.length; i++) {
    text += (text.endsWith("-") ? "" : " ") + lines[i];
  }
  return text;
}

/**
 * Whether `next` continues the paragraph whose text so far is `current`. A subsection mark always
 * starts a new paragraph. Otherwise a new sentence after a line that could be a stored paragraph
 * break keeps its break, so a U.S. bill's hard-wrapped lines join without merging separate stored
 * paragraphs. "SEC. 2." alone is a mark, not a paragraph, and takes the next line.
 */
function continuesParagraph(current: string, next: string): boolean {
  if (SUBSECTION.test(next)) return false;
  if (!SENTENCE_END.test(current)) return true;
  if (MARK_ONLY.test(current)) return true;
  return !/^["'(]?[A-Z0-9]/.test(next);
}

/**
 * A section's paragraphs with the stored offset each begins at and every stored line it joined.
 * The body is cleaned of the printer's line-end hyphens (K-455), so each offset maps back past the
 * characters removed before it. Lines are joined inside a paragraph and kept apart at subsection
 * marks, blank lines, and stored paragraph breaks (K-603); the stored text never changes.
 */
export function reflowParagraphs(
  body: string,
  charStart: number,
  removed: readonly number[] = [],
): BillParagraph[] {
  const out: BillParagraph[] = [];
  let current: { lines: string[]; at: number; inside: number[] } | null = null;
  let cleaned = 0;
  const flush = () => {
    if (!current) return;
    out.push({ text: joinLineTexts(current.lines), at: current.at, inside: current.inside });
    current = null;
  };
  for (const raw of body.split("\n")) {
    const line = raw.trim();
    const at = charStart + storedOffset(removed, cleaned);
    cleaned += raw.length + 1;
    if (!line) {
      flush();
      continue;
    }
    if (!current) {
      current = { lines: [line], at, inside: [] };
      continue;
    }
    if (continuesParagraph(joinLineTexts(current.lines), line)) {
      current.lines.push(line);
      current.inside.push(at);
    } else {
      flush();
      current = { lines: [line], at, inside: [] };
    }
  }
  flush();
  return out;
}

/**
 * The joined paragraphs of a section as plain strings, for a unit test and a quick check: the
 * subsection marks, blank lines, and stored paragraph breaks stay, and the PDF's other line
 * breaks join.
 */
export function joinParagraphLines(body: string): string[] {
  return reflowParagraphs(body, 0).map((p) => p.text);
}

/**
 * A section's paragraphs, each with its offset in the stored text, which is the anchor a cited
 * summary's line reference opens (K-72).
 */
export function paragraphs(body: string, charStart: number, removed: readonly number[] = []): [string, number][] {
  return reflowParagraphs(body, charStart, removed).map((p) => [p.text, p.at]);
}

/**
 * The law a section changes, above its text: "Amends RCW 49.46.020", each cite linked to the
 * statute's page, which links back (K-168, decision 0599).
 */
export function SectionLaw({ statutes }: { statutes: SectionStatute[] }) {
  const byKind = new Map<string, SectionStatute[]>();
  for (const st of statutes) byKind.set(st.kind, [...(byKind.get(st.kind) ?? []), st]);
  return (
    <p className="note section-law">
      {[...byKind].map(([kind, list], i) => {
        // A new RCW section names the chapter it joins ("chapter 49.46 RCW"); a new U.S. Code
        // section is its own cite ("5 U.S.C. 613"), so it takes the plain label.
        const rcw = list.every((st) => st.cite.startsWith("RCW "));
        const label = kind === "adds" ? (rcw ? "Adds a section to" : (KIND_LABELS[kind] ?? kind)) : (KIND_LABELS[kind] ?? kind);
        return (
          <span key={kind}>
            {i > 0 ? "; " : null}
            {label}{" "}
            {list.map((st, j) => (
              <span key={st.cite}>
                {j > 0 ? ", " : null}
                <Link href={st.path} prefetch={false}>
                  {kind === "adds" && rcw ? `chapter ${st.cite.replace(/^RCW /, "")} RCW` : st.cite}
                </Link>
              </span>
            ))}
          </span>
        );
      })}
    </p>
  );
}

export function BillText({
  versions,
  version,
  text,
  timeZone,
  summary,
  fetching = null,
  final = null,
  bill,
  state,
  abbr,
  compareHref,
  afterSummary,
}: {
  versions: Version[];
  version: Version | null;
  text: VersionText | null;
  timeZone?: string;
  /** The shown version's stored plain summary (decision 0064), drawn above its text. */
  summary?: Summary | null;
  /** The newest version, when it has no text yet: the page asks the worker to fetch it. */
  fetching?: Version | null;
  /** The page's final answer about `fetching`, read on the server (decision 0392). */
  final?: TextFinal | null;
  /** The bill's number and its legislature's name, which the wait's lines name (decision 0392). */
  bill?: string;
  state?: string;
  /** The legislature's abbreviation: a federal bill's text is cited as Congress's (lib/sources). */
  abbr?: string;
  /**
   * The text page's address. When given, the box offers "Compare with" another version with text,
   * which opens the comparison of the two in the page's What changed section (decision 0221).
   */
  compareHref?: string;
  /** Drawn under the shown version's summary (or where it would be): the Ask AI panel (K-701). */
  afterSummary?: ReactNode;
}) {
  // When Kestrel read the shown version's text from the official site (decision 0392).
  const source = (
    <SourceLine sources={[{ adapter: billTextAdapter(abbr), asOf: version?.readAt ?? null }]} timeZone={timeZone} />
  );
  const waiting = fetching ? (
    <TextFetch
      versionId={fetching.id}
      label={fetching.label}
      url={fetching.url}
      bill={bill}
      state={state}
      final={final}
    />
  ) : null;
  const official = version ? safeExternalUrl(version.url) : null;
  if (!version) {
    const first = versions[versions.length - 1];
    const firstHref = first ? safeExternalUrl(first.url) : null;
    return (
      <div>
        {versions.length === 0 ? (
          <p className="empty box">No text versions published yet.</p>
        ) : waiting ? (
          waiting
        ) : (
          <p className="empty box">
            The full text is not loaded yet.{" "}
            {first && firstHref ? <><a href={firstHref}>Read {first.label} in the official text</a>.</> : null}
          </p>
        )}
        {/* No version was read (a site whose robots.txt bars Kestrel, say): the line names the source, no read time. */}
        <p className="source">From {sourceName(billTextAdapter(abbr))}.</p>
      </div>
    );
  }
  return (
    <div>
      {waiting ? <div className="mb-3">{waiting}</div> : null}
      <p className="note">
        {version.label}
        {version.versionDate ? `, ${formatDate(version.versionDate)}` : ""}
        {version.pageCount ? `, ${formatCount(version.pageCount)} ${version.pageCount === 1 ? "page" : "pages"}` : ""}.
        {official ? (
          <>
            {" "}
            <a href={official}>Official text</a>
          </>
        ) : null}
      </p>
      {compareHref ? <CompareWith href={compareHref} versions={versions} version={version} /> : null}
      {version.fromScan ? (
        <p className="note">
          This text was read from a scanned image by OCR and may contain misread characters.
          {official ? (
            <>
              {" "}
              For the version of record, see: <a href={official}>Official text</a>
            </>
          ) : null}
        </p>
      ) : null}
      {summary ? (
        <div className="mb-3">
          <PlainSummaryBox version={version} summary={summary} timeZone={timeZone} abbr={abbr} />
        </div>
      ) : null}
      {afterSummary ? <div className="mb-3">{afterSummary}</div> : null}
      {!text ? (
        <p className="empty box">
          Kestrel could not display the text of this version.
          {official ? (
            <>
              {" "}
              <a href={official}>Read it in the official text</a>.
            </>
          ) : null}
        </p>
      ) : (
        <div className="box pad bill-body">
          {text.sections.map((s) => (
            <section key={s.ordinal} id={`sec-${s.ordinal}`}>
              {s.statutes?.length ? <SectionLaw statutes={s.statutes} /> : null}
              {reflowParagraphs(s.body, s.charStart, s.removed).map((p, i) => (
                <p key={i} id={paragraphId(p.at)}>
                  {p.inside.map((at) => (
                    <span key={at} id={paragraphId(at)} aria-hidden="true" />
                  ))}
                  {displayBillText(p.text)}
                </p>
              ))}
            </section>
          ))}
          {text.shownChars < text.totalChars ? (
            <p className="note">
              Kestrel shows the first {formatCount(text.shownChars)} of {formatCount(text.totalChars)} characters.
              {official ? (
                <>
                  {" "}
                  <a href={official}>Read the rest in the official text</a>.
                </>
              ) : null}
            </p>
          ) : null}
        </div>
      )}
      {source}
    </div>
  );
}

/**
 * A bill page's title, "<number>, <title>" with an optional prefix, without a title's own final
 * period, which the site name after it turned into "date., Kestrel" (T-P10d). A very long official
 * title is cut at `maxLength` characters with an ellipsis (K-603).
 */
export function billPageTitle(identifier: string, title: string, prefix = "", maxLength = 0): string {
  const full = `${prefix}${identifier}, ${title.trim().replace(/\.+$/, "")}`;
  if (maxLength > 0 && full.length > maxLength) {
    return `${full.slice(0, Math.max(1, maxLength - 1)).trimEnd()}…`;
  }
  return full;
}

/** The other versions with text a reader can compare the shown one with. A scan has no diff. */
export function compareChoices(versions: Version[], shown: Version): Version[] {
  if (shown.fromScan) return [];
  return versions.filter((v) => v.hasText && !v.fromScan && v.id !== shown.id);
}

function CompareWith({ href, versions, version }: { href: string; versions: Version[]; version: Version }) {
  const others = compareChoices(versions, version);
  if (others.length === 0) return null;
  // The earlier version just before the shown one, else the first after it.
  const at = versions.findIndex((v) => v.id === version.id);
  const before = others.filter((v) => versions.indexOf(v) < at);
  const pick = before[before.length - 1] ?? others[0]!;
  return (
    // The page's own router loads the pair without a full reload. The diff is further down the
    // page, so this form keeps the jump to #diff (no scroll={false}); with scripts off the browser
    // submits the same GET (decision 0067).
    <Form className="row mb-3" action={`${href}#diff`}>
      <input type="hidden" name="version" value={version.id} />
      <input type="hidden" name="to" value={version.id} />
      <span className="label-inline">Compare with</span>
      <MenuSelect
        name="from"
        label={`Compare ${version.label} with`}
        defaultValue={pick.id}
        options={others.map((v) => ({ value: v.id, label: v.label }))}
      />
      <button className="btn" type="submit">
        Compare
      </button>
    </Form>
  );
}
