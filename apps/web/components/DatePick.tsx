"use client";
// The site's date picker (K-722, decision 0700). It wraps a native date field: the field stays the
// control a reader types in and the form submits, and this adds a calendar button and a calendar
// drawn in the site's own colors (navy for the chosen day, as every menu and segmented control has
// it), in place of the browser's own calendar, which draws in its own blue and ignores the theme.
//
// Before the page hydrates, with scripts off, and in a browser that cannot hide its own calendar
// button (Firefox), the native field is left as it is. A pick sets the field's value and fires its
// input and change events, as the browser's own calendar does, so the filter that owns the field
// applies it exactly as it applies a typed or natively picked date.
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useHydrated } from "@/components/MenuSelect";
import { useHoverGlide } from "@/lib/glide";
import { useExitRef } from "@/lib/menuExit";
import { addMonths, dayLabel, isDay, keyMove, monthGrid, monthLabel, monthOf, today } from "@/lib/calendar";

const WEEKDAYS: [string, string][] = [
  ["S", "Sunday"],
  ["M", "Monday"],
  ["T", "Tuesday"],
  ["W", "Wednesday"],
  ["T", "Thursday"],
  ["F", "Friday"],
  ["S", "Saturday"],
];

/** Set a date field's value the way the browser's own picker does, so React's onChange runs. */
function setField(input: HTMLInputElement, value: string): void {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

/** Whether this browser lets a page hide a date field's own calendar button. */
function canReplace(): boolean {
  return typeof CSS !== "undefined" && CSS.supports("selector(::-webkit-calendar-picker-indicator)");
}

export function DatePick({ label, children }: { label: string; children: ReactNode }) {
  const hydrated = useHydrated();
  const on = hydrated && canReplace();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState("");
  const [chosen, setChosen] = useState("");
  const root = useRef<HTMLSpanElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const popRef = useExitRef(pop);
  const grid = useRef<HTMLTableElement>(null);
  // One highlight slides from day to day (K-1031).
  useHoverGlide(root, "td button", ".date-pop table");
  // Focus follows the active day only when the keys or the opening moved it, not a month button.
  const focusDay = useRef(false);
  const id = useId();
  const field = () => root.current?.querySelector<HTMLInputElement>("input") ?? null;

  function show() {
    const v = field()?.value ?? "";
    const day = isDay(v) ? v : "";
    setChosen(day);
    setActive(day || today());
    focusDay.current = true;
    setOpen(true);
  }

  function close(refocus: boolean) {
    setOpen(false);
    if (refocus) trigger.current?.focus({ preventScroll: true });
  }

  function pick(value: string) {
    const input = field();
    if (input && input.value !== value) setField(input, value);
    close(true);
  }

  // Close on a press outside, or when focus leaves the picker.
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) close(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);

  // Open below the field, or above it when only there is room; end at the field's right edge when
  // the calendar would run off the right of the window. Before paint, so it never jumps.
  useLayoutEffect(() => {
    const el = pop.current;
    if (!open || !el || !root.current) return;
    const rect = root.current.getBoundingClientRect();
    const below = window.innerHeight - rect.bottom;
    if (el.offsetHeight + 16 > below && rect.top > below) el.dataset.up = "";
    else delete el.dataset.up;
    if (rect.left + el.offsetWidth > document.documentElement.clientWidth - 8) el.dataset.end = "";
    else delete el.dataset.end;
  }, [open]);

  useEffect(() => {
    if (!open || !focusDay.current) return;
    focusDay.current = false;
    grid.current?.querySelector<HTMLButtonElement>(`button[data-day="${active}"]`)?.focus({ preventScroll: true });
  }, [open, active]);

  const onGridKey = (e: React.KeyboardEvent) => {
    const next = keyMove(active, e.key);
    if (!next) return;
    e.preventDefault();
    focusDay.current = true;
    setActive(next);
  };

  const now = today();
  return (
    <span
      ref={root}
      className={on ? "date-pick on" : "date-pick"}
      onKeyDown={(e) => {
        if (open && e.key === "Escape") {
          e.preventDefault();
          close(true);
        }
      }}
      onBlur={(e) => {
        if (open && !root.current?.contains(e.relatedTarget as Node | null) && e.relatedTarget) close(false);
      }}
    >
      {children}
      {on ? (
        <button
          ref={trigger}
          type="button"
          className="date-pick-btn"
          aria-label={`${label}: choose a date`}
          aria-haspopup="dialog"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          onClick={() => (open ? close(false) : show())}
        >
          <svg
            width="16"
            height="16"
            viewBox="0 0 16 16"
            aria-hidden="true"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
          >
            <rect x="2" y="3" width="12" height="11" rx="2" />
            <path d="M2 6.5h12M5.5 1.5v3M10.5 1.5v3" strokeLinecap="round" />
          </svg>
        </button>
      ) : null}
      {on && open ? (
        <div ref={popRef} id={id} role="dialog" aria-label={label} className="date-pop">
          <div className="date-pop-head">
            <strong aria-live="polite">{monthLabel(active)}</strong>
            <span>
              <button
                type="button"
                className="date-pop-nav"
                aria-label="Previous month"
                onClick={() => setActive(addMonths(active, -1))}
              >
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 16 16"
                  aria-hidden="true"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.75"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M10 3.5 5.5 8l4.5 4.5" />
                </svg>
              </button>
              <button
                type="button"
                className="date-pop-nav"
                aria-label="Next month"
                onClick={() => setActive(addMonths(active, 1))}
              >
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 16 16"
                  aria-hidden="true"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.75"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M6 3.5 10.5 8 6 12.5" />
                </svg>
              </button>
            </span>
          </div>
          <table ref={grid} role="grid" aria-label={monthLabel(active)} onKeyDown={onGridKey}>
            <thead>
              <tr>
                {WEEKDAYS.map(([short, long]) => (
                  <th key={long} scope="col" abbr={long}>
                    {short}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Array.from({ length: 6 }, (_, w) => (
                <tr key={w}>
                  {monthGrid(monthOf(active))
                    .slice(w * 7, w * 7 + 7)
                    .map((d) => (
                      <td key={d.iso}>
                        <button
                          type="button"
                          data-day={d.iso}
                          className={d.inMonth ? undefined : "out"}
                          tabIndex={d.iso === active ? 0 : -1}
                          aria-label={dayLabel(d.iso)}
                          aria-pressed={d.iso === chosen}
                          aria-current={d.iso === now ? "date" : undefined}
                          onClick={() => pick(d.iso)}
                        >
                          {d.day}
                        </button>
                      </td>
                    ))}
                </tr>
              ))}
            </tbody>
          </table>
          <div className="date-pop-foot">
            <button type="button" className="btn link" onClick={() => pick("")} disabled={!chosen}>
              Clear
            </button>
            <button type="button" className="btn link" onClick={() => pick(now)}>
              Today
            </button>
          </div>
        </div>
      ) : null}
    </span>
  );
}
