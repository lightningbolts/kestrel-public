"use client";
// The people directory's filters and sort (K-50). Every control applies on its own: a menu or a
// segment on a choice, the search box after a pause in typing, with no Show or Search button to
// press. Each change goes to the new address in a transition that keeps the scroll position; the
// chosen segment and menu show the choice at once, and the list below dims until the next one
// arrives (design spec section 2). With scripts off, the controls sit in GET forms whose buttons
// sit in <noscript>, so the page still works (decision 0067). Legislature and Committee take
// several values (`leg=wa,or`); with scripts off, their menus pick one value at a time.
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useOptimistic, useRef, useState, type ReactNode } from "react";
import { ListPanel, useListLoad } from "@/components/ListPanel";
import { MenuSelect, type MenuOption } from "@/components/MenuSelect";
import { MultiMenuSelect } from "@/components/MultiMenuSelect";
import { Segmented } from "@/components/Segmented";
import { MIXED_LOWER, MIXED_UPPER } from "@/lib/chambers";
import { withQuery } from "@/lib/paging";
import { withLive } from "@/lib/liveQuery";

const PATH = "/people";
/** How long the search box waits after the last key before it applies the search. */
const TYPE_PAUSE_MS = 300;

type Query = Record<string, string | undefined>;

/** A multi-select filter's values from the address (comma-separated), as the page wrote them. */
const listOf = (v: string | undefined) => (v ? v.split(",").filter(Boolean) : []);
/** The address value for several values, or null for none. */
const joined = (values: string[]) => (values.length ? values.join(",") : null);

/** The query keys the seat chart above the list changes on the client (decisions 0126 and 0485):
 * its color, and its own committee highlight (`hl`, K-427). */
const LIVE_KEYS = ["color", "hl"] as const;

export function PeopleFilterPanel({
  current: served,
  chamberNames = { lower: MIXED_LOWER, upper: MIXED_UPPER },
  legislatures,
  showChamber,
  committees,
  sorts,
  sentence,
  clearHref: cleared,
  className,
  children,
}: {
  /** The query as the page understood it; `page` is dropped on any change. */
  current: Query;
  /** The chamber filter's labels, from the legislatures in view (lib/chambers.ts sideLabels). */
  chamberNames?: { lower: string; upper: string };
  /** Every legislature, without the "All legislatures" item, which the menu adds. */
  legislatures: MenuOption[];
  showChamber: boolean;
  /** The chosen legislatures' committees, without the "Any committee" item; empty when none is chosen. */
  committees: MenuOption[];
  sorts: MenuOption[];
  sentence: string;
  clearHref: string | null;
  className: string;
  children: ReactNode;
}) {
  // The seat chart's color changes in place, so it is read from the address, not the server's query.
  const live = useSearchParams();
  const current = useMemo(() => {
    if (!live) return served;
    const out: Query = { ...served };
    for (const k of LIVE_KEYS) out[k] = live.get(k) ?? undefined;
    return out;
  }, [served, live]);
  const clearHref = cleared ? withLive(cleared, live, LIVE_KEYS) : null;
  const router = useRouter();
  const [pending, load] = useListLoad();
  // The query the reader just chose, shown on the controls until the server's answer replaces it.
  const [shown, choose] = useOptimistic(current);
  const hrefFor = (changes: Record<string, string | null>) => withQuery(PATH, shown, { page: null, ...changes });
  const go = (changes: Record<string, string | null>) => {
    const next: Query = { ...shown, page: undefined };
    for (const [k, v] of Object.entries(changes)) next[k] = v ?? undefined;
    const href = withQuery(PATH, shown, { page: null, ...changes });
    load(() => {
      choose(next);
      router.push(href, { scroll: false });
    });
  };
  const goHref = (href: string) => {
    const next = Object.fromEntries(new URL(href, window.location.origin).searchParams);
    load(() => {
      choose(next);
      router.push(href, { scroll: false });
    });
  };

  // The search box: the reader's text, kept while they type. The address replaces it when it
  // changes from elsewhere: Back or Forward (even with the box in use), or a link while the box is
  // not in use. Each menu follows its new default on its own, so no control is remounted and
  // keyboard focus stays where it was.
  const [text, setText] = useState(current.q ?? "");
  const box = useRef<HTMLInputElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const popped = useRef(false);
  useEffect(() => {
    const onPop = () => {
      popped.current = true;
      if (timer.current) clearTimeout(timer.current);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  useEffect(() => {
    if (popped.current || document.activeElement !== box.current) setText(current.q ?? "");
    popped.current = false;
  }, [current]);
  useEffect(() => () => (timer.current ? clearTimeout(timer.current) : undefined), []);
  const search = (value: string) => {
    if (timer.current) clearTimeout(timer.current);
    const q = value.trim();
    if (q === (shown.q ?? "")) return;
    go({ q: q || null });
  };

  // Hidden inputs for a GET form with scripts off: every setting but `except`.
  const keep = (...except: string[]) =>
    Object.entries(current)
      .filter(([k, v]) => v && k !== "page" && !except.includes(k))
      .map(([k, v]) => <input key={k} type="hidden" name={k} value={v} />);
  const segment = (key: "chamber" | "party" | "status", fallback: string, options: { value: string; label: string }[]) => (
    <Segmented
      label={key === "status" ? "Status" : key[0]!.toUpperCase() + key.slice(1)}
      current={shown[key] ?? fallback}
      onNavigate={goHref}
      options={options.map((o) => ({ ...o, href: hrefFor({ [key]: o.value === fallback ? null : o.value }) }))}
    />
  );

  return (
    <>
      <div className={className} aria-label="Filter the directory" role="group">
        <form
          method="get"
          action={PATH}
          className="filter-row"
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            search(text);
          }}
        >
          {/* With scripts off this form sends the Legislature menu with every search, so it also
              sends the filter it opened with (`was`): the chart keeps its own pick unless the
              legislature changed (K-198). */}
          {keep("leg", "q")}
          {current.chart ? <input type="hidden" name="was" value={current.leg ?? ""} /> : null}
          <span className="label-inline lead">Legislature</span>
          <MultiMenuSelect
            name="leg"
            label="Legislature"
            anyLabel="All legislatures"
            many="legislatures"
            values={listOf(shown.leg)}
            options={legislatures}
            // A new legislature filter hands the chart back to it: the chart shows the first chosen
            // legislature again, not the one its own picker held (K-198).
            onChange={(v) => go({ leg: joined(v), chart: null, hl: null, q: text.trim() || null })}
          />
          <label htmlFor="q" className="label-inline">
            Search people
          </label>
          <input
            ref={box}
            id="q"
            name="q"
            type="search"
            value={text}
            maxLength={40}
            size={28}
            autoComplete="off"
            placeholder="Name, district, committee"
            onChange={(e) => {
              const v = e.target.value;
              setText(v);
              if (timer.current) clearTimeout(timer.current);
              timer.current = setTimeout(() => search(v), TYPE_PAUSE_MS);
            }}
          />
          <noscript>
            <button className="btn" type="submit">
              Search
            </button>
          </noscript>
        </form>
        {/* One filter to a line, each label in the same column, so every control starts at the same
            place whatever the legislature (K-183). A filter the choice rules out keeps its line with
            a short note, so the list below never moves when the legislature changes. */}
        {showChamber ? (
          <span className="filter-row">
            <span className="label-inline lead">Chamber</span>
            {segment("chamber", "all", [
              { value: "all", label: "Both" },
              { value: "lower", label: chamberNames.lower },
              { value: "upper", label: chamberNames.upper },
            ])}
          </span>
        ) : (
          <span className="filter-row" data-filter-note="chamber">
            <span className="label-inline lead">Chamber</span>
            <span className="note">One chamber</span>
          </span>
        )}
        <span className="filter-row">
          <span className="label-inline lead">Party</span>
          {segment("party", "all", [
            { value: "all", label: "All" },
            { value: "dem", label: "Democrats" },
            { value: "rep", label: "Republicans" },
            { value: "ind", label: "Independents and others" },
          ])}
        </span>
        <span className="filter-row">
          <span className="label-inline lead">Status</span>
          {segment("status", "current", [
            { value: "current", label: "Sitting" },
            { value: "former", label: "Former" },
            { value: "all", label: "Both" },
          ])}
        </span>
        {committees.length > 0 ? (
          <form method="get" action={PATH} className="filter-row" onSubmit={(e) => e.preventDefault()}>
            {keep("committee")}
            <span className="label-inline lead">Committee</span>
            <MultiMenuSelect
              name="committee"
              label="Committee"
              anyLabel="Any committee"
              many="committees"
              values={listOf(shown.committee)}
              options={committees}
              onChange={(v) => go({ committee: joined(v) })}
            />
            <noscript>
              <button className="btn" type="submit">
                Show
              </button>
            </noscript>
          </form>
        ) : (
          <span className="filter-row" data-filter-note="committee">
            <span className="label-inline lead">Committee</span>
            <span className="note">
              {listOf(shown.leg).length === 0 ? "Pick a legislature to filter by committee" : "No committees on file"}
            </span>
          </span>
        )}
      </div>

      <ListPanel
        id="directory"
        aria-labelledby="directory-summary"
        pending={pending}
      >
        <div className="list-head">
          <p id="directory-summary" className="list-summary" aria-live="polite">
            {sentence}{" "}
            {clearHref ? (
              <Link
                href={clearHref}
                scroll={false} data-keep-scroll=""
                prefetch={false}
                onClick={(e) => {
                  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
                  e.preventDefault();
                  setText("");
                  goHref(clearHref);
                }}
              >
                Clear filters
              </Link>
            ) : null}
          </p>
          <form method="get" action={PATH} className="menu-form" onSubmit={(e) => e.preventDefault()}>
            {keep("sort")}
            <span className="label-inline">Sort by</span>
            <MenuSelect
              name="sort"
              label="Sort by"
              defaultValue={shown.sort ?? "name"}
              options={sorts}
              onChange={(v) => go({ sort: v === "name" ? null : v })}
            />
            <noscript>
              <button className="btn" type="submit">
                Sort
              </button>
            </noscript>
          </form>
        </div>
        {children}
      </ListPanel>
    </>
  );
}
