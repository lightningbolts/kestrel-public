// The line above a page or panel title (K-211, decision 0294; K-321, decision 0394): the facts as
// parts, drawn the same way on every page, in plain text with a comma and a space between them
// (design spec section 2). The separator is real text, so a copied line and a screen reader read
// "HB 1772, 2026 Regular Session", not "HB 17722026 Regular Session".
import { Fragment, type ReactNode } from "react";

/** The line above a page title. A list renders as parts with a comma between them (K-321). */
export function Eyebrow({ parts }: { parts?: ReactNode | ReactNode[] }) {
  const list = (Array.isArray(parts) ? parts : [parts]).filter((p) => p !== null && p !== undefined && p !== false && p !== "");
  if (list.length === 0) return null;
  return (
    <p className="meta eyebrow">
      {list.map((part, i) => (
        <Fragment key={i}>
          {i > 0 ? ", " : null}
          <span className="eyebrow-part">{part}</span>
        </Fragment>
      ))}
    </p>
  );
}
