// Why a search result matched (K-967, decision 0866). The words Postgres matched come between
// MARK_START and MARK_END (searchMarks in lib/data/public.ts); everything else is plain text, which
// React escapes, so a title holding "<b>" shows those characters and never becomes markup. Matched
// words show in a heavier weight, not the yellow of `--hl`, which means only "new since you last
// looked".
import { MARK_END, MARK_START, type SearchMarks } from "@/lib/data/public";

/** Split marked text into plain and matched runs, in order. Marks never nest. */
export function markedRuns(text: string): { text: string; hit: boolean }[] {
  const out: { text: string; hit: boolean }[] = [];
  let rest = text;
  while (rest) {
    const start = rest.indexOf(MARK_START);
    if (start < 0) {
      out.push({ text: rest, hit: false });
      break;
    }
    if (start > 0) out.push({ text: rest.slice(0, start), hit: false });
    const after = rest.slice(start + MARK_START.length);
    const end = after.indexOf(MARK_END);
    const word = end < 0 ? after : after.slice(0, end);
    if (word) out.push({ text: word, hit: true });
    rest = end < 0 ? "" : after.slice(end + MARK_END.length);
  }
  return out;
}

export function MarkedText({ text }: { text: string }) {
  return (
    <>
      {markedRuns(text).map((r, i) => (r.hit ? <b key={i} className="match">{r.text}</b> : r.text))}
    </>
  );
}

export const FIELD_LABELS: Record<NonNullable<SearchMarks["snippet"]>["field"], string> = {
  title: "Full title",
  description: "Description",
  subjects: "Subjects",
};

/** A short excerpt under the title when the match is not in it: where it is, and that text. */
export function MatchLine({ snippet }: { snippet: NonNullable<SearchMarks["snippet"]> }) {
  return (
    <span className="match-line">
      {FIELD_LABELS[snippet.field]}: <MarkedText text={snippet.text} />
    </span>
  );
}

/**
 * K-1040: how many title characters two clamped lines hold at the narrowest title column. A
 * matched word whose end is past this is cut off by the two-line clamp, so the row also shows a
 * Full title excerpt around it. Measured in Chrome on /bills at 320, 375, 768 and 1440 px:
 * the title's text spans 288, 343, 721 and 185 px, so the narrowest is 185 px at 1440 px (the
 * fixed table gives title and Last action equal shares). Two lines of a 182-character sample
 * title (NY A 729's "rent stabilization" wording) held 53 characters there; the widths held 78,
 * 95 and all 182 characters at 320, 375 and 768 px.
 */
export const TITLE_VISIBLE_CHARS = 53;

/** The plain-text end index of the first marked word in `marked`, or null when it has none. */
function firstMatchEnd(marked: string): number | null {
  const start = marked.indexOf(MARK_START);
  if (start < 0) return null;
  const end = marked.indexOf(MARK_END, start + MARK_START.length);
  if (end < 0) return null;
  return marked.slice(0, end).replaceAll(MARK_START, "").replaceAll(MARK_END, "").length;
}

/** A few words around the first matched word of marked text, keeping its marks. */
function excerptAroundMatch(marked: string, maxWords = 8, before = 3): string {
  const parts = marked.match(/\S+\s*/g) ?? [];
  const hit = parts.findIndex((p) => p.includes(MARK_START));
  if (hit < 0) return marked;
  const start = Math.max(0, hit - before);
  const end = Math.min(parts.length, Math.max(start + maxWords, hit + 1));
  return parts
    .slice(start, end)
    .map((p) => p.trim())
    .filter(Boolean)
    .join(" ");
}

/**
 * The Full title excerpt for a title whose first matched word is cut off by the two-line clamp,
 * cut from marked text already read; null when the match is already visible.
 */
export function hiddenTitleSnippet(marked: string): NonNullable<SearchMarks["snippet"]> | null {
  const end = firstMatchEnd(marked);
  if (end === null || end <= TITLE_VISIBLE_CHARS) return null;
  return { field: "title", text: excerptAroundMatch(marked) };
}
