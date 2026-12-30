// The one pager under every long list (design spec section 4, "Pages and lists"; K-452, decision
// 0508): what this page holds on the left, then the page links on the right as small plain pills.
// Every list, public and workspace, draws it through this component, so it sits in one place and
// reads one way everywhere.
//
// Each link takes `href`: a string is a link, null is the same control drawn disabled (the list
// uses it, this page has nowhere to go), and leaving it out means the list never uses it. So the
// controls keep their places from page to page: Previous does not vanish on the first page and
// push Next sideways. A list with one page shows only its summary.
//
// `pages` turns on page numbers (workspace bill tables): Previous, the numbers around the current
// page with the first and last always shown, then Next. On a phone the numbers give way to
// "Page 2 of 9" so the line fits 375 px.
//
// Links move in place (PagerLink) and keep every other filter; the next page is fetched ahead.
//
// Nothing moves when a reader pages quickly (K-474, decision 0526): no link scrolls the page, the
// row of links goes back to the exact spot it was clicked (PagerHold), the page numbers fill a fixed
// count of slots of one width (as wide as the last page's number), and on a phone "Page 2 of 9"
// keeps the width of the longest it can read, so neither Previous nor Next ever slides.
import type { CSSProperties, ReactNode } from "react";
import { formatCount } from "@/lib/format";
import { PagerHold } from "./PagerHold";
import { PagerLink } from "./PagerLink";

type Href = string | null | undefined;

/**
 * The page numbers to show; 0 is a gap. Up to 7 pages lists every page; past that the window is
 * always 7 slots: the first, the last, and the current page with one on each side, with the gaps
 * filled so the count never changes and no control slides as the reader pages.
 */
export function pageWindow(current: number, total: number): number[] {
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
  if (current <= 4) return [1, 2, 3, 4, 5, 0, total];
  if (current >= total - 3) return [1, 0, total - 4, total - 3, total - 2, total - 1, total];
  return [1, 0, current - 1, current, current + 1, 0, total];
}

export function Pager({
  summary,
  firstHref,
  firstLabel = "First page",
  prevHref,
  prevLabel = "Previous page",
  nextHref,
  nextLabel = "Next page",
  lastHref,
  lastLabel = "Last page",
  pages,
  replace,
  keep,
  label = "Pages",
  landmark = true,
  className,
}: {
  /** What this page shows, such as "Bills 1 to 50 of 212." */
  summary?: ReactNode;
  firstHref?: Href;
  firstLabel?: string;
  prevHref?: Href;
  prevLabel?: string;
  nextHref?: Href;
  nextLabel?: string;
  lastHref?: Href;
  lastLabel?: string;
  /** Page numbers: the current page, how many, and each page's link. */
  pages?: { current: number; total: number; href: (n: number) => string };
  /** Replace the history entry, so Back leaves the page instead of walking every step. */
  replace?: boolean;
  /** Query keys each link reads from the live address, for a choice made on the client (decision 0126). */
  keep?: readonly string[];
  /** The navigation landmark's name. */
  label?: string;
  /** False on a page with several pagers: one with no links is then a line of text, not a landmark (K-972). */
  landmark?: boolean;
  className?: string;
}) {
  const numbered = pages && pages.total > 1 ? pages : null;
  if (numbered) {
    const { current, total, href } = numbered;
    if (prevHref === undefined) prevHref = current > 1 ? href(current - 1) : null;
    if (nextHref === undefined) nextHref = current < total ? href(current + 1) : null;
  }
  const slots = [firstHref, prevHref, nextHref, lastHref];
  const live = numbered != null || slots.some((h) => typeof h === "string");
  if (!summary && !live) return null;
  if (!live && !landmark) {
    return (
      <div className={className ? `pager ${className}` : "pager"}>
        <p className="pager-summary">{summary}</p>
      </div>
    );
  }

  const common = { keep, replace };
  const slot = (href: Href, text: string, rel?: string, ahead = false) => {
    if (href === undefined) return null;
    if (href === null) {
      return (
        <span className="btn small" aria-disabled="true">
          {text}
        </span>
      );
    }
    return (
      <PagerLink href={href} rel={rel} ahead={ahead} {...common}>
        {text}
      </PagerLink>
    );
  };

  return (
    <nav className={className ? `pager ${className}` : "pager"} aria-label={label}>
      {summary ? <p className="pager-summary">{summary}</p> : null}
      {live ? (
        <div className="pager-links">
          {slot(firstHref, firstLabel)}
          {slot(prevHref, prevLabel, "prev")}
          {numbered ? (
            <>
              <ol className="pager-nums" style={{ "--pager-digits": formatCount(numbered.total).length } as CSSProperties}>
                {pageWindow(numbered.current, numbered.total).map((n, i) =>
                  n === 0 ? (
                    <li key={`gap-${i}`} className="pager-gap" aria-hidden="true">
                      …
                    </li>
                  ) : (
                    <li key={n}>
                      {n === numbered.current ? (
                        <span className="btn small pager-num" aria-current="page" aria-label={`Page ${n}, current`}>
                          {formatCount(n)}
                        </span>
                      ) : (
                        <PagerLink href={numbered.href(n)} label={`Page ${n}`} className="btn small pager-num" {...common}>
                          {formatCount(n)}
                        </PagerLink>
                      )}
                    </li>
                  ),
                )}
              </ol>
              <span className="pager-count" style={{ "--pager-count": `Page ${formatCount(numbered.total)} of ${formatCount(numbered.total)}`.length } as CSSProperties}>
                Page {formatCount(numbered.current)} of {formatCount(numbered.total)}
              </span>
            </>
          ) : null}
          {slot(nextHref, nextLabel, "next", true)}
          {slot(lastHref, lastLabel)}
          <PagerHold stamp={[firstHref, prevHref, nextHref, lastHref, numbered?.current].join(" ")} />
        </div>
      ) : null}
    </nav>
  );
}
