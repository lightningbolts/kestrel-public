"use client";
// Tabs with counts (design spec section 4): a row of tabs under a 1 px rule, each label followed by
// its count ("Votes 12"). Every panel arrives rendered from the server; switching a tab only
// shows a different one, so nothing else on the page redraws and the scroll position stays. The
// chosen tab lives in a query parameter, so a link or Back lands on the same tab, and each tab is
// a real link, so Cmd-click opens it in a new browser tab.
//
// Keys follow the WAI-ARIA tabs pattern with automatic activation: Left and Right move to the
// previous and next tab and wrap, Home and End go to the first and last, and only the selected
// tab is in the Tab order. A click adds a history entry; a key replaces the current one.
import { usePathname, useSearchParams } from "next/navigation";
import { useRef, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { formatCount } from "@/lib/format";
import { useHoverGlide } from "@/lib/glide";
import { isPlainClick } from "@/lib/panel";

export type Tab = { id: string; label: string; count: number; panel: ReactNode };

/** The tab a key moves to from tab `index` of `count`, or null when the key is not a tab key. */
export function tabKeyTarget(key: string, index: number, count: number): number | null {
  switch (key) {
    case "ArrowRight":
      return (index + 1) % count;
    case "ArrowLeft":
      return (index - 1 + count) % count;
    case "Home":
      return 0;
    case "End":
      return count - 1;
    default:
      return null;
  }
}

/** The address of tab `id`: this page with every other parameter kept. */
export function tabHref(pathname: string, search: string, param: string, id: string): string {
  const params = new URLSearchParams(search);
  params.set(param, id);
  return `${pathname}?${params.toString()}`;
}

export function Tabs({
  tabs,
  label,
  initial,
  param = "tab",
}: {
  tabs: Tab[];
  /** The tab list's name for screen readers, such as "Bill record". */
  label: string;
  /** The tab the server chose from the same address; the first tab when it names none. */
  initial?: string;
  /** The query parameter that holds the chosen tab. */
  param?: string;
}) {
  const pathname = usePathname() ?? "";
  const search = useSearchParams();
  const refs = useRef<(HTMLAnchorElement | null)[]>([]);
  // A quiet line slides along under the tab the pointer or the focus is on (K-1031).
  const list = useRef<HTMLDivElement>(null);
  useHoverGlide(list, '[role="tab"]');
  const known = (id: string | null | undefined) => (id && tabs.some((t) => t.id === id) ? id : null);
  const current = known(search?.get(param)) ?? known(initial) ?? tabs[0]?.id;
  const query = search?.toString() ?? "";

  // A click adds a history entry, so Back returns to the tab before. Arrow keys replace the entry
  // instead, so walking along the tabs does not fill the history. Next.js keeps its router in
  // step with a native pushState or replaceState, without asking the server again.
  function select(id: string, how: "push" | "replace") {
    if (id === current) return;
    const url = tabHref(window.location.pathname, window.location.search, param, id);
    if (how === "push") window.history.pushState(null, "", url);
    else window.history.replaceState(null, "", url);
  }

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    const index = tabs.findIndex((t) => t.id === current);
    const next = tabKeyTarget(e.key, index, tabs.length);
    if (next === null) return;
    e.preventDefault();
    select(tabs[next]!.id, "replace");
    refs.current[next]?.focus();
  }

  function onClick(e: MouseEvent<HTMLAnchorElement>, id: string) {
    if (!isPlainClick(e)) return;
    e.preventDefault();
    select(id, "push");
  }

  return (
    <div className="tabs">
      <div ref={list} className="tablist" role="tablist" aria-label={label} onKeyDown={onKeyDown} data-hold-nav="">
        {tabs.map((t, i) => {
          const selected = t.id === current;
          return (
            <a
              key={t.id}
              ref={(el) => {
                refs.current[i] = el;
              }}
              id={`${param}-${t.id}`}
              role="tab"
              href={tabHref(pathname, query, param, t.id)}
              aria-selected={selected}
              aria-controls={`${param}panel-${t.id}`}
              tabIndex={selected ? 0 : -1}
              onClick={(e) => onClick(e, t.id)}
            >
              {t.label} <span className="count">{formatCount(t.count)}</span>
            </a>
          );
        })}
      </div>
      {tabs.map((t) => (
        <div
          key={t.id}
          id={`${param}panel-${t.id}`}
          role="tabpanel"
          aria-labelledby={`${param}-${t.id}`}
          tabIndex={0}
          hidden={t.id !== current}
          className="tabpanel"
        >
          {t.panel}
        </div>
      ))}
    </div>
  );
}
