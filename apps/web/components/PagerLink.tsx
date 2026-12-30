"use client";
// One link in the pager (K-452, decision 0508). It moves in place through the router, so the page
// never reloads and every filter in its address stays. The page it leads to is fetched ahead: the
// next page as soon as the pager is on screen, any other page when the pointer or focus reaches
// the link, so a click shows the rows at once. `keep` reads choices made on the client from the
// live address (decision 0126), as QueryLink does. The spinner keeps its space either way (K-198).
// A pager link never scrolls; on a click it records where the pager sits, so the pager stays under
// the pointer on the next page (K-474, lib/pagerHold.ts).
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { useContext, type ReactNode } from "react";
import { withLive } from "@/lib/liveQuery";
import { holdPager } from "@/lib/pagerHold";
import { LinkPending } from "./LinkPending";

type Props = {
  href: string;
  keep?: readonly string[];
  rel?: string;
  replace?: boolean;
  /** Fetch the page as soon as the link is on screen (the next page). */
  ahead?: boolean;
  /** The screen reader's name when the text alone is too short, such as "Page 3". */
  label?: string;
  current?: boolean;
  className?: string;
  children: ReactNode;
};

/** A pager link; the live address is read only for a link that keeps a client-side choice. */
export function PagerLink(props: Props) {
  return props.keep ? <LivePagerLink {...props} keep={props.keep} /> : <PlainPagerLink {...props} />;
}

function LivePagerLink({ keep, href, ...rest }: Props & { keep: readonly string[] }) {
  const live = useSearchParams();
  return <PlainPagerLink {...rest} href={withLive(href, live, keep)} />;
}

function PlainPagerLink({ href, rel, replace, ahead = false, label, current = false, className = "btn small", children }: Props) {
  const router = useContext(AppRouterContext);
  // "full" fetches the whole page, not only its loading shell (Next's PrefetchKind.FULL).
  const warm = () => router?.prefetch(href, { kind: "full" } as never);
  return (
    <Link
      href={href}
      rel={rel}
      scroll={false} data-keep-scroll=""
      // A toggle: a click before the page hydrates waits for the router (K-645, lib/toggleGuard.ts).
      data-toggle=""
      replace={replace}
      prefetch={ahead}
      className={className}
      aria-label={label}
      aria-current={current ? "page" : undefined}
      onClick={(e) => holdPager(e.currentTarget, e)}
      onPointerEnter={ahead ? undefined : warm}
      onFocus={ahead ? undefined : warm}
      onTouchStart={ahead ? undefined : warm}
    >
      {children}
      <LinkPending />
    </Link>
  );
}
