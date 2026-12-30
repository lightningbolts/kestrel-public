// A cited summary's body (K-72, spec section 18 B11, design spec "Cited summary", decision 0251):
// each sentence ends with a small line reference ("Sec. 2, lines 4–9") that opens the text page at
// the paragraph holding those lines. The worker's checker already dropped every sentence it could
// not tie to the text; with none left the box says "Not available" and links to the official text
// (B11 never guesses). A stored Spanish version sits behind an "En español" switch, with the same
// references.
import type { CitedSentence } from "@/lib/data/versions";

/** "Sec. 2" from a section heading ("NEW SECTION. Sec. 2."), else null. */
function sectionName(heading: string | null): string | null {
  const m = heading?.match(/\bSec\.\s*(\d+[A-Z]?)/);
  return m ? `Sec. ${m[1]}` : null;
}

const WORDS = {
  en: { line: "line", lines: "lines", page: "page", to: "to", text: "Text" },
  es: { line: "línea", lines: "líneas", page: "página", to: "a", text: "Texto" },
} as const;

/** The sentence's line reference: "Sec. 2, lines 4–9", "Sec. 2, page 3 line 30 to page 4 line 2". */
export function lineReference(s: CitedSentence, lang: "en" | "es" = "en"): string {
  const w = WORDS[lang];
  const parts: string[] = [];
  const sec = sectionName(s.heading);
  if (sec) parts.push(sec);
  if (s.pageStart !== null && s.lineStart !== null && s.pageEnd !== null && s.lineEnd !== null) {
    if (s.pageStart !== s.pageEnd) {
      parts.push(`${w.page} ${s.pageStart} ${w.line} ${s.lineStart} ${w.to} ${w.page} ${s.pageEnd} ${w.line} ${s.lineEnd}`);
    } else {
      parts.push(s.lineStart === s.lineEnd ? `${w.line} ${s.lineStart}` : `${w.lines} ${s.lineStart}–${s.lineEnd}`);
    }
  }
  return parts.length > 0 ? parts.join(", ") : w.text;
}

/** The anchor the text page gives the paragraph that starts at clean-text offset `at`. */
export const paragraphId = (at: number) => `at-${at}`;

function Sentences({ sentences, textHref, lang }: { sentences: CitedSentence[]; textHref: string; lang: "en" | "es" }) {
  return (
    <p className="summary">
      {sentences.map((s, i) => (
        <span key={i}>
          {i > 0 ? " " : ""}
          {s.body}{" "}
          <a className="cite-ref" href={s.at === null ? textHref || "#text" : `${textHref}#${paragraphId(s.at)}`}>
            ({lineReference(s, lang)})
          </a>
        </span>
      ))}
    </p>
  );
}

/**
 * The cited sentences, or "Not available" when the checker kept none. `textHref` opens the text
 * page on the summarized version ("" when the box is already on that page).
 */
export function CitedSummaryBody({
  sentences,
  spanish,
  textHref,
  officialUrl,
}: {
  sentences: CitedSentence[];
  spanish: CitedSentence[] | null;
  textHref: string;
  officialUrl: string;
}) {
  if (sentences.length === 0) {
    return (
      <p className="summary">
        Not available. No sentence of this summary could be tied to the bill text.{" "}
        <a href={officialUrl}>Read the official text</a>.
      </p>
    );
  }
  return (
    <>
      <Sentences sentences={sentences} textHref={textHref} lang="en" />
      {spanish && spanish.length > 0 ? (
        <details className="cited-es" lang="es">
          <summary>En español</summary>
          <Sentences sentences={spanish} textHref={textHref} lang="es" />
        </details>
      ) : null}
    </>
  );
}
