// The one page frame (design spec section 4): breadcrumbs, a metadata line, a serif title, and
// actions on the right, inside one of three widths. Every page renders through this, so widths
// and the head's spacing cannot drift page by page.
import type { ReactNode } from "react";
import type { PageWidth } from "@/lib/page-widths";
import { Crumbs } from "./Crumbs";
import { Eyebrow } from "./Eyebrow";

export type { PageWidth };

export function PageShell({
  width = "wide",
  crumbs,
  eyebrow,
  title,
  meta,
  below,
  media,
  actions,
  headClass,
  subjectId,
  children,
}: {
  /**
   * wide 1,240 px (tables, maps, dashboards); reading 820 px (prose, one-column tools); form 480 px.
   * A page that is not wide passes its entry in lib/page-widths.ts, which its skeleton shares.
   */
  width?: PageWidth;
  crumbs?: ReactNode;
  /**
   * A short line above the title, such as the legislature's name. Pass its facts as a list (bill
   * number, result, chamber, date): the frame draws every page's line the same way, in plain text
   * with a comma and a space between parts (K-321), so no page mixes its own separators and fonts (K-211).
   */
  eyebrow?: ReactNode | ReactNode[];
  title?: ReactNode;
  meta?: ReactNode;
  /**
   * Blocks under the metadata line in the head's text column, such as a profile's contact buttons
   * or the head's source line. They sit outside the metadata line, which holds only text (Neon N-12).
   */
  below?: ReactNode;
  /** A leading picture before the head's text, such as a legislator's official photo (Neon N-12). */
  media?: ReactNode;
  actions?: ReactNode;
  /** "top" aligns a head with a photo to the top instead of the baseline. */
  headClass?: "top";
  /**
   * The page entity's real id, when the page loaded that entity (K-797). Ask Kestrel reads it so a
   * question about the page can pass an id a tool accepts, never only the path's own id.
   */
  subjectId?: string;
  children?: ReactNode;
}) {
  return (
    <main id="main" className={width === "wide" ? "page" : `page page-${width}`} {...(subjectId ? { "data-subject-id": subjectId } : {})}>
      {crumbs ? <Crumbs>{crumbs}</Crumbs> : null}
      {title ? (
        <div className={headClass ? `head ${headClass}` : "head"}>
          {media}
          <div>
            <Eyebrow parts={eyebrow} />
            <h1>{title}</h1>
            {meta ? <div className="meta">{meta}</div> : null}
            {below}
          </div>
          {actions ? <div className="actions">{actions}</div> : null}
        </div>
      ) : null}
      {children}
    </main>
  );
}

/** A page section: a 22 px serif heading with an optional note or control on the right. */
export function Section({
  id,
  title,
  aside,
  children,
}: {
  id?: string;
  title: ReactNode;
  aside?: ReactNode;
  children?: ReactNode;
}) {
  const headingId = id ? `${id}-h` : undefined;
  return (
    <section className="section" id={id} aria-labelledby={headingId}>
      <div className="section-head">
        <h2 id={headingId}>{title}</h2>
        {aside ? <div className="note">{aside}</div> : null}
      </div>
      {children}
    </section>
  );
}

