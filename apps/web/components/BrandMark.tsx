import { BRAND_MARK_PATHS } from "@/lib/brandMark";

/**
 * The Kestrel mark, the brand in every header (K-1170, decision 0955; alone since K-1171): the K with
 * its feather cuts drawn wide for this size. The link keeps the word "Kestrel", unseen,
 * as its name, so the mark is hidden from a screen reader.
 */
export function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="4 10 94 80" fill="currentColor" aria-hidden="true" focusable="false">
      {BRAND_MARK_PATHS.map((d) => (
        <path key={d} d={d} />
      ))}
    </svg>
  );
}
