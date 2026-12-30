"use client";
// The searching state every type-ahead shares (K-1031, decision 0902): the spinner in the field, the
// shimmer rows of a first search, the matched words in bold, and the site's own clear button. A list
// that fetches as the reader types uses these and keeps its old rows, dimmed (`aria-busy`), while a
// newer search runs. test/k1031-options-check.test.ts fails on a fetching type-ahead without them.
import { highlight } from "@/lib/search";

/** The ring in the field while a search runs. It is decoration: the list's live region says the words. */
export function SearchSpinner() {
  return <span className="search-spinner" aria-hidden="true" />;
}

/** Rows of a first search that has no answer yet, as tall as the results they stand for. */
export function SearchShimmer({ rows = 3 }: { rows?: number }) {
  return (
    <div className="search-shimmer" aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="search-shimmer-row">
          <span className="sk" />
          <span className="sk" />
        </div>
      ))}
    </div>
  );
}

/** A result's text with the words typed in bold. */
export function Matched({ text, q }: { text: string; q: string }) {
  return (
    <>
      {highlight(text, q).map((s, i) => (s.match ? <strong key={i} className="hit">{s.text}</strong> : s.text))}
    </>
  );
}

/** Empties a field. The press keeps the focus in the field. */
export function ClearButton({ label, onClear }: { label: string; onClear: () => void }) {
  return (
    <button type="button" className="field-clear" aria-label={label} onMouseDown={(e) => e.preventDefault()} onClick={onClear}>
      <svg aria-hidden="true" viewBox="0 0 16 16" width="14" height="14">
        <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      </svg>
    </button>
  );
}
