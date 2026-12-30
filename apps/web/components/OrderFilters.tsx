"use client";
// The executive order list's filters and sort (K-60). "Issued by" and "Status" take several values
// each (`j=us,wa&status=in_effect,expired`); the sort takes one. Every control applies on its own: a
// menu on each choice, a date once it is whole (after a short pause) or when the field loses focus, with
// no Show button to press. The dates are native date fields (YYYY-MM-DD), as on the bill list
// (design spec section 3, decision 0624, which replaces the typed text of 0044). Each change goes to the new address in a transition that keeps the
// scroll position; the menus show the choice at once, and the list below dims until the next one
// arrives (design spec section 2). With scripts off, the controls sit in GET forms whose buttons sit
// in <noscript>, so the page still works (decision 0067).
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useOptimistic, useRef, type ReactNode } from "react";
import { DatePick } from "@/components/DatePick";
import { DATE_PAUSE_MS, WHOLE_DATE } from "@/components/useDatePause";
import { ListPanel, useListLoad } from "@/components/ListPanel";
import { MenuSelect, type MenuOption } from "@/components/MenuSelect";
import { MultiMenuSelect } from "@/components/MultiMenuSelect";
import { withQuery } from "@/lib/paging";
import { SearchHint } from "@/components/SearchHint";

const HINT = "An order number, such as 14439 or 26-07, or words in the title";

const PATH = "/executive-orders";
/** How long a date field waits after the last change before it applies. */
/** A whole date as typed; the year keeps partial years such as 0002 out. */

type Query = Record<string, string | undefined>;
type DateKey = "from" | "to";

/** The values of a multi-select filter from its comma-separated address value. */
const listOf = (v: string | undefined) => (v ? v.split(",").filter(Boolean) : []);

export function OrderFilterPanel({
  current,
  typed,
  places,
  statuses,
  sorts,
  sentence,
  clearHref,
  errors,
  children,
}: {
  /** The query as the page understood it; `page` is dropped on any change. */
  current: Query;
  /** The dates as typed, which may not be dates (shown with an error). */
  typed: { from: string; to: string };
  /** The jurisdictions, without the "every jurisdiction" item, which the menu adds. */
  places: MenuOption[];
  /** The statuses, without the "any status" item. */
  statuses: MenuOption[];
  sorts: MenuOption[];
  sentence: string;
  clearHref: string | null;
  errors: string[];
  children: ReactNode;
}) {
  const router = useRouter();
  const [pending, load] = useListLoad();
  const [shown, choose] = useOptimistic(current);
  const navigate = (next: Query) => {
    const href = withQuery(PATH, {}, Object.fromEntries(Object.entries(next).map(([k, v]) => [k, v ?? null])));
    load(() => {
      choose(next);
      router.push(href, { scroll: false });
    });
  };
  const go = (changes: Record<string, string | null>) => {
    const next: Query = { ...shown, page: undefined };
    for (const [k, v] of Object.entries(changes)) next[k] = v ?? undefined;
    navigate(next);
  };

  // The date fields are uncontrolled, so a redraw never resets what is being typed. The address replaces a field's text when it changes from elsewhere: Back or Forward (even with the
  // field in use), or a link while the field is not in use. No control is remounted, so keyboard
  // focus stays where it was.
  const fields = { from: useRef<HTMLInputElement>(null), to: useRef<HTMLInputElement>(null) };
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
    const fresh = { from: current.from ?? typed.from, to: current.to ?? typed.to };
    for (const key of ["from", "to"] as const) {
      const el = fields[key].current;
      if (el && (popped.current || document.activeElement !== el) && el.value !== fresh[key]) el.value = fresh[key];
    }
    popped.current = false;
    // `fields` holds refs, which never change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current, typed.from, typed.to]);
  useEffect(() => () => (timer.current ? clearTimeout(timer.current) : undefined), []);
  /**
   * Apply a date that differs from the address. After a pause only a whole date, or an empty field,
   * applies, so a date part way through being typed waits. When the field loses focus, or the form is
   * submitted, any text applies, so the server can say a date it cannot read is not a date. The
   * address's date is the one typed when the server rejected it, so clearing a rejected date removes it
   * and its error.
   */
  const applyDate = (key: DateKey, raw: string, settled = true) => {
    if (timer.current) clearTimeout(timer.current);
    const value = raw.trim();
    if (!settled && value !== "" && !WHOLE_DATE.test(value)) return;
    if (value === (shown[key] ?? typed[key])) return;
    go({ [key]: value || null });
  };

  // Hidden inputs for a GET form with scripts off: every setting but `except`.
  const keep = (...except: string[]) =>
    Object.entries(current)
      .filter(([k, v]) => v && k !== "page" && !except.includes(k))
      .map(([k, v]) => <input key={k} type="hidden" name={k} value={v} />);
  const dateField = (key: DateKey, id: string) => (
    <DatePick label={key === "from" ? "Signed from" : "Signed to"}>
      <input
        ref={fields[key]}
        id={id}
        name={key}
        type="date"
        className="date-field"
        aria-describedby={errors.length > 0 ? "eo-errors" : undefined}
        defaultValue={current[key] ?? typed[key]}
        onChange={(e) => {
          const v = e.target.value;
          if (timer.current) clearTimeout(timer.current);
          timer.current = setTimeout(() => applyDate(key, v, false), DATE_PAUSE_MS);
        }}
        onBlur={(e) => applyDate(key, e.target.value)}
      />
    </DatePick>
  );

  return (
    <div className="bill-browse">
      {/* The search box, as on the bill list (decision 0598): an order number or words in the
          title. Keyed on the address's search, so Back, Forward, and Clear filters reset it. */}
      <form
        method="get"
        action={PATH}
        className="row bill-search order-search"
        role="search"
        aria-label="Search executive orders"
        onSubmit={(e) => {
          e.preventDefault();
          const value = String(new FormData(e.currentTarget).get("q") ?? "").replace(/\s+/g, " ").trim();
          go({ q: value || null });
        }}
      >
        {keep("q")}
        <label htmlFor="eo-q" className="sr-only">
          Search executive orders
        </label>
        <input
          key={`q:${current.q ?? ""}`}
          id="eo-q"
          name="q"
          type="text"
          defaultValue={current.q ?? ""}
          maxLength={100}
          placeholder={HINT}
          className="grow"
        />
        <button className="btn" type="submit">
          Search
        </button>
        <SearchHint>{HINT}</SearchHint>
      </form>
      <details className="bill-fold" open>
        <summary>Filters</summary>
        <form
          method="get"
          action={PATH}
          className="filter-fields"
          role="search"
          aria-label="Filter executive orders"
          onSubmit={(e) => {
            e.preventDefault();
            applyDate("from", fields.from.current?.value ?? "");
            applyDate("to", fields.to.current?.value ?? "");
          }}
        >
          {keep("j", "status", "from", "to")}
          <div className="field">
            <span className="label-inline">Issued by</span>
            <MultiMenuSelect
              name="j"
              label="Issued by"
              anyLabel="All jurisdictions"
              many="jurisdictions"
              values={listOf(shown.j)}
              options={places}
              onChange={(v) => go({ j: v.join(",") || null })}
            />
          </div>
          <div className="field">
            <span className="label-inline">Status</span>
            <MultiMenuSelect
              name="status"
              label="Status"
              anyLabel="Any status"
              many="statuses"
              values={listOf(shown.status)}
              options={statuses}
              onChange={(v) => go({ status: v.join(",") || null })}
            />
          </div>
          <div className="field">
            <label className="label-inline" htmlFor="eo-from">
              Signed from
            </label>
            {dateField("from", "eo-from")}
          </div>
          <div className="field">
            <label className="label-inline" htmlFor="eo-to">
              Signed to
            </label>
            {dateField("to", "eo-to")}
          </div>
          <noscript>
            <button className="btn" type="submit">
              Apply filters
            </button>
          </noscript>
        </form>
        {errors.length > 0 ? (
          <p id="eo-errors" className="error" role="alert">
            {errors.join(" ")}
          </p>
        ) : null}
      </details>

      <ListPanel id="orders" aria-labelledby="orders-summary" pending={pending}>
        <div className="list-head">
          <p id="orders-summary" className="list-summary" aria-live="polite">
            {sentence}{" "}
            {clearHref ? (
              <Link
                href={clearHref}
                scroll={false} data-keep-scroll=""
                onClick={(e) => {
                  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
                  e.preventDefault();
                  for (const el of [fields.from.current, fields.to.current]) if (el) el.value = "";
                  navigate(Object.fromEntries(new URL(clearHref, window.location.origin).searchParams));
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
              defaultValue={shown.sort ?? "newest"}
              options={sorts}
              onChange={(v) => go({ sort: v === "newest" ? null : v })}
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
    </div>
  );
}
