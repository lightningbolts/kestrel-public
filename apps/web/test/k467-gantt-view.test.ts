// K-467 (decision 0520): the folder Gantt pans and zooms like a professional timeline. These are the
// pure rules behind it (lib/ganttView.ts): zoom around a point, pan past both ends with the data
// never lost, Fit, Today, the named scales, axis ticks that never overlap, inertia, and the saved view.
import { describe, expect, it } from "vitest";
import {
  EDGE_KEEP,
  FUTURE_DAYS,
  MAX_PPD,
  SCALE_DAYS,
  clampView,
  contextLabel,
  currentScale,
  dayOf,
  decay,
  fitView,
  isoOf,
  labelWidth,
  LABEL_GAP,
  panBy,
  parseSaved,
  ppdLimits,
  scaleView,
  ticksFor,
  todayView,
  zoomAt,
  type Bounds,
} from "@/lib/ganttView";

const W = 800;
// A two-year session: January 2025 to December 2026, today in late 2026.
const b: Bounds = { lo: dayOf("2025-01-13"), hi: dayOf("2026-12-01"), today: dayOf("2026-11-20") };
const span = (v: { ppd: number }) => W / v.ppd;

describe("days", () => {
  it("round-trips ISO dates", () => {
    expect(dayOf("1970-01-01")).toBe(0);
    expect(isoOf(dayOf("2026-02-28"))).toBe("2026-02-28");
    expect(dayOf("2024-03-01") - dayOf("2024-02-28")).toBe(2);
  });
});

describe("fit", () => {
  it("shows the whole range with a little room at each end", () => {
    const v = fitView(b, W);
    expect(v.start).toBeLessThan(b.lo);
    expect(v.start + span(v)).toBeGreaterThan(b.hi);
    // The room is small: the data takes over 90% of the width.
    expect((b.hi - b.lo) / span(v)).toBeGreaterThan(0.9);
  });

  it("gives a range of one day at least two weeks", () => {
    const one = { lo: 20000, hi: 20000, today: 20000 };
    expect(span(fitView(one, W))).toBeGreaterThanOrEqual(14);
  });
});

describe("zoom around a point", () => {
  it("keeps the day under the pointer in place", () => {
    const v = fitView(b, W);
    for (const x of [0, 137, 400, 799]) {
      const before = v.start + x / v.ppd;
      const z = zoomAt(v, 2.5, x, b, W);
      expect(z.ppd).toBeCloseTo(v.ppd * 2.5);
      expect(z.start + x / z.ppd).toBeCloseTo(before, 6);
    }
  });

  it("zooms back out to where it was", () => {
    const v = fitView(b, W);
    const back = zoomAt(zoomAt(v, 3, 250, b, W), 1 / 3, 250, b, W);
    expect(back.ppd).toBeCloseTo(v.ppd);
    expect(back.start).toBeCloseTo(v.start);
  });

  it("stops at a day 96 px wide and at four years or twice the data", () => {
    const v = fitView(b, W);
    expect(zoomAt(v, 1e6, 400, b, W).ppd).toBe(MAX_PPD);
    expect(span(zoomAt(v, 1e-6, 400, b, W))).toBeCloseTo(1461);
    const long = { lo: 0, hi: 3000, today: 2990 };
    expect(W / ppdLimits(long, W).min).toBe(6000);
  });
});

describe("pan past both ends", () => {
  const v = scaleView(fitView(b, W), "month", b, W);

  it("goes before the first day and after the last, with padding", () => {
    const left = panBy(v, 1e7, b, W);
    expect(left.start).toBeLessThan(b.lo);
    // The first day stops 90% of the way across: a tenth of the view still shows data.
    expect((b.lo - left.start) / span(left)).toBeCloseTo(1 - EDGE_KEEP);
    const right = panBy(v, -1e7, b, W);
    expect(right.start + span(right)).toBeGreaterThan(b.hi);
  });

  it("reaches half a year past today when the data ends sooner", () => {
    const right = panBy(v, -1e7, b, W);
    expect(right.start + span(right)).toBeCloseTo(b.today + FUTURE_DAYS);
    expect(right.start).toBeGreaterThan(b.hi);
  });

  it("moves the content with the pointer", () => {
    const p = panBy(v, 80, b, W);
    expect((v.start - p.start) * v.ppd).toBeCloseTo(80);
  });

  it("keeps the data in view at the widest zoom, however far it is pushed", () => {
    for (const start of [-1e6, 0, b.lo, 1e6]) {
      const wide = clampView({ start, ppd: ppdLimits(b, W).min }, b, W);
      expect(wide.start).toBeLessThan(b.hi);
      expect(wide.start + span(wide)).toBeGreaterThan(b.lo);
    }
  });
});

describe("scales and Today", () => {
  it("shows the named number of days, keeping the middle", () => {
    const v = fitView(b, W);
    const mid = v.start + span(v) / 2;
    const m = scaleView(v, "month", b, W);
    expect(span(m)).toBeCloseTo(SCALE_DAYS.month);
    expect(m.start + span(m) / 2).toBeCloseTo(mid);
    expect(currentScale(m, W)).toBe("month");
    expect(currentScale(scaleView(v, "week", b, W), W)).toBe("week");
    expect(currentScale(zoomAt(m, 1.5, 0, b, W), W)).toBeNull();
  });

  it("puts today two thirds of the way across", () => {
    const t = todayView(scaleView(fitView(b, W), "month", b, W), b, W);
    expect((b.today - t.start) * t.ppd).toBeCloseTo((2 / 3) * W);
  });
});

describe("axis ticks", () => {
  const pairsFit = (ticks: { day: number; label: string }[], ppd: number) =>
    ticks.every((t, i) => i === ticks.length - 1 || (ticks[i + 1]!.day - t.day) * ppd >= labelWidth(t.label) + LABEL_GAP);

  it("steps from days to weeks, months, quarters, and years as the view widens", () => {
    const at = (days: number) => ticksFor(b.lo, b.lo + days, W / days);
    expect(at(10).unit).toBe("day");
    expect(at(SCALE_DAYS.week).unit).toBe("week");
    expect(at(SCALE_DAYS.month)).toMatchObject({ unit: "week" });
    const quarter = at(SCALE_DAYS.quarter);
    expect(quarter.unit).toBe("month");
    const year = at(SCALE_DAYS.year);
    expect(year.unit).toBe("month");
    expect(year.step).toBeGreaterThanOrEqual(3);
    expect(at(20 * 365).unit).toBe("year");
  });

  it("never lets a label run into the next at any zoom", () => {
    for (let ppd = 0.05; ppd <= MAX_PPD; ppd *= 1.37) {
      const from = b.lo;
      const r = ticksFor(from, from + W / ppd, ppd);
      expect(r.ticks.length, `ppd ${ppd}`).toBeGreaterThan(0);
      expect(pairsFit(r.ticks, ppd), `ppd ${ppd} ${r.unit}`).toBe(true);
    }
  });

  it("labels days by number, weeks on Mondays, January with its year", () => {
    const d = ticksFor(dayOf("2026-02-26"), dayOf("2026-03-03"), 80);
    expect(d.ticks.map((t) => t.label)).toEqual(["26", "27", "28", "Mar 1", "2", "3"]);
    const w = ticksFor(dayOf("2026-03-01"), dayOf("2026-03-31"), 12);
    expect(w.unit).toBe("week");
    // Every week tick is a Monday.
    expect(w.ticks.every((t) => new Date(t.day * 86_400_000).getUTCDay() === 1)).toBe(true);
    expect(w.ticks[0]!.label).toBe("Mar 2");
    const m = ticksFor(dayOf("2025-11-01"), dayOf("2026-03-01"), 3);
    expect(m.unit).toBe("month");
    expect(m.ticks.map((t) => t.label)).toEqual(["Nov", "Dec", "Jan", "Feb", "Mar"]);
    // January carries the year on its own line (W11).
    expect(m.ticks.find((t) => t.label === "Jan")?.year).toBe("2026");
  });

  it("aligns quarter ticks to January, April, July, and October", () => {
    const q = ticksFor(dayOf("2025-02-01"), dayOf("2026-02-01"), 1.2);
    expect(q.unit).toBe("month");
    expect(q.step).toBe(3);
    expect(q.ticks.map((t) => isoOf(t.day).slice(5, 7))).toEqual(["04", "07", "10", "01"]);
  });

  it("names the larger period at the left edge", () => {
    expect(contextLabel("day", dayOf("2026-03-14"))).toBe("March 2026");
    expect(contextLabel("month", dayOf("2026-03-14"))).toBe("2026");
    expect(contextLabel("year", dayOf("2026-03-14"))).toBe("");
  });
});

describe("inertia", () => {
  it("slows a flick and stops it", () => {
    let v = 2;
    let frames = 0;
    while (v !== 0 && frames < 1000) {
      const next = decay(v, 16.67);
      expect(Math.abs(next)).toBeLessThan(Math.abs(v));
      v = next;
      frames++;
    }
    expect(v).toBe(0);
    expect(frames).toBeLessThan(120);
  });
});

describe("saved view", () => {
  it("reads back what the chart wrote and refuses anything else", () => {
    expect(parseSaved(JSON.stringify({ start: 20100.5, ppd: 3, fit: false, top: 120 }))).toEqual({ start: 20100.5, ppd: 3, fit: false, top: 120 });
    expect(parseSaved(JSON.stringify({ start: 1, ppd: 2, fit: true }))).toEqual({ start: 1, ppd: 2, fit: true, top: 0 });
    expect(parseSaved(null)).toBeNull();
    expect(parseSaved("{")).toBeNull();
    expect(parseSaved(JSON.stringify({ start: 1, ppd: 0, fit: true }))).toBeNull();
    expect(parseSaved(JSON.stringify({ start: "1", ppd: 2, fit: true }))).toBeNull();
  });
});
