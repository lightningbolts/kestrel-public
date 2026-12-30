"use client";
// The Statutes page's filters (K-1232, decision 1000), laid out as on Rules (rules/RulesFilters.tsx):
// the search row across the top, the filters folded in a column on the left, the lists on the right.
// Every choice is in the address. With scripts off the form submits through Apply filters.
import Link from "next/link";
import { useRouter } from "next/navigation";
import type { ReactNode } from "react";
import { useFoldOnPhone } from "@/components/useFoldOnPhone";
import { ListPanel, useListLoad } from "@/components/ListPanel";
import { MenuSelect, type MenuOption } from "@/components/MenuSelect";
import { SearchHint } from "@/components/SearchHint";
import { MAX_QUERY } from "@/lib/search";
import { STATUTES_PATH, statutesHref, type StatutesFilters as Filters } from "@/lib/statutes/feed";

const HINT = "Citation, heading or code name";

export function StatutesFilters({
  filters: f,
  jurisdictions,
  sessions,
  sentence,
  browse,
  children,
}: {
  filters: Filters;
  jurisdictions: MenuOption[];
  /** Null with every legislature shown: a session belongs to one of them. */
  sessions: MenuOption[] | null;
  sentence: string;
  /** The link to the shown legislature's code, or down to the bills below every code. */
  browse: { href: string; label: string } | null;
  children: ReactNode;
}) {
  const router = useRouter();
  const [pending, load] = useListLoad();
  const go = (next: Partial<Filters>) => load(() => router.push(statutesHref({ ...f, ...next }), { scroll: false }));
  return (
    <div className="bill-area bill-browse rules-browse">
      <form
        method="get"
        action={STATUTES_PATH}
        className="bill-filter-form"
        role="search"
        aria-label="Filter statutes"
        onSubmit={(e) => {
          e.preventDefault();
          go({ q: String(new FormData(e.currentTarget).get("q") ?? "").replace(/\s+/g, " ").trim() });
        }}
      >
        <div className="row bill-search">
          <label htmlFor="statutes-q" className="sr-only">
            Search statutes and codes
          </label>
          <input key={`q:${f.q}`} id="statutes-q" name="q" type="text" defaultValue={f.q} maxLength={MAX_QUERY} placeholder={HINT} className="grow" />
          <button className="btn" type="submit">
            Search
          </button>
          <SearchHint>{HINT}</SearchHint>
        </div>
        <details className="bill-fold" {...useFoldOnPhone()}>
          <summary>Filters</summary>
          <div className="filter-fields rules-filter-fields">
            <div className="field">
              <span className="label">Jurisdiction</span>
              <MenuSelect
                key={`state:${f.state ?? ""}`}
                name="state"
                label="Jurisdiction"
                options={[{ value: "all", label: "All legislatures" }, ...jurisdictions]}
                defaultValue={f.state ?? "all"}
                onChange={(v) => go({ state: v === "all" ? null : v || null, session: null })}
              />
            </div>
            {sessions && sessions.length > 0 ? (
              <div className="field">
                <span className="label">Session</span>
                <MenuSelect
                  key={`session:${f.state ?? ""}:${f.session ?? ""}`}
                  name="session"
                  label="Session"
                  options={[{ value: "all", label: "All sessions" }, ...sessions]}
                  defaultValue={f.session ?? "all"}
                  onChange={(v) => go({ session: v === "all" ? null : v || null })}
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
      <ListPanel aria-labelledby="statutes-summary" pending={pending}>
        <div className="list-head">
          <p id="statutes-summary" className="list-summary" aria-live="polite">
            {sentence}{" "}
            {f.q || f.session ? (
              <Link href={statutesHref({ state: f.state, session: null, q: "" })} scroll={false} data-keep-scroll="" prefetch={false}>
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
