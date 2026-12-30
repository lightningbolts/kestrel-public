"use client";
// The /rules filters (K-941, decision 0842): agency, stage (filing kind), title, and date, all in
// the address so Back, paging, and a copied link keep them. Laid out like the bill and hearing
// filters (BillFilters.tsx, HearingFilters.tsx): the search row across the top, the filters
// folded in a column on the left, and the lists on the right. A title search is a GET form with a
// Search button; a menu or a whole date applies as soon as it is chosen. With scripts off the
// form still submits through its Apply filters button.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, type ReactNode } from "react";
import { DatePick } from "@/components/DatePick";
import { useFoldOnPhone } from "@/components/useFoldOnPhone";
import { ListPanel, useListLoad } from "@/components/ListPanel";
import { MenuSelect, type MenuOption } from "@/components/MenuSelect";
import { withQuery } from "@/lib/paging";
import { RULES_PATH, rulesQuery, type RulesFilters as Filters } from "@/lib/data/rulesKinds";
import { SearchHint } from "@/components/SearchHint";

const HINT = "Words in a rule filing's title";

const WHOLE_DATE = /^\d{4}-\d{1,2}-\d{1,2}$/;

export function RulesFilters({
  filters,
  jurisdictions,
  agencies,
  stages,
  typed,
  errors,
  clearHref,
  sentence,
  browse,
  children,
}: {
  filters: Filters;
  /** The legislatures with rules, without "All legislatures", which the menu adds first (K-1049). */
  jurisdictions: MenuOption[];
  /** Null with every legislature shown: an agency and a stage belong to one register. */
  agencies: MenuOption[] | null;
  stages: MenuOption[] | null;
  typed: { state: string; title: string; date: string };
  errors: string[];
  clearHref: string | null;
  sentence: string;
  /** The link to the shown legislature's code. */
  browse: { href: string; label: string } | null;
  children: ReactNode;
}) {
  const router = useRouter();
  const [pending, load] = useListLoad();
  const dateRef = useRef<HTMLInputElement>(null);
  const current = rulesQuery(filters);
  const go = (changes: Record<string, string | null>) => {
    const next = { ...current, ...Object.fromEntries(Object.entries(changes).map(([k, v]) => [k, v ?? undefined])), page: undefined };
    const href = withQuery(RULES_PATH, {}, Object.fromEntries(Object.entries(next).map(([k, v]) => [k, v ?? null])));
    load(() => router.push(href, { scroll: false }));
  };
  const keep = (...except: string[]) =>
    Object.entries(current)
      .filter(([k, v]) => v && k !== "page" && !except.includes(k))
      .map(([k, v]) => <input key={k} type="hidden" name={k} value={v} />);
  useEffect(() => {
    const el = dateRef.current;
    if (el && document.activeElement !== el && el.value !== (current.date ?? typed.date)) {
      el.value = current.date ?? typed.date;
    }
  }, [current.date, typed.date]);
  return (
    <div className="bill-area bill-browse rules-browse">
      <form
        id="rules-filters"
        method="get"
        action={RULES_PATH}
        className="bill-filter-form"
        role="search"
        aria-label="Filter rules"
        onSubmit={(e) => {
          e.preventDefault();
          const fd = new FormData(e.currentTarget);
          const value = String(fd.get("title") ?? "").replace(/\s+/g, " ").trim();
          go({
            title: value || null,
            agency: String(fd.get("agency") ?? "") || null,
            stage: String(fd.get("stage") ?? "") || null,
            date: String(fd.get("date") ?? "").trim() || null,
          });
        }}
      >
        <div className="row bill-search">
          <label htmlFor="rules-title" className="sr-only">
            Search rule filings by title
          </label>
          <input
            key={`title:${current.title ?? ""}`}
            id="rules-title"
            name="title"
            type="text"
            defaultValue={filters.title}
            maxLength={100}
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
          <div className="filter-fields rules-filter-fields">
            {keep("state", "title", "agency", "stage", "date")}
            <div className="field">
              <span className="label">Jurisdiction</span>
              <MenuSelect
                key={`state:${filters.state ?? ""}`}
                name="state"
                label="Jurisdiction"
                options={[{ value: "all", label: "All legislatures" }, ...jurisdictions]}
                defaultValue={filters.state ?? "all"}
                // An agency, a stage and a bill are the last legislature's; the title and date carry over.
                onChange={(v) => go({ state: v === "all" ? null : v || null, agency: null, stage: null, bill: null })}
              />
            </div>
            {agencies ? (
            <div className="field">
              <span className="label">Agency</span>
              <MenuSelect
                name="agency"
                label="Agency"
                placeholder="All agencies"
                options={agencies}
                defaultValue={filters.agency ?? ""}
                onChange={(v) => go({ agency: v || null })}
                submitOnChange
              />
            </div>
            ) : null}
            {stages ? (
            <div className="field">
              <span className="label">Stage</span>
              <MenuSelect
                name="stage"
                label="Stage"
                placeholder="All stages"
                options={stages}
                defaultValue={filters.stage ?? ""}
                onChange={(v) => go({ stage: v || null })}
                submitOnChange
              />
            </div>
            ) : null}
            <div className="field">
              <label className="label" htmlFor="rules-date">
                Filed on
              </label>
              <DatePick label="Filed on">
                <input
                  ref={dateRef}
                  id="rules-date"
                  name="date"
                  type="date"
                  className="date-field"
                  defaultValue={filters.date ?? typed.date}
                  onChange={(e) => {
                    const v = e.target.value.trim();
                    if (v === "" || WHOLE_DATE.test(v)) go({ date: v || null });
                  }}
                />
              </DatePick>
            </div>
            <noscript>
              <button className="btn" type="submit">
                Apply filters
              </button>
            </noscript>
          </div>
        </details>
        {errors.length > 0 ? (
          <p id="rules-filter-errors" className="error mt-3 mb-0" role="alert">
            {errors.join(" ")}
          </p>
        ) : null}
      </form>
      <ListPanel aria-labelledby="rules-list-summary" pending={pending}>
        <div className="list-head">
          <p id="rules-list-summary" className="list-summary" aria-live="polite">
            {sentence}{" "}
            {clearHref ? (
              <Link href={clearHref} scroll={false} data-keep-scroll="" prefetch={false}>
                Clear filters
              </Link>
            ) : null}
          </p>
          {browse ? (
            <div className="menu-form">
              <Link className="k-quiet" href={browse.href} prefetch={false}>
                {browse.label}
              </Link>
            </div>
          ) : null}
        </div>
        {children}
      </ListPanel>
    </div>
  );
}
