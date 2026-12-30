"use client";
// The floor vote list's filters (K-858, decision 0766), laid out and worked as the bill list's and
// the hearings page's are (BillFilters.tsx, HearingFilters.tsx): a search row across the top, the
// filters folded in a column on the left, and the list on the right. Chamber and vote type are
// segmented controls; legislature and result are menus; the dates are native date fields. The
// controls sit in one GET form, so the page works without scripts; with scripts, each change goes
// to the new address in a transition that keeps the scroll position, so the old rows stay in place,
// dimmed, until the new ones replace them (K-326, decision 0399).
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, type ReactNode } from "react";
import { DatePick } from "@/components/DatePick";
import { useDatePause } from "@/components/useDatePause";
import { useFoldOnPhone } from "@/components/useFoldOnPhone";
import { ListPanel, useListLoad } from "@/components/ListPanel";
import { MenuSelect, type MenuOption } from "@/components/MenuSelect";
import { Segmented } from "@/components/Segmented";
import { MAX_SEARCH, parseDay } from "@/lib/bill-filters";
import { FLOOR_VOTE_RESULTS, floorVotesHref, type FloorVoteFilters } from "@/lib/vote-filters";
import { SearchHint } from "@/components/SearchHint";

const HINT = "A bill number, or words in the motion or the bill";

const FORM_ID = "floor-vote-filters";

export function FloorVoteFilterPanel({
  state,
  filters,
  typed,
  errors,
  legislatures,
  currentState,
  chambers,
  appointmentsLabel = "Appointments",
  sentence,
  clearHref,
  children,
}: {
  /** The legislature shown, as the address names it (empty for the reader's own). */
  state: string | undefined;
  filters: FloorVoteFilters;
  typed: { from: string; to: string };
  errors: string[];
  /** Every legislature with floor votes to choose from; the menu shows only with two or more. */
  legislatures: MenuOption[];
  /** The legislature shown, named by the address or the reader's district. */
  currentState: string;
  /** The legislature's voting chambers; the switch shows only with two. */
  chambers: { kind: string; name: string }[];
  /** The appointments choice's label ("Appointments", or "Nominations" for Congress), or null
      when the legislature has no appointment roll call, so the Vote type control is left out
      (decision 0768). Left out, the choice is "Appointments". */
  appointmentsLabel?: string | null;
  sentence: string;
  clearHref: string | null;
  children: ReactNode;
}) {
  const router = useRouter();
  const [pending, load] = useListLoad();
  // Filters fold on phones (design spec section 4, "Bills"; audit finding F29). The server draws
  // them open; the first script closes them below 900 px so a phone opens on the list.
  const form = useRef<HTMLFormElement>(null);
  const go = (href: string) => load(() => router.push(href, { scroll: false }));
  const href = (changes: Record<string, string | null>) => floorVotesHref(state, filters, changes);

  /** The address for the typed fields plus `changes`. A date stays as typed when it is not one. */
  function hrefWith(changes: Record<string, string | null>): string {
    const el = form.current?.elements;
    const read = (name: string) => ((el?.namedItem(name) as HTMLInputElement | null)?.value ?? "").trim();
    const day = (name: string) => {
      const v = read(name);
      return v ? (parseDay(v) ?? v) : null;
    };
    return href({ q: read("q").replace(/\s+/g, " ").slice(0, MAX_SEARCH) || null, from: day("from"), to: day("to"), ...changes });
  }
  const asTyped = (v: string) => (v ? (parseDay(v) ?? v) : null);
  const current = href({ from: asTyped(typed.from), to: asTyped(typed.to) });

  const chamberOptions = [
    { value: "", label: "Both chambers", href: href({ chamber: null }) },
    ...chambers.map((c) => ({ value: c.kind, label: c.name, href: href({ chamber: c.kind }) })),
  ];
  const typeOptions = [
    { value: "all", label: "All votes", href: href({ type: "all" }) },
    { value: "appointments", label: appointmentsLabel ?? "Appointments", href: href({ type: "appointments" }) },
  ];
  const datePaused = useDatePause(() => {
    if (hrefWith({}) !== current) go(hrefWith({}));
  });
  const dateField = (name: "from" | "to", id: string) => (
    <DatePick label={name === "from" ? "Voted from" : "Voted to"}>
      <input
        key={`${name}:${typed[name]}`}
        id={id}
        name={name}
        type="date"
        defaultValue={typed[name]}
        className="date-field"
        aria-describedby={errors.length ? "floor-vote-filter-errors" : undefined}
        onChange={(e) => datePaused(e.target.value)}
        onBlur={() => {
          if (hrefWith({}) !== current) go(hrefWith({}));
        }}
      />
    </DatePick>
  );
  const menu = legislatures.length > 1;

  return (
    <div className="bill-browse vote-browse">
      <form
        ref={form}
        id={FORM_ID}
        method="get"
        action="/votes"
        className="bill-filter-form"
        role="search"
        aria-label="Filter floor votes"
        onSubmit={(e) => {
          e.preventDefault();
          go(hrefWith({}));
        }}
      >
        {state && !menu ? <input type="hidden" name="state" value={state} /> : null}
        <div className="row bill-search">
          <label htmlFor="floor-vote-q" className="sr-only">
            Search floor votes
          </label>
          <input
            key={`q:${filters.q}`}
            id="floor-vote-q"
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
            {menu ? (
              <div className="field" data-legislature-switch="">
                <span className="label">Legislature</span>
                <MenuSelect
                  name="state"
                  label="Legislature"
                  options={legislatures}
                  defaultValue={currentState}
                  onChange={(v) => go(floorVotesHref(state, filters, { state: v || null }))}
                />
              </div>
            ) : null}
            {chambers.length === 2 ? (
              <div className="field">
                <span className="label">Chamber</span>
                <Segmented label="Chamber" current={filters.chamber ?? ""} options={chamberOptions} onNavigate={go} />
                {filters.chamber ? <input type="hidden" name="chamber" value={filters.chamber} /> : null}
              </div>
            ) : null}
            {appointmentsLabel ? (
              <div className="field">
                <span className="label">Vote type</span>
                <Segmented label="Vote type" current={filters.kind} options={typeOptions} onNavigate={go} />
                {filters.kind === "appointments" ? <input type="hidden" name="type" value="appointments" /> : null}
              </div>
            ) : null}
            {/* An appointment confirmation has no stored result (K-596), so the appointments list
                offers no result filter. */}
            {filters.kind === "all" ? (
              <div className="field">
                <span className="label">Result</span>
                <MenuSelect
                  name="result"
                  label="Result"
                  options={[{ value: "", label: "Any result" }, ...FLOOR_VOTE_RESULTS]}
                  defaultValue={filters.result ?? ""}
                  onChange={(v) => go(hrefWith({ result: v || null }))}
                />
              </div>
            ) : null}
            <div className="field">
              <label className="label" htmlFor="floor-vote-from">
                Dates voted
              </label>
              <span className="date-range">
                {dateField("from", "floor-vote-from")}
                <span className="label" aria-hidden="true">to</span>
                <label htmlFor="floor-vote-to" className="sr-only">
                  Voted to
                </label>
                {dateField("to", "floor-vote-to")}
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
          <p id="floor-vote-filter-errors" className="error mt-3 mb-0" role="alert">
            {errors.join(" ")}
          </p>
        ) : null}
      </form>
      <ListPanel aria-labelledby="floor-vote-summary" pending={pending}>
        <div className="list-head">
          <p id="floor-vote-summary" className="list-summary" aria-live="polite">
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
