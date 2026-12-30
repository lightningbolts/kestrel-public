"use client";
// The hearings page's filters (K-450, decision 0506), laid out and worked as the bill list's are
// (BillFilters.tsx): a search row across the top, the filters folded in a column on the left, and
// the list on the right. Upcoming or Past, chamber, and "Bills on the agenda" are segmented
// controls; committee is a menu; status takes several values. The controls sit in one GET form, so
// the page works without scripts; with scripts, each change goes to the new address in a
// transition that keeps the scroll position, and only the list redraws, dimmed while it loads.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, type ReactNode } from "react";
import { DatePick } from "@/components/DatePick";
import { useDatePause } from "@/components/useDatePause";
import { useFoldOnPhone } from "@/components/useFoldOnPhone";
import { ListPanel, useListLoad } from "@/components/ListPanel";
import { MenuSelect, type MenuOption } from "@/components/MenuSelect";
import { MultiMenuSelect } from "@/components/MultiMenuSelect";
import { Segmented } from "@/components/Segmented";
import { parseDay } from "@/lib/bill-filters";
import {
  HEARING_STATUSES,
  MAX_HEARING_SEARCH,
  hearingsHref,
  type HearingChange,
  type HearingFilters,
} from "@/lib/hearing-filters";
import { SearchHint } from "@/components/SearchHint";

const HINT = "Committee or bill number";

const FORM_ID = "hearing-filters";

export type HearingFilterMenus = {
  legislatures?: MenuOption[];
  currentState?: string;
  chambers: { kind: "lower" | "upper"; name: string }[];
  committees: MenuOption[];
};

export function HearingFilterPanel({
  state,
  filters,
  typed,
  errors,
  menus,
  sentence,
  clearHref,
  children,
}: {
  /** The legislature shown, as the address names it (empty for the reader's own). */
  state: string | undefined;
  filters: HearingFilters;
  typed: { from: string; to: string };
  errors: string[];
  menus: HearingFilterMenus;
  sentence: string;
  clearHref: string | null;
  children: ReactNode;
}) {
  const router = useRouter();
  const [pending, load] = useListLoad();
  // Filters fold on phones (design spec section 4, "Bills"; audit finding F29). The server draws
  // them open; the first script closes them below 900 px so a phone opens on the hearing list.
  const form = useRef<HTMLFormElement>(null);
  const go = (href: string) => load(() => router.push(href, { scroll: false }));
  const href = (changes: Record<string, HearingChange>) => hearingsHref(state, filters, changes);

  /** The address for the typed fields plus `changes`. A date stays as typed when it is not one. */
  function hrefWith(changes: Record<string, HearingChange>): string {
    const el = form.current?.elements;
    const read = (name: string) => ((el?.namedItem(name) as HTMLInputElement | null)?.value ?? "").trim();
    const day = (name: string) => {
      const v = read(name);
      return v ? (parseDay(v) ?? v) : null;
    };
    return href({ q: read("q").slice(0, MAX_HEARING_SEARCH) || null, from: day("from"), to: day("to"), ...changes });
  }
  const asTyped = (v: string) => (v ? (parseDay(v) ?? v) : null);
  const current = href({ from: asTyped(typed.from), to: asTyped(typed.to) });

  const viewOptions = [
    { value: "upcoming", label: "Upcoming", href: href({ view: null }) },
    { value: "past", label: "Past", href: href({ view: "past" }) },
  ];
  const chamberOptions = [
    { value: "", label: "Both chambers", href: href({ chamber: null }) },
    ...menus.chambers.map((c) => ({ value: c.kind, label: c.name, href: href({ chamber: c.kind }) })),
  ];
  const agenda = filters.testimony ? "testimony" : filters.withBill ? "bill" : "";
  const agendaOptions = [
    { value: "", label: "Any agenda", href: href({ agenda: null }) },
    { value: "bill", label: "Has a bill", href: href({ agenda: "bill" }) },
    ...(filters.view === "past" ? [] : [{ value: "testimony", label: "Takes testimony", href: href({ agenda: "testimony" }) }]),
  ];
  const datePaused = useDatePause(() => {
    if (hrefWith({}) !== current) go(hrefWith({}));
  });
  const dateField = (name: "from" | "to", id: string) => (
    <DatePick label={name === "from" ? "Dates from" : "Dates to"}>
      <input
        key={`${name}:${typed[name]}`}
        id={id}
        name={name}
        type="date"
        defaultValue={typed[name]}
        className="date-field"
        aria-describedby={errors.length ? "hearing-filter-errors" : undefined}
        onChange={(e) => datePaused(e.target.value)}
        onBlur={() => {
          if (hrefWith({}) !== current) go(hrefWith({}));
        }}
      />
    </DatePick>
  );

  return (
    <div className="bill-browse hearing-browse">
      <form
        ref={form}
        id={FORM_ID}
        method="get"
        action="/hearings"
        className="bill-filter-form"
        role="search"
        aria-label="Filter hearings"
        onSubmit={(e) => {
          e.preventDefault();
          go(hrefWith({}));
        }}
      >
        {state && !(menus.legislatures && menus.legislatures.length > 1) ? <input type="hidden" name="state" value={state} /> : null}
        <div className="row bill-search">
          <label htmlFor="hearing-q" className="sr-only">
            Search hearings
          </label>
          <input
            key={`q:${filters.q}`}
            id="hearing-q"
            name="q"
            type="text"
            defaultValue={filters.q}
            maxLength={MAX_HEARING_SEARCH}
            placeholder={HINT}
            className="grow"
          />
          <button className="btn" type="submit">
            Search
          </button>
          <SearchHint>{HINT}</SearchHint>
        </div>
        <details className="bill-fold hearing-fold" {...useFoldOnPhone()}>
          <summary>Filters</summary>
          <div className="filter-fields">
            {menus.legislatures && menus.legislatures.length > 1 ? (
              <div className="field" data-legislature-switch="">
                <span className="label-inline">Legislature</span>
                {filters.view === "past" ? <input type="hidden" name="view" value="past" /> : null}
                <MenuSelect
                  name="state"
                  label="Legislature"
                  options={[{ value: "", label: "All legislatures" }, ...menus.legislatures]}
                  defaultValue={menus.currentState ?? state ?? ""}
                  onChange={(v) =>
                    go(
                      hearingsHref(
                        v || undefined,
                        { ...filters, chamber: null, committee: null, from: null, to: null },
                        {},
                      ),
                    )
                  }
                />
              </div>
            ) : filters.view === "past" ? (
              <input type="hidden" name="view" value="past" />
            ) : null}
            {menus.chambers.length === 2 ? (
              <div className="field">
                <span className="label">Chamber</span>
                <Segmented label="Chamber" current={filters.chamber ?? ""} options={chamberOptions} onNavigate={go} />
                {filters.chamber ? <input type="hidden" name="chamber" value={filters.chamber} /> : null}
              </div>
            ) : null}
            {menus.committees.length > 0 || filters.committee ? (
              <div className="field">
                <span className="label">Committee</span>
                <MenuSelect
                  name="committee"
                  label="Committee"
                  options={[{ value: "", label: "Any committee" }, ...menus.committees]}
                  defaultValue={filters.committee ?? ""}
                  onChange={(v) => go(hrefWith({ committee: v || null }))}
                />
              </div>
            ) : null}
            <div className="field">
              <span className="label">Status</span>
              <MultiMenuSelect
                name="status"
                label="Status"
                options={HEARING_STATUSES.map((s) => ({ value: s.value, label: s.label }))}
                values={filters.statuses}
                anyLabel="Any status"
                many="statuses"
                onChange={(v) => go(hrefWith({ status: v }))}
              />
            </div>
            <div className="field">
              <span className="label">Bills on the agenda</span>
              <Segmented label="Bills on the agenda" current={agenda} options={agendaOptions} onNavigate={go} />
              {agenda ? <input type="hidden" name="agenda" value={agenda} /> : null}
            </div>
            <div className="field">
              <label className="label" htmlFor="hearing-from">
                Dates from
              </label>
              <span className="date-range">
                {dateField("from", "hearing-from")}
                <span className="label" aria-hidden="true">to</span>
                <label htmlFor="hearing-to" className="sr-only">
                  Dates to
                </label>
                {dateField("to", "hearing-to")}
              </span>
            </div>
            <noscript>
              <button className="btn" type="submit">
                Apply filters
              </button>
            </noscript>
          </div>
        </details>
        {errors.length ? (
          <p id="hearing-filter-errors" className="error mt-3 mb-0" role="alert">
            {errors.join(" ")}
          </p>
        ) : null}
      </form>
      <ListPanel aria-labelledby="hearing-list-summary" pending={pending}>
        <div className="list-head">
          <p id="hearing-list-summary" className="list-summary" aria-live="polite">
            {sentence}
          </p>
          <div className="menu-form">
            <Segmented label="When" current={filters.view} options={viewOptions} onNavigate={go} />
            {clearHref ? (
              <Link
                className="k-quiet"
                href={clearHref}
                scroll={false} data-keep-scroll=""
                prefetch={false}
                onClick={(e) => {
                  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                  e.preventDefault();
                  go(clearHref);
                }}
              >
                Clear filters
              </Link>
            ) : null}
          </div>
        </div>
        {children}
      </ListPanel>
    </div>
  );
}
