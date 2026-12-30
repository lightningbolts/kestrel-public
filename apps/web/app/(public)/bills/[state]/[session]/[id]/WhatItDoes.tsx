// "What it does" on a bill (findings #10 and W14): a stored description that is only an enacting
// clause or a list of amended sections is cleaned before it is shown. An Ohio-style "To amend
// sections … of the Revised Code to …" leads with its purpose and folds the section list under
// "Amends N sections of the code". A description that only repeats the title is left out.
import { plural } from "@/lib/format";

export type CleanedDescription = {
  /** The purpose, or the enacting clause without its "AN ACT Relating to" opening. */
  text: string;
  /** The amended section list, folded under the code it changes. */
  amend: { count: number; code: string; list: string } | null;
};

const sameWords = (a: string, b: string) =>
  a.replace(/\s+/g, " ").replace(/[.;:\s]+$/, "").trim().toLowerCase() ===
  b.replace(/\s+/g, " ").replace(/[.;:\s]+$/, "").trim().toLowerCase();

/**
 * The clean display of a bill's stored description, or null when it adds nothing to the title.
 * Strips a leading "AN ACT Relating to" and a trailing semicolon; for "To amend sections <list>
 * of the <code> to <purpose>" it returns the purpose and the folded section list.
 */
export function cleanDescription(raw: string | null | undefined, title?: string | null): CleanedDescription | null {
  if (!raw) return null;
  let text = raw.replace(/\s+/g, " ").trim();
  text = text.replace(/^AN ACT\s+Relating to\s+/i, "").trim();

  const amended = text.match(/^To amend sections?\s+(.+?)\s+of\s+the\s+(.+?)\s+to\s+(.+)$/i);
  if (amended) {
    const list = amended[1]!.replace(/[.;]+$/, "").trim();
    const code = amended[2]!.replace(/[.;]+$/, "").trim();
    const purpose = amended[3]!.replace(/[.;]+$/, "").trim();
    const count = list.split(/\s*,\s*|\s+and\s+/i).filter(Boolean).length;
    if (list && code && purpose && count > 0) {
      return { text: `To ${purpose.slice(0, 1).toLowerCase()}${purpose.slice(1)}`, amend: { count, code, list } };
    }
  }

  text = text.replace(/[;]+$/, "").trim();
  if (!text) return null;
  if (title && sameWords(text, title)) return null;
  return { text, amend: null };
}

/** The cleaned description, with its section list folded under a line that names the code. */
export function DescriptionText({ description }: { description: CleanedDescription }) {
  return (
    <>
      <p className="lede m-0">{description.text}</p>
      {description.amend ? (
        <details className="what-amends">
          <summary>{`Amends ${plural(description.amend.count, "section")} of the ${description.amend.code}`}</summary>
          <p className="note m-0">{description.amend.list}</p>
        </details>
      ) : null}
    </>
  );
}
