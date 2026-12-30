// The parts every MapLibre map shares (K-409, decision 0467): the frame, the legend, and the
// details panel. The dashboards map, the district map pages, the workspace maps, and the vote
// page's district shapes all draw through these, so each keeps one frame height whatever is open,
// one legend layout, and one panel head.
import type { CSSProperties, ReactNode } from "react";
import type { Bin } from "@/lib/map/modes";

/** The label of the legend's swatch for a shape with no figure, when the map has no words of its own. */
export const NO_DATA = "No data";

/**
 * The map frame: one fixed height (map.css) for every state of the map. Loading, a layer still
 * loading, an open panel, and a map that cannot be drawn all sit inside it, so nothing under the
 * map moves when any of them changes.
 */
export function MapFrame({
  panelOpen = false,
  busy = false,
  fallback,
  children,
}: {
  panelOpen?: boolean;
  busy?: boolean;
  /** No map at all: the reason it is missing, and the words to show in its place. */
  fallback?: { status: string; words: ReactNode };
  children?: ReactNode;
}) {
  if (fallback) {
    return (
      <div className="kmap-frame" data-map-fallback={fallback.status}>
        <p className="note kmap-fallback">{fallback.words}</p>
      </div>
    );
  }
  return (
    <div className="kmap-frame" aria-busy={busy} data-panel-open={panelOpen ? "" : undefined}>
      {children}
    </div>
  );
}

/** One category key: a swatch drawn as the shape is, and its label. */
export type LegendKey = {
  key: string;
  label: ReactNode;
  /** The swatch's classes after "swatch" (map.css), or none with `style`. */
  swatch?: string;
  style?: CSSProperties;
  /** The key for shapes with no figure. */
  noData?: boolean;
};

/** A sequential scale: its steps (binLabels) and how to write a step's edge. */
export type LegendScale = { steps: { bin: Bin; label: string }[]; format: (v: number) => string };

type Tick = { at: number; text: string; kind: "end" | "mid" | "inner" };

/** The scale bar's width in px: the legend's 248 px less its padding and border (map.css), on every screen. */
export const SCALE_BAR_PX = 222;
/** A tick label's widest character in px: a tabular digit of --text-small (13.5 px), rounded up. */
export const TICK_CHAR_PX = 8;
/** The least clear space between two tick labels, in px. */
export const TICK_GAP_PX = 6;

/** A label's estimated width in px: every character as wide as a tabular digit. */
export const tickWidth = (text: string) => text.length * TICK_CHAR_PX;

/** A tick label's left and right edges in px on a bar `width` wide: the ends flush, the rest centered. */
export function tickBox(t: Tick, i: number, count: number, width = SCALE_BAR_PX): [number, number] {
  const w = tickWidth(t.text);
  const x = (t.at / 100) * width;
  if (count === 1) return [x - w / 2, x + w / 2];
  if (i === 0) return [x, x + w];
  if (i === count - 1) return [x - w, x];
  return [x - w / 2, x + w / 2];
}

/** The decimal places a tick label needs: none at 10 and above, one below (K-426). */
const tickPlaces = (v: number) => (Math.abs(v) >= 10 ? 0 : 1);

/**
 * A tick's label, rounded to `places` when its full label is a plain decimal ("28.90", "9.55%",
 * "1.25×"); any other label (a count, a date, words) stays as written. Never adds places, and a
 * share never rounds to 0% or 100% when it is neither (as formatPercent).
 */
function roundLabel(full: string, v: number, places: number): string {
  const m = full.match(/^(-?)([\d,]+)\.(\d+)(%|×)?$/);
  if (!m || m[3]!.length <= places) return full;
  const r = Number(v.toFixed(places));
  if (m[4] === "%" && (r === 0 || r === 100) && r !== v) return roundLabel(full, v, places + 1);
  return `${m[1]}${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: places, maximumFractionDigits: places })}${m[4] ?? ""}`;
}

/**
 * The scale bar's tick labels: one at each step's lower edge and one at the top, placed by step
 * (K-426, decision 0484). Labels are rounded to fit the bar (whole numbers at 10 and above, one
 * decimal below), with more places only where two neighbors would otherwise read the same. The
 * first and last are flush with the bar's ends; an inner label that would still come within
 * TICK_GAP_PX of a kept one is left off (the screen-reader list keeps every step's full range).
 */
export function scaleTicks({ steps, format }: LegendScale, width = SCALE_BAR_PX): Tick[] {
  const n = steps.length;
  if (n === 0) return [];
  const first = format(steps[0]!.bin.lo);
  const last = format(steps[n - 1]!.bin.hi);
  // One value across the whole scale reads as one label in the middle of the bar.
  if (first === last) return [{ at: 50, text: last, kind: "mid" }];
  const values = [...steps.map((s) => s.bin.lo), steps[n - 1]!.bin.hi];
  const full = values.map(format);
  const places = values.map(tickPlaces);
  let text = values.map((v, i) => roundLabel(full[i]!, v, places[i]!));
  // Two different values must not read the same: add a place to both until they differ, or until
  // they are back to their full labels.
  for (let pass = 0; pass < 4; pass++) {
    let changed = false;
    for (let i = 1; i < values.length; i++) {
      if (text[i] === text[i - 1] && full[i] !== full[i - 1]) {
        for (const j of [i - 1, i]) {
          if (text[j] !== full[j]) {
            places[j]! += 1;
            changed = true;
          }
        }
      }
    }
    if (!changed) break;
    text = values.map((v, i) => roundLabel(full[i]!, v, places[i]!));
  }
  const all: Tick[] = values.map((_, i) => ({
    at: (i / n) * 100,
    text: text[i]!,
    kind: i === 0 || i === n ? "end" : n % 2 === 0 && i === n / 2 ? "mid" : "inner",
  }));
  // Keep both ends; keep each inner label clear of the last one kept and of the top label.
  const count = all.length;
  const top = tickBox(all[count - 1]!, count - 1, count, width);
  const kept: Tick[] = [all[0]!];
  let right = tickBox(all[0]!, 0, count, width)[1];
  for (let i = 1; i < count - 1; i++) {
    const [l, r] = tickBox(all[i]!, i, count, width);
    if (l - right >= TICK_GAP_PX && top[0] - r >= TICK_GAP_PX) {
      kept.push(all[i]!);
      right = r;
    }
  }
  kept.push(all[count - 1]!);
  return kept;
}

/**
 * The map key (design spec "Geographic map"): a title naming what the map shades, a sequential
 * scale as one continuous bar with its edges labeled, category swatches with their labels in one
 * aligned column, and the swatch for shapes with no figure. Each step's full range is written
 * for screen readers and in the step's tooltip.
 */
export function MapLegend({
  title,
  sub,
  scale,
  keys = [],
  note,
}: {
  title: ReactNode;
  /** A second, quieter part of the title, as the scale in use ("Per seat"). */
  sub?: ReactNode;
  scale?: LegendScale;
  keys?: LegendKey[];
  /** One line under the keys, as the spread of the scores shaded. */
  note?: ReactNode;
}) {
  const steps = scale?.steps ?? [];
  const ticks = scale ? scaleTicks(scale) : [];
  // A details disclosure: open on a desktop (the body always shows there) and folded under a
  // "Legend" summary on a phone, where the card would cover a third of the map (audit 2026-12-06,
  // finding 27).
  return (
    <details className="kmap-legend" data-legend="" data-label="">
      <summary className="kmap-legend-summary">Legend</summary>
      <div className="kmap-legend-body">
        <p className="kmap-legend-title">
          {title}
          {sub ? <span className="kmap-legend-sub"> {sub}</span> : null}
        </p>
        {steps.length > 0 ? (
          <div className="kmap-scale" data-scale="">
            <div className="kmap-scale-bar" aria-hidden="true">
              {steps.map(({ bin, label }) => (
                <i key={bin.cls} className={`kmap-step map-${bin.cls}`} data-step={bin.cls} title={label} />
              ))}
            </div>
            <div className="kmap-scale-ticks" aria-hidden="true">
              {ticks.map((t, i) => (
                <span key={i} className="kmap-tick" data-tick={t.kind} style={{ left: `${t.at}%` }}>
                  {t.text}
                </span>
              ))}
            </div>
            <ul className="sr-only">
              {steps.map(({ bin, label }) => (
                <li key={bin.cls}>{label}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {keys.length > 0 ? (
          <ul className="kmap-keys">
            {keys.map((k) => (
              <li key={k.key} className="legend-item" data-no-data={k.noData ? "" : undefined}>
                <i className={k.swatch ? `swatch ${k.swatch}` : "swatch"} style={k.style} aria-hidden="true" />
                <span>{k.label}</span>
              </li>
            ))}
          </ul>
        ) : null}
        {note ? <p className="kmap-legend-note">{note}</p> : null}
      </div>
    </details>
  );
}

/**
 * The details panel over the map: a head with the title in its own column and Close in a fixed
 * column beside it, so a long name wraps on its words and never runs under the button.
 */
export function MapPanel({
  title,
  label,
  onClose,
  closeLabel = "Close",
  role,
  children,
}: {
  title: ReactNode;
  label: string;
  onClose: () => void;
  closeLabel?: string;
  role?: "dialog";
  children?: ReactNode;
}) {
  return (
    <aside className="kmap-panel" aria-label={label} role={role}>
      <div className="kmap-panel-head">
        <h3 className="kmap-panel-title">{title}</h3>
        <button type="button" className="btn ghost sm kmap-close" onClick={onClose}>
          {closeLabel}
        </button>
      </div>
      {children}
    </aside>
  );
}

/** The phone layout's width (map.css): the panel is a sheet over the foot of the frame. */
const PHONE = "(max-width: 640px)";
/** The width at and under which the zoom buttons are 44 px for a finger (map.css). */
const TOUCH_W = 900;

/**
 * The zoom buttons' corner that the details panel leaves clear (K-475, decision 0527), as map.css
 * sets --kmap-zoom-x and --kmap-zoom-y: the buttons' inset, their size, and a gap.
 */
export const ZOOM_CLEAR = {
  x: 70,
  y: 106,
  touch: { x: 80, y: 126 },
  phone: { x: 80, y: 110 },
} as const;

function zoomClear(w: number, phone: boolean): { x: number; y: number } {
  if (phone) return ZOOM_CLEAR.phone;
  return w <= TOUCH_W ? ZOOM_CLEAR.touch : ZOOM_CLEAR;
}

/** Where MapLibre's zoom buttons sit in a frame `w` wide, as map.css draws them. */
export function zoomBox(w: number, phone: boolean): { left: number; top: number; right: number; bottom: number } {
  const inset = phone ? 8 : 12;
  const size = w <= TOUCH_W ? 44 : 34;
  // Two buttons, a line between them, and the group's border.
  return { left: inset, top: inset, right: inset + size + 2, bottom: inset + 2 * size + 3 };
}

/** Where the open panel covers the frame, as map.css draws it: a side column, or a bottom sheet. */
export function panelCover(w: number, h: number, phone: boolean): { left: number; top: number } {
  const clear = zoomClear(w, phone);
  if (phone) return { left: 0, top: h - Math.round(Math.min(h * 0.62, h - clear.y)) };
  return { left: w - Math.min(340, w - clear.x) - 12, top: 0 };
}

/** The middle of the part of the frame the open panel leaves clear, as an offset from its center. */
export function clearOffset(frame: HTMLElement): [number, number] {
  const w = frame.clientWidth;
  const h = frame.clientHeight;
  const phone = typeof window !== "undefined" && window.matchMedia?.(PHONE).matches;
  const c = panelCover(w, h, !!phone);
  return phone ? [0, Math.round(c.top / 2 - h / 2)] : [Math.round(c.left / 2 - w / 2), 0];
}

/**
 * The pan that keeps a selected point in view once the panel opens: none when the point is clear
 * of the panel and the legend, or the shift that moves it to the middle of the clear part.
 */
export function keepClear(frame: HTMLElement, point: { x: number; y: number }): [number, number] | null {
  const w = frame.clientWidth;
  const h = frame.clientHeight;
  const phone = typeof window !== "undefined" && !!window.matchMedia?.(PHONE).matches;
  const c = panelCover(w, h, phone);
  const underPanel = point.x >= c.left && point.y >= c.top;
  const legend = frame.querySelector<HTMLElement>(".kmap-legend");
  let underLegend = false;
  if (legend) {
    const f = frame.getBoundingClientRect();
    const r = legend.getBoundingClientRect();
    underLegend = point.x >= r.left - f.left && point.x <= r.right - f.left && point.y >= r.top - f.top && point.y <= r.bottom - f.top;
  }
  if (!underPanel && !underLegend) return null;
  const [ox, oy] = clearOffset(frame);
  return [point.x - (w / 2 + ox), point.y - (h / 2 + oy)];
}
