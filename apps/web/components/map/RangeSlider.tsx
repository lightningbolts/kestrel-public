"use client";
// The maps' time slider (K-475, decision 0527): daily-fidelity two-handle slider paired with
// Kestrel-themed typed date inputs + custom Kestrel calendar popovers (no browser-native date
// input, K-198). Defaults to the earliest start date of the latest session when available.
import { useEffect, useRef, useState } from "react";
import { formatDate } from "@/lib/format";
import { useHoverGlide } from "@/lib/glide";
import { useExitRef } from "@/lib/menuExit";
import { parseDay } from "@/lib/bill-filters";
import {
  addCalendarDays,
  diffCalendarDays,
  spanEnd,
  spanFromDay,
  spanFromDays,
  spanToDay,
  type Span,
  type WeekSeries,
} from "@/lib/map/range";

export const RANGE_COPY = { from: "From", to: "To", label: "Time range" } as const;

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];

function ymOf(day: string): { y: number; m: number } {
  const [y, m] = day.split("-").map(Number);
  return { y: y || 2026, m: (m || 1) - 1 };
}

function isoDay(y: number, m: number, d: number): string {
  return `${String(y).padStart(4, "0")}-${String(m + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

function displayDay(day: string) {
  return day.replace(/^(\d{4})-(\d\d)-(\d\d)$/, "$2/$3/$1");
}

function typedDay(raw: string) {
  return parseDay(raw.trim().replace(/^(\d\d)\/(\d\d)\/(\d{4})$/, "$3-$1-$2"));
}

function KestrelDateField({
  label,
  value,
  min,
  max,
  disabled,
  align,
  onSelect,
}: {
  label: string;
  value: string;
  min: string;
  max: string;
  disabled: boolean;
  align: "from" | "to";
  onSelect: (day: string) => void;
}) {
  const [typed, setTyped] = useState(displayDay(value));
  const [open, setOpen] = useState(false);
  const [view, setView] = useState(() => ymOf(value || max || "2026-01-01"));
  const wrapRef = useRef<HTMLDivElement>(null);
  const cal = useRef<HTMLDivElement>(null);
  const calRef = useExitRef(cal);
  // One highlight slides from day to day, and the calendar fades as the menus do (K-1031).
  useHoverGlide(wrapRef, ".krange-cal-day:not(:disabled)", ".krange-cal-grid");

  useEffect(() => {
    setTyped(displayDay(value));
    if (value) setView(ymOf(value));
  }, [value]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const commit = (raw: string) => {
    const parsed = typedDay(raw);
    if (parsed) {
      const clamped = min && parsed < min ? min : max && parsed > max ? max : parsed;
      onSelect(clamped);
      setTyped(displayDay(clamped));
    } else {
      setTyped(displayDay(value));
    }
  };

  const firstDow = new Date(Date.UTC(view.y, view.m, 1)).getUTCDay();
  const daysInMonth = new Date(Date.UTC(view.y, view.m + 1, 0)).getUTCDate();
  const cells: (number | null)[] = [
    ...Array<null>(firstDow).fill(null),
    ...Array.from({ length: daysInMonth }, (_, i) => i + 1),
  ];

  const stepMonth = (delta: number) => {
    const dt = new Date(Date.UTC(view.y, view.m + delta, 1));
    setView({ y: dt.getUTCFullYear(), m: dt.getUTCMonth() });
  };

  return (
    <div ref={wrapRef} className="krange-end" data-end={align}>
      <span className="krange-lbl">{label}</span>
      <span className="krange-field">
        <input
          type="text"
          inputMode="text"
          autoComplete="off"
          placeholder="mm/dd/yyyy"
          className="krange-date"
          aria-label={`${label} date`}
          value={typed}
          disabled={disabled}
          onChange={(e) => {
            const v = e.currentTarget.value;
            setTyped(v);
            const parsed = typedDay(v);
            if (parsed) onSelect(parsed);
          }}
          onBlur={(e) => commit(e.currentTarget.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              commit(e.currentTarget.value);
            }
          }}
        />
        <button
          type="button"
          className="krange-cal-btn"
          aria-label={`Choose ${label.toLowerCase()} date`}
          aria-expanded={open}
          disabled={disabled}
          onClick={() => setOpen((o) => !o)}
        >
          <svg aria-hidden="true" viewBox="0 0 16 16" width="14" height="14">
            <rect x="2" y="3" width="12" height="11" rx="2" fill="none" stroke="currentColor" strokeWidth="1.4" />
            <path d="M2 6.5h12M5.5 1.8v2.4M10.5 1.8v2.4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
          </svg>
        </button>
      </span>
      <output className="sr-only">{value ? formatDate(value) : ""}</output>
      {open && !disabled ? (
        <div ref={calRef} className="krange-cal" role="dialog" aria-label={`${label} calendar`}>
          <div className="krange-cal-head">
            <button type="button" className="krange-cal-nav" aria-label="Previous month" onClick={() => stepMonth(-1)}>
              ‹
            </button>
            <span className="krange-cal-title">
              {MONTHS[view.m]} {view.y}
            </span>
            <button type="button" className="krange-cal-nav" aria-label="Next month" onClick={() => stepMonth(1)}>
              ›
            </button>
          </div>
          <div className="krange-cal-grid">
            {WEEKDAYS.map((w) => (
              <span key={w} className="krange-cal-wk">
                {w}
              </span>
            ))}
            {cells.map((d, idx) => {
              if (d === null) return <span key={`e-${idx}`} />;
              const day = isoDay(view.y, view.m, d);
              const outOfRange = Boolean((min && day < min) || (max && day > max));
              const active = day === value;
              return (
                <button
                  key={day}
                  type="button"
                  className={active ? "krange-cal-day active" : "krange-cal-day"}
                  disabled={outOfRange}
                  aria-pressed={active}
                  onClick={() => {
                    onSelect(day);
                    setOpen(false);
                  }}
                >
                  {d}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}
    </div>
  );
}

export function RangeSlider({
  series,
  span,
  onChange,
  disabled = false,
}: {
  /** The series to choose from; null while loading, which shows the track without dates. */
  series: Pick<WeekSeries, "first" | "weeks" | "computedAt" | "sessionStart"> | null;
  span: Span | null;
  onChange: (span: Span) => void;
  disabled?: boolean;
}) {
  const off = disabled || !series;
  const minDay = series?.first ?? "";
  const maxDay = series ? spanEnd(series, Math.max(0, series.weeks - 1)) : "";
  const totalDays = series ? Math.max(0, diffCalendarDays(minDay, maxDay)) : 0;

  const defaultFrom =
    series?.sessionStart && series.sessionStart >= minDay && series.sessionStart <= maxDay
      ? series.sessionStart
      : minDay;
  const fromDay = series ? (span ? spanFromDay(series, span) : defaultFrom) : "";
  const toDay = series ? (span ? spanToDay(series, span) : maxDay) : "";

  const lo = series ? Math.max(0, Math.min(totalDays, diffCalendarDays(minDay, fromDay))) : 0;
  const hi = series ? Math.max(lo, Math.min(totalDays, diffCalendarDays(minDay, toDay))) : totalDays;
  const pct = (d: number) => (totalDays === 0 ? 0 : (100 * d) / totalDays);

  const emitDays = (nextFrom: string, nextTo: string) => {
    if (!series) return;
    const clampedFrom = nextFrom < minDay ? minDay : nextFrom > maxDay ? maxDay : nextFrom;
    const clampedTo = nextTo < minDay ? minDay : nextTo > maxDay ? maxDay : nextTo;
    const orderedFrom = clampedFrom <= clampedTo ? clampedFrom : clampedTo;
    const orderedTo = clampedFrom <= clampedTo ? clampedTo : clampedFrom;
    if (orderedFrom !== fromDay || orderedTo !== toDay || !span) {
      onChange(spanFromDays(series, orderedFrom, orderedTo));
    }
  };

  const move = (which: "from" | "to", dayIdx: number) => {
    if (!series) return;
    const clamped = Math.max(0, Math.min(totalDays, dayIdx));
    const nextLo = which === "from" ? Math.min(clamped, hi) : lo;
    const nextHi = which === "to" ? Math.max(clamped, lo) : hi;
    emitDays(addCalendarDays(minDay, nextLo), addCalendarDays(minDay, nextHi));
  };

  return (
    <div className="krange" role="group" aria-label={RANGE_COPY.label} data-off={off ? "" : undefined}>
      <KestrelDateField
        label={RANGE_COPY.from}
        value={fromDay}
        min={minDay}
        max={toDay || maxDay}
        disabled={off}
        align="from"
        onSelect={(d) => emitDays(d, toDay)}
      />
      <span className="krange-track" style={{ ["--lo" as string]: `${pct(lo)}%`, ["--hi" as string]: `${pct(hi)}%` }}>
        <span className="krange-fill" aria-hidden="true" />
        <input
          type="range"
          name="from"
          aria-label={RANGE_COPY.from}
          min={0}
          max={totalDays}
          step={1}
          value={lo}
          disabled={off}
          aria-valuetext={fromDay ? formatDate(fromDay) : undefined}
          onInput={(e) => move("from", Number(e.currentTarget.value))}
          onChange={(e) => move("from", Number(e.currentTarget.value))}
        />
        <input
          type="range"
          name="to"
          aria-label={RANGE_COPY.to}
          min={0}
          max={totalDays}
          step={1}
          value={hi}
          disabled={off}
          aria-valuetext={toDay ? formatDate(toDay) : undefined}
          onInput={(e) => move("to", Number(e.currentTarget.value))}
          onChange={(e) => move("to", Number(e.currentTarget.value))}
        />
      </span>
      <KestrelDateField
        label={RANGE_COPY.to}
        value={toDay}
        min={fromDay || minDay}
        max={maxDay}
        disabled={off}
        align="to"
        onSelect={(d) => emitDays(fromDay, d)}
      />
    </div>
  );
}
