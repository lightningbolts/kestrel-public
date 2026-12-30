"use client";
// The public bill list's filters and sort (K-31, K-49). Legislature, type, stage, topic, subject, and
// sponsor take several values each (MultiMenuSelect); chamber and sponsor role take one. The controls
// sit in one GET form, so the page works without scripts: a native select stands in for each menu,
// one value at a time, and the Search and Apply buttons submit (decision 0067). With scripts, each change goes to the new address in a transition that
// keeps the scroll position, and only the list below redraws (design spec section 2). The list
// panel dims while the next one loads.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { DatePick } from "@/components/DatePick";
import { useDatePause } from "@/components/useDatePause";
import { useFoldOnPhone } from "@/components/useFoldOnPhone";
import { ListPanel, useListLoad } from "@/components/ListPanel";
import { MenuSelect, type MenuOption } from "@/components/MenuSelect";
import { MultiMenuSelect } from "@/components/MultiMenuSelect";
import { Segmented } from "@/components/Segmented";
import {
  sortOptions,
  MAX_SEARCH,
  billTypeSlug,
  filterHref,
  oneAbbr,
  parseDay,
  stageOptions,
  topicOptions,
  type BillFilters,
  type FilterChange,
} from "@/lib/bill-filters";
import { SearchHint } from "@/components/SearchHint";

const HINT = "A bill number, such as HB 1427, or words in the title";

/** The filter form's id: the sort menu sits outside it, over the list, and submits with it. */
const FORM_ID = "bill-filters";

/** The menus' items, each without its "any" item, which the menu adds. */
export type BillFilterMenus = {
  legislatures: MenuOption[];
  /** Lower then upper, for a legislature with two chambers; generic names otherwise. */
  chambers: { kind: "lower" | "upper"; name: string }[];
  /** The one chosen legislature's sessions with bills, newest first; empty with none or several. */
  sessions: MenuOption[];
  /** The bill types that have bills, by slug. */
  billTypes: MenuOption[];
  /** The chosen legislatures' subjects; empty with none chosen. */
  subjects: MenuOption[];
  sponsors: MenuOption[];
};

export function BillFilterPanel({
  filters,
  typed,
  errors,
  menus,
  sentence,
  clearHref,
  children,
}: {
  filters: BillFilters;
  typed: { from: string; to: string };
  errors: string[];
  menus: BillFilterMenus;
  sentence: string;
  clearHref: string | null;
  children: ReactNode;
}) {
  const router = useRouter();
  const [pending, load] = useListLoad();
  const form = useRef<HTMLFormElement>(null);
  const go = (href: string) => load(() => router.push(href, { scroll: false }));

  /** The address for the form's typed fields plus `changes`. A date stays as typed when it is not one. */
  function hrefWith(changes: Record<string, FilterChange>): string {
    const el = form.current?.elements;
    const read = (name: string) => ((el?.namedItem(name) as HTMLInputElement | null)?.value ?? "").trim();
    const day = (name: string) => {
      const v = read(name);
      return v ? (parseDay(v) ?? v) : null;
    };
    return filterHref(filters, { q: read("q").slice(0, MAX_SEARCH) || null, from: day("from"), to: day("to"), ...changes });
  }
  const typedNow = () => hrefWith({});
  const datePaused = useDatePause(() => {
    if (typedNow() !== current) go(typedNow());
  });
  // The address as it stands, with the dates as typed, so leaving an unchanged field does nothing.
  const asTyped = (v: string) => (v ? (parseDay(v) ?? v) : null);
  const current = filterHref(filters, {
    from: asTyped(typed.from),
    to: asTyped(typed.to),
  });

  const chamberOptions = [
    {
      value: "",
      label: "Both chambers",
      href: filterHref(filters, { chamber: null }),
    },
    ...menus.chambers.map((c) => ({
      value: c.kind,
      label: c.name,
      href: filterHref(filters, { chamber: c.kind }),
    })),
  ];
  const roleOptions = [
    {
      value: "primary",
      label: "Prime sponsor",
      href: filterHref(filters, { role: null }),
    },
    {
      value: "any",
      label: "Prime or cosponsor",
      href: filterHref(filters, { role: "any" }),
    },
    {
      value: "cosponsor",
      label: "Cosponsor",
      href: filterHref(filters, { role: "cosponsor" }),
    },
  ];
  const sorts = sortOptions(filters.q);
  // K-1040: MenuSelect keeps its own value until defaultValue changes. A Best match list too
  // large to rank falls back to latest action, so filters.sort is "latest" before and after the
  // navigation; the menu must show the effective sort once it settles, not the stale choice.
  // Show the picked value during the transition, then follow filters.sort (which keeps keyboard
  // focus and the no-script form unchanged).
  const [pickedSort, setPickedSort] = useState<string | null>(null);
  useEffect(() => {
    if (!pending) setPickedSort(null);
  }, [pending]);
  const sortValue = pending && pickedSort !== null ? pickedSort : filters.sort;

  return (
    <div className="bill-area bill-browse">
      {/* K-379: the search row runs across the top, the filters fold in a column on the left, and
          the list fills the right; the form's grid is the page's, so the list stays outside it. */}
      <form
        ref={form}
        id={FORM_ID}
        method="get"
        action="/bills"
        className="bill-filter-form"
        role="search"
        aria-label="Filter bills"
        onSubmit={(e) => {
          e.preventDefault();
          go(typedNow());
        }}
      >
        <div className="row bill-search">
          <label htmlFor="q" className="sr-only">
            Search bills
          </label>
          <input
            key={`q:${filters.q}`}
            id="q"
            name="q"
            type="text"
            defaultValue={filters.q}
            maxLength={MAX_SEARCH}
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
        <div className="filter-fields">
          <div className="field">
            <span className="label">Legislature</span>
            <MultiMenuSelect
              name="state"
              label="Legislature"
              options={menus.legislatures}
              values={filters.abbrs}
              anyLabel="All legislatures"
              many="legislatures"
              onChange={(v) => go(hrefWith({ state: v }))}
            />
          </div>
          {menus.sessions.length > 1 || filters.session ? (
            <div className="field">
              <span className="label">Session</span>
              <MenuSelect
                name="session"
                label="Session"
                options={[{ value: "", label: "Any session" }, ...menus.sessions]}
                defaultValue={filters.session ?? ""}
                onChange={(v) => go(hrefWith({ session: v || null }))}
              />
            </div>
          ) : null}
          {menus.chambers.length === 2 ? (
            <div className="field">
              <span className="label">Chamber</span>
              <Segmented label="Chamber" current={filters.chamber ?? ""} options={chamberOptions} onNavigate={go} />
              {filters.chamber ? <input type="hidden" name="chamber" value={filters.chamber} /> : null}
            </div>
          ) : null}
          {menus.billTypes.length > 1 || filters.billTypes.length ? (
            <div className="field">
              <span className="label">Type</span>
              <MultiMenuSelect
                name="type"
                label="Bill type"
                options={menus.billTypes}
                values={filters.billTypes.map(billTypeSlug)}
                anyLabel="Any type"
                many="types"
                onChange={(v) => go(hrefWith({ type: v }))}
              />
            </div>
          ) : null}
          <div className="field">
            <span className="label">Stage</span>
            <MultiMenuSelect
              name="stage"
              label="Stage"
              options={stageOptions(oneAbbr(filters))}
              values={filters.stages}
              anyLabel="Any stage"
              many="stages"
              onChange={(v) => go(hrefWith({ stage: v }))}
            />
          </div>
          <div className="field">
            <span className="label">Topic</span>
            <MultiMenuSelect
              name="topic"
              label="Topic"
              options={topicOptions()}
              values={filters.topics}
              anyLabel="Any topic"
              many="topics"
              onChange={(v) => go(hrefWith({ topic: v }))}
            />
          </div>
          {menus.subjects.length > 0 ? (
            <div className="field">
              <span className="label">Subject</span>
              {/* With scripts, the address is built from `onChange`'s list, never from this menu's
                  hidden input, which joins with commas that a subject may hold. */}
              <MultiMenuSelect
                name="subject"
                label="Subject"
                options={menus.subjects}
                values={filters.subjects}
                anyLabel="Any subject"
                many="subjects"
                onChange={(v) => go(hrefWith({ subject: v }))}
              />
            </div>
          ) : null}
          {menus.sponsors.length > 0 || filters.sponsors.length ? (
            <div className="field">
              <span className="label">Sponsor</span>
              <span className="row gap-8 sponsor-pick">
                <MultiMenuSelect
                  name="sponsor"
                  label="Sponsor"
                  options={menus.sponsors}
                  values={filters.sponsors}
                  anyLabel="Any sponsor"
                  many="sponsors"
                  onChange={(v) => go(hrefWith({ sponsor: v }))}
                />
                {/* A visible name, since the choice shows before any sponsor is picked. */}
                <span className="label-inline">Sponsor role</span>
                <Segmented label="Sponsor role" current={filters.sponsorRole} options={roleOptions} onNavigate={go} />
              </span>
              {filters.sponsorRole !== "primary" ? <input type="hidden" name="role" value={filters.sponsorRole} /> : null}
            </div>
          ) : null}
          <div className="field">
            <label className="label" htmlFor="from">
              Last action from
            </label>
            <span className="date-range">
              <DatePick label="Last action from">
                <input
                  key={`from:${typed.from}`}
                  id="from"
                  name="from"
                  type="date"
                  defaultValue={typed.from}
                  className="date-field"
                  aria-describedby={errors.length ? "filter-errors" : undefined}
                  onChange={(e) => datePaused(e.target.value)}
                  onBlur={() => {
                    if (typedNow() !== current) go(typedNow());
                  }}
                />
              </DatePick>
              <span className="label" aria-hidden="true">to</span>
                <label htmlFor="to" className="sr-only">
                Last action to
              </label>
              <DatePick label="Last action to">
                <input
                  key={`to:${typed.to}`}
                  id="to"
                  name="to"
                  type="date"
                  defaultValue={typed.to}
                  className="date-field"
                  aria-describedby={errors.length ? "filter-errors" : undefined}
                  onChange={(e) => datePaused(e.target.value)}
                  onBlur={() => {
                    if (typedNow() !== current) go(typedNow());
                  }}
                />
              </DatePick>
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
          <p id="filter-errors" className="error mt-3 mb-0" role="alert">
            {errors.join(" ")}
          </p>
        ) : null}
      </form>
      <ListPanel aria-labelledby="bill-list-summary" pending={pending}>
        <div className="list-head">
          <p id="bill-list-summary" className="list-summary" aria-live="polite">
            {sentence}
          </p>
          <div className="menu-form">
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
            <span className="label-inline">Sort by</span>
            <MenuSelect
              name="sort"
              label="Sort by"
              options={sorts}
              value={sortValue}
              form={FORM_ID}
              onChange={(v) => {
                setPickedSort(v);
                go(hrefWith({ sort: v }));
              }}
            />
            <noscript>
              <button className="btn" type="submit" form={FORM_ID}>
                Sort
              </button>
            </noscript>
          </div>
        </div>
        {children}
      </ListPanel>
    </div>
  );
}
