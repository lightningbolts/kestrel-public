"use client";
// The /lobbying search and filters (K-972, decision 0869), laid out and worked as the rules page's
// and the floor votes page's are (RulesFilters.tsx, FloorVoteFilters.tsx): the search across the
// top, the filters folded in a column on the left (Jurisdiction, Period, Issue), and the result
// sentence, quick links and list on the right. They are built from the same parts (MenuSelect,
// useFoldOnPhone) and the same classes (bill-browse, bill-filter-form, bill-search, bill-fold,
// filter-fields, list-panel), so no stylesheet is new. Every choice is in the address (j, period,
// issue, q, page), so Back, paging and a copied link keep it. The form is a plain GET form, so the
// page works with scripts off; with scripts a menu applies as soon as it is chosen, and the old
// rows stay in place, dimmed, until the new ones arrive.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, type ReactNode } from "react";
import { useFoldOnPhone } from "@/components/useFoldOnPhone";
import { ListPanel, useListLoad } from "@/components/ListPanel";
import { MenuSelect, type MenuOption } from "@/components/MenuSelect";
import { ALL_PLACES, LOBBY_PLACES, lobbyHref } from "@/lib/data/lobbyingLabels";
import { SearchHint } from "@/components/SearchHint";

const HINT = "An organization's name";

const MAX_Q = 80;

export function LobbyFilters({
  place,
  places,
  period,
  periodChosen,
  periods,
  periodValue,
  issue,
  issues,
  q,
  sentence,
  clearHref,
  children,
}: {
  /** The place shown, by abbreviation ("wa", "us", "or"), or ALL_PLACES. */
  place: string;
  /** Every place the menu offers under "All legislatures": Washington, Congress, and the states loaded as data. */
  places: MenuOption[];
  /** The shown period's first day; null when the place has no totals yet. */
  period: string | null;
  /** The address names the period (it is not just the newest). */
  periodChosen: boolean;
  /** The periods' menu: the address form (`2025`, `2025-q3`) and its label. */
  periods: MenuOption[];
  /** The shown period's address form. */
  periodValue: string | null;
  issue: string | null;
  issues: MenuOption[];
  q: string | null;
  sentence: string;
  clearHref: string | null;
  children: ReactNode;
}) {
  const router = useRouter();
  const [pending, load] = useListLoad();
  const form = useRef<HTMLFormElement>(null);
  const go = (href: string) => load(() => router.push(href, { scroll: false }));
  const typed = () => {
    const v = (form.current?.elements.namedItem("q") as HTMLInputElement | null)?.value ?? "";
    return v.replace(/\s+/g, " ").trim().slice(0, MAX_Q) || null;
  };
  // Read when a control is used, never while rendering: the box is uncontrolled, so its words
  // exist only in the page, and a value captured in a render is the one before the reader typed.
  const here = () => ({ place, period: periodChosen ? period : null, issue, q: typed() });
  /** The address for the typed words plus `change`; a new place or period starts at page 1. */
  const to = (change: Record<string, string | null>) => lobbyHref(here(), change);
  return (
    <div className="bill-area bill-browse lobby-browse">
      <form
        ref={form}
        id="lobby-search"
        method="get"
        action="/lobbying"
        className="bill-filter-form"
        role="search"
        aria-label="Search lobbying"
        onSubmit={(e) => {
          e.preventDefault();
          go(to({}));
        }}
      >
        <div className="row bill-search">
          <label htmlFor="lobby-q" className="sr-only">
            Search by organization name
          </label>
          <input
            key={`q:${q ?? ""}`}
            id="lobby-q"
            name="q"
            defaultValue={q ?? ""}
            type="text"
            maxLength={MAX_Q}
            placeholder={HINT}
            className="grow"
          />
          <button className="btn" type="submit">
            Search
          </button>
          <SearchHint>{HINT}</SearchHint>
        </div>
        <details className="bill-fold" {...useFoldOnPhone()}>
          <summary>Filters</summary>
          <div className="filter-fields lobby-filter-fields">
            <div className="field">
              <span className="label">Jurisdiction</span>
              <MenuSelect
                key={`j:${place}`}
                name="j"
                label="Jurisdiction"
                options={[{ value: ALL_PLACES, label: "All legislatures" }, ...places]}
                defaultValue={place}
                // A new place has its own periods and issues, so those start over.
                onChange={(v) => go(lobbyHref({ place: v || ALL_PLACES, period: null, issue: null, q: typed() }))}
              />
            </div>
            {periods.length > 0 ? (
              <div className="field">
                <span className="label">Period</span>
                <MenuSelect
                  key={`period:${periodValue}`}
                  name="period"
                  label="Period"
                  options={periods}
                  defaultValue={periodValue ?? ""}
                  // A new period has its own issues.
                  onChange={(v) => go(lobbyHref({ ...here(), issue: null }, { period: v || null }))}
                />
              </div>
            ) : null}
            {/* A state whose reports name no issue has no menu for one (K-978). */}
            {periods.length > 0 && (issues.length > 0 || place in LOBBY_PLACES) ? (
              <div className="field">
                <span className="label">Issue</span>
                <MenuSelect
                  key={`issue:${issue ?? ""}`}
                  name="issue"
                  label="Issue"
                  options={[{ value: "", label: "Every issue" }, ...issues]}
                  defaultValue={issue ?? ""}
                  onChange={(v) => go(to({ issue: v || null }))}
                />
              </div>
            ) : null}
            <noscript>
              <button className="btn" type="submit">
                Apply filters
              </button>
            </noscript>
          </div>
        </details>
      </form>
      <ListPanel aria-labelledby="lobby-summary" pending={pending}>
        <div className="list-head">
          <p id="lobby-summary" className="list-summary" aria-live="polite">
            {sentence}{" "}
            {clearHref ? (
              <Link
                className="k-quiet"
                href={clearHref}
                scroll={false}
                data-keep-scroll=""
                prefetch={false}
                onClick={(e) => {
                  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
                  e.preventDefault();
                  go(clearHref);
                }}
              >
                Clear filters
              </Link>
            ) : null}
          </p>
        </div>
        {children}
      </ListPanel>
    </div>
  );
}
