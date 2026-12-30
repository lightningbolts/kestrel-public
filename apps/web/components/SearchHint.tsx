// A search field's hint, for a phone (K-1051, decision 0919): the field is too narrow there to show its
// placeholder whole, so the same words stand under it as a note and the placeholder is not drawn
// (styles/reveal.css). A screen reader still reads the placeholder, so the note is not read twice.
// It goes last inside the field's `.bill-search` row.
export function SearchHint({ children }: { children: string }) {
  return (
    <p className="note search-hint" aria-hidden="true">
      {children}
    </p>
  );
}
