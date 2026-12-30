"use client";
// The folder Gantt's pan and zoom (K-467, decision 0520), to the standard of a professional
// timeline. The server lays out every bar, hearing, vote, and cutoff as a percentage of one "world"
// that spans the data's first to last day (components/FolderTimeline.tsx). This component only
// moves and stretches that world: a pan is one transform on two elements (the axis and the plot),
// and a zoom sets their width, so nothing re-renders while the reader drags. The axis ticks are
// the one part drawn here, and they re-render only when their unit changes (days, weeks, months,
// quarters, years) or the view leaves the stretch of ticks already drawn.
//
// - Ctrl or Cmd with the wheel, a trackpad pinch, or two fingers zoom around the pointer. A plain
//   vertical wheel scrolls the rows; a sideways wheel or Shift with the wheel pans time.
// - Dragging the chart pans it, with inertia unless the reader asks for reduced motion.
// - Arrow keys pan, + and - zoom, T goes to today, F fits the whole range.
// - The view may run past both ends of the data, never so far that the data leaves the chart.
// - The view and the row scroll are kept per list for the session, and a live refresh (K-438)
//   keeps them, since it re-renders this component in place.
// Without scripts the chart shows the whole range, as the server drew it, and the controls stay hidden.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import {
  SCALES,
  SCALE_LABELS,
  clampView,
  contextLabel,
  currentScale,
  dayOf,
  decay,
  fitView,
  labelWidth,
  panBy,
  parseSaved,
  scaleView,
  ticksFor,
  todayView,
  unitFor,
  zoomAt,
  type Bounds,
  type Scale,
  type TickUnit,
  type View,
} from "@/lib/ganttView";
import { SegThumb } from "./SegThumb";
import { glideOff, glideToBox } from "@/lib/glide";

export type GanttCut = { on: string; label: string; title: string };

/** The width the server assumes for the first paint's ticks; the browser measures the real one. */
const NOMINAL_WIDTH = 720;
/** A click that moves less than this is a click, not a drag. */
const DRAG_SLOP = 4;
const BUTTON_ZOOM = 1.6;
const KEY_PAN = 0.15;
/** The fastest a flick carries on, in pixels per ms. */
const MAX_FLICK = 2.5;

type TickSet = { unit: TickUnit; step: number; from: number; to: number; ticks: { day: number; label: string; year?: string }[] };

function tickSet(v: View, width: number): TickSet {
  const span = width / v.ppd;
  // One view's width either side, so a pan redraws nothing until it goes that far.
  const from = v.start - span;
  const to = v.start + 2 * span;
  return { ...ticksFor(from, to, v.ppd), from, to };
}

function reducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

export function GanttView({
  label,
  lo: loIso,
  hi: hiIso,
  today: todayIso,
  todayTitle,
  cuts,
  labels,
  lanes,
}: {
  label: string;
  lo: string;
  hi: string;
  today: string;
  todayTitle: string;
  cuts: GanttCut[];
  labels: ReactNode;
  lanes: ReactNode;
}) {
  const lo = dayOf(loIso);
  const hi = Math.max(dayOf(hiIso), lo + 1);
  const today = dayOf(todayIso);
  const bounds = useMemo<Bounds>(() => ({ lo, hi, today }), [lo, hi, today]);
  const pct = (d: number) => `${(((d - lo) / (hi - lo)) * 100).toFixed(4)}%`;

  // The first paint (server and hydration) shows the whole range at a nominal width.
  const first = useMemo(() => fitView(bounds, NOMINAL_WIDTH), [bounds]);
  const [ticks, setTicks] = useState<TickSet>(() => tickSet(first, NOMINAL_WIDTH));
  const [scale, setScale] = useState<Scale | null>(null);
  const [ready, setReady] = useState(false);

  const scrollRef = useRef<HTMLDivElement>(null);
  const axisRef = useRef<HTMLDivElement>(null);
  const axisWorld = useRef<HTMLDivElement>(null);
  const plotRef = useRef<HTMLDivElement>(null);
  const plotWorld = useRef<HTMLDivElement>(null);
  const labelsRef = useRef<HTMLDivElement>(null);
  const ctxRef = useRef<HTMLSpanElement>(null);
  const todayFlag = useRef<HTMLSpanElement>(null);
  const hlRef = useRef<HTMLDivElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);

  // The live view, outside React state so a drag never re-renders.
  const st = useRef({ view: first, width: NOMINAL_WIDTH, fit: true, bounds, ticks, anim: 0, saveTimer: 0 });
  st.current.bounds = bounds;
  st.current.ticks = ticks;

  const storageKey = () => `kestrel:gantt:${window.location.pathname}`;

  const save = useCallback(() => {
    const s = st.current;
    window.clearTimeout(s.saveTimer);
    s.saveTimer = window.setTimeout(() => {
      try {
        const top = scrollRef.current?.scrollTop ?? 0;
        sessionStorage.setItem(storageKey(), JSON.stringify({ start: s.view.start, ppd: s.view.ppd, fit: s.fit, top }));
      } catch {
        // Storage full or blocked: the view simply is not remembered.
      }
    }, 200);
  }, []);

  /** Draw a view: two transforms and two widths, the context label, and the Today tab's side. */
  const apply = useCallback(
    (v: View) => {
      const s = st.current;
      s.view = v;
      const { lo: l, hi: h, today: t } = s.bounds;
      const width = `${((h - l) * v.ppd).toFixed(2)}px`;
      const shift = `translate3d(${((l - v.start) * v.ppd).toFixed(2)}px,0,0)`;
      for (const el of [axisWorld.current, plotWorld.current]) {
        if (!el) continue;
        el.style.width = width;
        el.style.transform = shift;
      }
      const span = s.width / v.ppd;
      const want = unitFor(v.ppd);
      const have = s.ticks;
      if (want.unit !== have.unit || want.step !== have.step || v.start < have.from || v.start + span > have.to) {
        const next = tickSet(v, s.width);
        s.ticks = next;
        setTicks(next);
      }
      if (ctxRef.current) {
        const text = contextLabel(s.ticks.unit, v.start);
        if (ctxRef.current.textContent !== text) ctxRef.current.textContent = text;
      }
      // Near the right edge, the word sits before the line instead of after it.
      todayFlag.current?.classList.toggle("end", (t - v.start) * v.ppd > s.width - 64);
      setScale(currentScale(v, s.width));
      save();
    },
    [save],
  );

  const stopAnim = () => {
    cancelAnimationFrame(st.current.anim);
    st.current.anim = 0;
  };

  /** Move to a view, gliding over 220 ms unless the reader asks for reduced motion. */
  const glide = useCallback(
    (to: View) => {
      stopAnim();
      const from = st.current.view;
      // A hidden page draws no frames, so it goes straight there.
      if (reducedMotion() || document.visibilityState === "hidden") return apply(to);
      const t0 = performance.now();
      const step = (now: number) => {
        const k = Math.min(1, (now - t0) / 220);
        const e = 1 - Math.pow(1 - k, 3);
        // Zoom moves evenly in scale, not in pixels, so it reads as one steady motion.
        const ppd = Math.exp(Math.log(from.ppd) + (Math.log(to.ppd) - Math.log(from.ppd)) * e);
        apply({ start: from.start + (to.start - from.start) * e, ppd });
        st.current.anim = k < 1 ? requestAnimationFrame(step) : 0;
      };
      st.current.anim = requestAnimationFrame(step);
    },
    [apply],
  );

  // Measure, restore the saved view and row scroll, and follow the chart's width.
  useLayoutEffect(() => {
    const axis = axisRef.current;
    if (!axis) return;
    const s = st.current;
    s.width = axis.clientWidth || NOMINAL_WIDTH;
    const saved = parseSaved((() => {
      try {
        return sessionStorage.getItem(storageKey());
      } catch {
        return null;
      }
    })());
    if (saved && !saved.fit) {
      s.fit = false;
      apply(clampView(saved, s.bounds, s.width));
    } else apply(fitView(s.bounds, s.width));
    if (saved?.top && scrollRef.current) scrollRef.current.scrollTop = saved.top;
    setReady(true);
    const ro = new ResizeObserver(() => {
      const w = axis.clientWidth;
      if (!w || w === s.width) return;
      s.width = w;
      apply(s.fit ? fitView(s.bounds, w) : clampView(s.view, s.bounds, w));
    });
    ro.observe(axis);
    return () => {
      ro.disconnect();
      stopAnim();
    };
    // Mount only; new data is handled below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // New data from a live refresh: keep the reader's view, only refit if they were at Fit.
  const mounted = useRef(false);
  useLayoutEffect(() => {
    if (!mounted.current) {
      mounted.current = true;
      return;
    }
    const s = st.current;
    apply(s.fit ? fitView(bounds, s.width) : clampView(s.view, bounds, s.width));
  }, [bounds, apply]);

  // ---- Input ----

  useEffect(() => {
    const box = scrollRef.current;
    const plot = plotRef.current;
    const axis = axisRef.current;
    if (!box || !plot || !axis) return;
    const s = st.current;
    const leftOf = () => axis.getBoundingClientRect().left;
    const touched = () => {
      stopAnim();
      s.fit = false;
    };

    const onWheel = (e: WheelEvent) => {
      const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? s.width : 1;
      const dx = e.deltaX * unit;
      const dy = e.deltaY * unit;
      if (e.ctrlKey || e.metaKey) {
        // A trackpad pinch arrives as a wheel with Ctrl held, in small steps; a mouse wheel in large ones.
        e.preventDefault();
        touched();
        const x = Math.max(0, e.clientX - leftOf());
        const factor = Math.exp(-Math.max(-50, Math.min(50, dy)) * 0.008);
        apply(zoomAt(s.view, factor, x, s.bounds, s.width));
      } else if (e.shiftKey || Math.abs(dx) > Math.abs(dy)) {
        e.preventDefault();
        touched();
        apply(panBy(s.view, -(dx || dy), s.bounds, s.width));
      }
      // Otherwise the box scrolls its rows as usual.
    };

    // Safari's trackpad pinch.
    let gestureScale = 1;
    const onGestureStart = (e: Event) => {
      e.preventDefault();
      gestureScale = 1;
    };
    const onGestureChange = (e: Event) => {
      e.preventDefault();
      const g = e as Event & { scale: number; clientX: number };
      touched();
      apply(zoomAt(s.view, g.scale / gestureScale, Math.max(0, g.clientX - leftOf()), s.bounds, s.width));
      gestureScale = g.scale;
    };

    // Drag to pan, two fingers to pinch, with a flick carrying on after release.
    const pointers = new Map<number, { x: number; y: number }>();
    let drag: { x0: number; v0: View; moved: boolean; samples: { t: number; x: number }[]; target: Element | null } | null = null;
    let pinch: { dist: number; mid: number } | null = null;
    const pinchOf = () => {
      const [a, b] = [...pointers.values()];
      return { dist: Math.hypot(a!.x - b!.x, a!.y - b!.y) || 1, mid: (a!.x + b!.x) / 2 };
    };

    const onDown = (e: PointerEvent) => {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      stopAnim();
      if (pointers.size === 2) {
        drag = null;
        pinch = pinchOf();
        return;
      }
      if (pointers.size > 2) return;
      drag = { x0: e.clientX, v0: s.view, moved: false, samples: [{ t: e.timeStamp, x: e.clientX }], target: e.target as Element };
    };

    const onMove = (e: PointerEvent) => {
      if (pointers.has(e.pointerId)) pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pinch && pointers.size === 2) {
        const now = pinchOf();
        touched();
        const left = leftOf();
        const v = zoomAt(s.view, now.dist / pinch.dist, now.mid - left, s.bounds, s.width);
        apply(panBy(v, now.mid - pinch.mid, s.bounds, s.width));
        pinch = now;
        return;
      }
      if (drag && pointers.has(e.pointerId)) {
        const dx = e.clientX - drag.x0;
        if (!drag.moved && Math.abs(dx) < DRAG_SLOP) return;
        if (!drag.moved) {
          drag.moved = true;
          touched();
          hideTip();
          box.classList.add("dragging");
          try {
            (e.currentTarget as Element).setPointerCapture(e.pointerId);
          } catch {
            // The pointer is already gone.
          }
        }
        drag.samples.push({ t: e.timeStamp, x: e.clientX });
        if (drag.samples.length > 6) drag.samples.shift();
        apply(panBy(drag.v0, dx, s.bounds, s.width));
        return;
      }
      if (e.pointerType === "mouse") hover(e);
    };

    const onUp = (e: PointerEvent) => {
      pointers.delete(e.pointerId);
      if (pinch) {
        if (pointers.size < 2) pinch = null;
        return;
      }
      const d = drag;
      drag = null;
      box.classList.remove("dragging");
      if (!d) return;
      if (!d.moved) {
        // A click on a bar or mark opens its bill, as the bill number does.
        const mark = d.target?.closest?.(".gantt-lane [data-tip], .gantt-lane [title]");
        const lane = mark?.closest<HTMLElement>(".gantt-lane");
        if (lane) openRow(Number(lane.dataset.row));
        return;
      }
      if (e.type === "pointercancel" || reducedMotion()) return;
      // The speed over the last 80 ms carries on and slows to a stop.
      const recent = d.samples.filter((p) => e.timeStamp - p.t <= 80);
      if (recent.length < 2) return;
      const a = recent[0]!;
      const b = recent[recent.length - 1]!;
      // Capped, so a very fast flick glides a few screens at most.
      let vx = Math.max(-MAX_FLICK, Math.min(MAX_FLICK, (b.x - a.x) / Math.max(1, b.t - a.t)));
      let last = performance.now();
      const step = (now: number) => {
        const dt = now - last;
        last = now;
        const before = s.view.start;
        apply(panBy(s.view, vx * dt, s.bounds, s.width));
        vx = s.view.start === before ? 0 : decay(vx, dt);
        s.anim = vx ? requestAnimationFrame(step) : 0;
      };
      s.anim = requestAnimationFrame(step);
    };

    // Hover: the row under the pointer is shaded, and a bar or mark says what it is.
    const body = labelsRef.current?.parentElement;
    const rowH = () => (labelsRef.current?.firstElementChild as HTMLElement | null)?.offsetHeight || 40;
    const hover = (e: PointerEvent) => {
      const hl = hlRef.current;
      if (body && hl) {
        const y = e.clientY - body.getBoundingClientRect().top;
        const h = rowH();
        const row = Math.floor(y / h);
        const count = labelsRef.current?.childElementCount ?? 0;
        // One shade slides from row to row, as in the folder tree and the menus (K-473).
        if (row >= 0 && row < count) glideToBox(hl, { x: 0, y: row * h, w: hl.clientWidth, h }, true);
        else glideOff(hl);
      }
      const el = (e.target as Element | null)?.closest?.("[data-tip], [title]");
      if (!el || !(plot.contains(el) || axis.contains(el))) return hideTip();
      // The server's title is the tip with scripts off; with scripts on it moves here, so the
      // browser's own tooltip never shows on top of this one.
      const title = el.getAttribute("title");
      if (title) {
        el.setAttribute("data-tip", title);
        el.removeAttribute("title");
      }
      const tip = tipRef.current;
      if (!tip) return;
      const lane = el.closest<HTMLElement>(".gantt-lane");
      const lines = [el.getAttribute("data-tip") ?? "", lane?.dataset.act ?? ""].filter(Boolean);
      if (tip.dataset.text !== lines.join("\n")) {
        tip.dataset.text = lines.join("\n");
        tip.replaceChildren(
          ...lines.map((line, i) => {
            const span = document.createElement("span");
            span.className = i ? "note" : "";
            span.textContent = line;
            return span;
          }),
        );
      }
      tip.hidden = false;
      const w = tip.offsetWidth;
      const x = Math.min(window.innerWidth - w - 8, e.clientX + 12);
      const y = e.clientY + 18 + tip.offsetHeight > window.innerHeight ? e.clientY - tip.offsetHeight - 12 : e.clientY + 18;
      tip.style.transform = `translate(${Math.max(8, x)}px, ${y}px)`;
    };
    const hideTip = () => {
      if (tipRef.current) tipRef.current.hidden = true;
    };
    const onLeave = () => {
      hideTip();
      if (hlRef.current) glideOff(hlRef.current);
    };

    const openRow = (row: number) => {
      const link = labelsRef.current?.children[row]?.querySelector<HTMLAnchorElement>("a[href]");
      link?.click();
    };

    const onScroll = () => {
      hideTip();
      save();
    };

    box.addEventListener("wheel", onWheel, { passive: false });
    box.addEventListener("gesturestart", onGestureStart);
    box.addEventListener("gesturechange", onGestureChange);
    for (const el of [plot, axis]) {
      el.addEventListener("pointerdown", onDown);
      el.addEventListener("pointermove", onMove);
      el.addEventListener("pointerup", onUp);
      el.addEventListener("pointercancel", onUp);
    }
    // The labels shade their row too.
    const onBoxMove = (e: PointerEvent) => {
      if (!drag && !pinch && e.pointerType === "mouse" && !plot.contains(e.target as Node) && !axis.contains(e.target as Node)) hover(e);
    };
    box.addEventListener("pointermove", onBoxMove);
    box.addEventListener("pointerleave", onLeave);
    box.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      box.removeEventListener("wheel", onWheel);
      box.removeEventListener("gesturestart", onGestureStart);
      box.removeEventListener("gesturechange", onGestureChange);
      for (const el of [plot, axis]) {
        el.removeEventListener("pointerdown", onDown);
        el.removeEventListener("pointermove", onMove);
        el.removeEventListener("pointerup", onUp);
        el.removeEventListener("pointercancel", onUp);
      }
      box.removeEventListener("pointermove", onBoxMove);
      box.removeEventListener("pointerleave", onLeave);
      box.removeEventListener("scroll", onScroll);
    };
  }, [apply, save]);

  // ---- Buttons and keys ----

  const zoomBy = (factor: number) => {
    const s = st.current;
    s.fit = false;
    glide(zoomAt(s.view, factor, s.width / 2, s.bounds, s.width));
  };
  const toScale = (sc: Scale) => {
    const s = st.current;
    s.fit = false;
    glide(scaleView(s.view, sc, s.bounds, s.width));
  };
  const toFit = () => {
    const s = st.current;
    s.fit = true;
    glide(fitView(s.bounds, s.width));
  };
  const toToday = () => {
    const s = st.current;
    s.fit = false;
    glide(todayView(s.view, s.bounds, s.width));
  };

  const onKey = (e: KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if ((e.target as HTMLElement).closest("a, button, input, select, textarea")) return;
    const s = st.current;
    const k = e.key;
    if (k === "ArrowLeft" || k === "ArrowRight") {
      e.preventDefault();
      s.fit = false;
      stopAnim();
      apply(panBy(s.view, (k === "ArrowLeft" ? 1 : -1) * s.width * KEY_PAN * (e.shiftKey ? 3 : 1), s.bounds, s.width));
    } else if (k === "+" || k === "=") {
      e.preventDefault();
      zoomBy(BUTTON_ZOOM);
    } else if (k === "-" || k === "_") {
      e.preventDefault();
      zoomBy(1 / BUTTON_ZOOM);
    } else if (k === "t" || k === "T") {
      e.preventDefault();
      toToday();
    } else if (k === "f" || k === "F") {
      e.preventDefault();
      toFit();
    }
  };

  // The server's first paint: the whole range fills the plot, as percentages of its width.
  const span = NOMINAL_WIDTH / first.ppd;
  const worldStyle = { width: `${(((hi - lo) / span) * 100).toFixed(4)}%`, transform: `translateX(${(((lo - first.start) / (hi - lo)) * 100).toFixed(4)}%)` };
  const firstTodayEnd = (today - first.start) / span > 0.85;
  const liveView = st.current.view;
  const liveWidth = st.current.width;

  return (
    <>
      <div className="gantt-tools" data-ready={ready ? "" : undefined} aria-hidden={ready ? undefined : true}>
        <div className="gantt-zoom" role="group" aria-label="Zoom">
          <button type="button" className="btn small" aria-label="Zoom out" title="Zoom out (-)" onClick={() => zoomBy(1 / BUTTON_ZOOM)} disabled={!ready}>
            −
          </button>
          <button type="button" className="btn small" aria-label="Zoom in" title="Zoom in (+)" onClick={() => zoomBy(BUTTON_ZOOM)} disabled={!ready}>
            +
          </button>
        </div>
        <button type="button" className="btn small" title="Fit (F)" onClick={toFit} disabled={!ready}>
          Fit
        </button>
        <button type="button" className="btn small" title="Today (T)" onClick={toToday} disabled={!ready}>
          Today
        </button>
        <div className="seg" role="group" aria-label="Scale">
          <SegThumb />
          {SCALES.map((sc) => (
            <button key={sc} type="button" aria-pressed={scale === sc} onClick={() => toScale(sc)} disabled={!ready}>
              {SCALE_LABELS[sc]}
            </button>
          ))}
        </div>
      </div>
      {/* A keyboard reader focuses the box: arrows pan, + and - zoom, T is today, F is fit. */}
      <div
        ref={scrollRef}
        className="gantt-scroll"
        tabIndex={0}
        role="group"
        aria-label={label}
        aria-keyshortcuts="ArrowLeft ArrowRight + - T F"
        onKeyDown={onKey}
      >
        <div className="gantt">
          <div className="gantt-head">
            <div className="gantt-label">Bill</div>
            <div className="gantt-axis" ref={axisRef} aria-hidden="true">
              <div className="gantt-world" ref={axisWorld} style={worldStyle}>
                {ticks.ticks.map((t) => {
                  const x = (t.day - liveView.start) * liveView.ppd;
                  const label = `${t.label}${t.year ? ` ${t.year}` : ""}`;
                  const end = x + labelWidth(label) > liveWidth - 4;
                  return (
                    <span key={t.day} className={end ? "gantt-tick end" : "gantt-tick"} style={{ left: pct(t.day) }}>
                      {t.label}
                      {t.year ? <span className="gantt-tick-year">{t.year}</span> : null}
                    </span>
                  );
                })}
                {cuts.map((c) => (
                  <span key={`c${c.on}${c.label}`} className="gantt-cut-flag" style={{ left: pct(dayOf(c.on)) }} title={c.title} />
                ))}
                <span ref={todayFlag} className={firstTodayEnd ? "gantt-today-flag end" : "gantt-today-flag"} data-today style={{ left: pct(today) }} title={todayTitle}>
                  Today
                </span>
              </div>
              <span className="gantt-ctx" ref={ctxRef} />
            </div>
          </div>
          <div className="gantt-body">
            <div className="gantt-hl" ref={hlRef} aria-hidden="true" />
            <div className="gantt-labels" ref={labelsRef}>
              {labels}
            </div>
            <div className="gantt-plot" ref={plotRef}>
              <div className="gantt-world" ref={plotWorld} style={worldStyle}>
                <div className="gantt-lines" aria-hidden="true">
                  {ticks.ticks.map((t) => (
                    <span key={t.day} className="gantt-mline" style={{ left: pct(t.day) }} />
                  ))}
                  {cuts.map((c) => (
                    <span key={`c${c.on}${c.label}`} className="gantt-cut" style={{ left: pct(dayOf(c.on)) }} />
                  ))}
                  <span className="gantt-today" style={{ left: pct(today) }} />
                </div>
                {lanes}
              </div>
            </div>
          </div>
        </div>
      </div>
      <div className="gantt-tip" ref={tipRef} role="tooltip" hidden />
    </>
  );
}
