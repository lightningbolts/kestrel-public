// Shared edge-label placement for the three canvas graphs (K-891, decision 0794). Generalizes the
// bill graph's `placeBillEdgeLabels` collision logic so the connections web can draw its metric
// pills on the line with the same rules, and the bill graph keeps its metric pills on one code path.
//
// The placer is pure: it takes generic labelled edges `{from,to,text,priority}` and the boxes of
// node labels already placed, and returns screen-space pill positions that never overlap a node
// label or each other. Priority order: edges of the selected/hovered node first, then edges
// touching the centre, then the rest by `priority` (higher similarity / more shared bills first).
// Non-focus labels hide below a zoom threshold and are capped so a dense web stays readable; a
// focused node's edge labels get first choice.

import { LabelGrid } from "./labelGrid";
import type { SimNode, View } from "@/lib/statutes/webSim";

export type EdgeLabelBox = { left: number; right: number; top: number; bottom: number };

export type PlacedEdgeLabel = {
  key: string;
  text: string;
  /** The anchor point the caller draws from (on the offset normal). */
  x: number;
  y: number;
  align: CanvasTextAlign;
  /** True when this edge belongs to the selected/hovered node (prioritized). */
  hot: boolean;
  box: EdgeLabelBox;
};

export type EdgeLabelInput = {
  key: string;
  from: string;
  to: string;
  text: string;
  /** Higher draws earlier among the non-focus, non-centre edges. */
  priority: number;
  /** Extra screen-pixel offset along the normal (parallel edges sit a little further out). */
  pad?: number;
};

export type PlaceEdgeLabelsOptions = {
  /** Node ids of the selected/hovered node; their edges draw first and get first choice. */
  focusKeys?: ReadonlySet<string> | null;
  /** The centre node's id; its edges draw before the remaining non-focus edges. */
  centerKey?: string | null;
  /** Boxes of node labels already placed (or about to be), in screen pixels, to avoid. */
  nodeBoxes?: readonly EdgeLabelBox[];
  measureWidth?: (text: string) => number;
  /** Non-focus labels hide when the zoom is below this (default 0.6). */
  zoomThreshold?: number;
  /** Maximum non-focus labels drawn (default 24). */
  cap?: number;
  /** The pill/label height used for the collision box. */
  height?: number;
  /** Horizontal padding inside the collision box beyond the measured text. */
  padX?: number;
  /** Draw every pill centred (pills) instead of aligned along the normal (halo text). */
  forceCenterAlign?: boolean;
  /** Extra test a box must pass, such as covering no line (the connections web, K-958). */
  clear?: (box: EdgeLabelBox) => boolean;
  /** Put a pill just clear of its own line whatever the line's slope, instead of `pad` pixels off. */
  besideLine?: boolean;
};

const ATTEMPTS: ReadonlyArray<readonly [number, number]> = [
  [0.5, 1],
  [0.5, -1],
  [0.36, 1],
  [0.64, 1],
  [0.36, -1],
  [0.64, -1],
];

function makeBox(x: number, y: number, w: number, align: CanvasTextAlign, height: number): EdgeLabelBox {
  const left = align === "left" ? x : align === "right" ? x - w : x - w / 2;
  return { left, right: left + w, top: y - height / 2, bottom: y + height / 2 };
}

export function placeEdgeLabels(
  edges: readonly EdgeLabelInput[],
  sim: ReadonlyMap<string, SimNode>,
  view: View,
  opts: PlaceEdgeLabelsOptions = {},
): PlacedEdgeLabel[] {
  const k = view.k;
  const vx = view.x;
  const vy = view.y;
  const measure = opts.measureWidth ?? ((t: string) => t.length * 6.5 + 4);
  const zoomThreshold = opts.zoomThreshold ?? 0.6;
  const cap = opts.cap ?? 24;
  const height = opts.height ?? 16;
  const padX = opts.padX ?? 6;
  const focusKeys = opts.focusKeys ?? null;
  const centerKey = opts.centerKey ?? null;
  const nodeBoxes = opts.nodeBoxes ?? [];
  const forceCenter = opts.forceCenterAlign ?? false;

  type Candidate = {
    input: EdgeLabelInput;
    ax: number;
    ay: number;
    bx: number;
    by: number;
    len: number;
    nx: number;
    ny: number;
    pad: number;
    w: number;
    focus: boolean;
    touchesCenter: boolean;
  };

  const candidates: Candidate[] = [];
  for (const input of edges) {
    if (!input.text) continue;
    const a = sim.get(input.from);
    const b = sim.get(input.to);
    if (!a || !b) continue;
    const ax = a.x * k + vx;
    const ay = a.y * k + vy;
    const bx = b.x * k + vx;
    const by = b.y * k + vy;
    const len = Math.hypot(bx - ax, by - ay);
    const focus = focusKeys ? focusKeys.has(input.from) || focusKeys.has(input.to) : false;
    // A focused node's label still shows on a very short edge; the rest would not fit anyway.
    if (len < 42 && !focus) continue;
    const touchesCenter = centerKey ? input.from === centerKey || input.to === centerKey : false;
    let nx = -(by - ay) / (len || 1);
    let ny = (bx - ax) / (len || 1);
    if (Math.abs(nx) > 0.9 ? nx < 0 : ny > 0) {
      nx = -nx;
      ny = -ny;
    }
    const w = measure(input.text) + padX * 2;
    candidates.push({ input, ax, ay, bx, by, len, nx, ny, pad: input.pad ?? 11, w, focus, touchesCenter });
  }

  candidates.sort((a, b) => {
    if (a.focus !== b.focus) return a.focus ? -1 : 1;
    if (a.touchesCenter !== b.touchesCenter) return a.touchesCenter ? -1 : 1;
    if (a.input.priority !== b.input.priority) return b.input.priority - a.input.priority;
    return b.len - a.len;
  });

  const placed: PlacedEdgeLabel[] = [];
  const grid = new LabelGrid();
  for (const box of nodeBoxes) grid.add(box, 2);
  let nonFocusPlaced = 0;

  for (const c of candidates) {
    if (!c.focus && (k < zoomThreshold || nonFocusPlaced >= cap)) break;

    let chosen: PlacedEdgeLabel | null = null;
    for (const [t, side] of ATTEMPTS) {
      const snx = c.nx * side;
      const sny = c.ny * side;
      const pad = opts.besideLine ? (Math.abs(snx) * c.w + Math.abs(sny) * height) / 2 + 3 : c.pad;
      const x = c.ax + (c.bx - c.ax) * t + snx * pad;
      const y = c.ay + (c.by - c.ay) * t + sny * pad;
      const align: CanvasTextAlign = forceCenter ? "center" : snx > 0.3 ? "left" : snx < -0.3 ? "right" : "center";
      const box = makeBox(x, y, c.w, align, height);

      if (!grid.hits(box) && (opts.clear?.(box) ?? true)) {
        chosen = { key: c.input.key, text: c.input.text, x, y, align, hot: c.focus, box };
        break;
      }
    }

    if (chosen) {
      grid.add(chosen.box, 4);
      placed.push(chosen);
      if (!c.focus) nonFocusPlaced++;
    }
  }

  return placed;
}

/**
 * Draw one placed edge label as a metric pill — small text on the paper, ringed by a 1px rule —
 * shared by the bill graph and the connections web so every graph shows its numbers the same way
 * (K-895, decision 0798). The caller sets `ctx.textBaseline` to "middle" once.
 */
export function drawEdgeLabelPill(
  ctx: CanvasRenderingContext2D,
  label: PlacedEdgeLabel,
  opts: { surface: string; line: string; ink: string; font: string },
): void {
  const { left, right, top, bottom } = label.box;
  const w = right - left;
  const h = bottom - top;
  const radius = Math.min(8, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(left + radius, top);
  ctx.lineTo(left + w - radius, top);
  ctx.quadraticCurveTo(left + w, top, left + w, top + radius);
  ctx.lineTo(left + w, top + h - radius);
  ctx.quadraticCurveTo(left + w, top + h, left + w - radius, top + h);
  ctx.lineTo(left + radius, top + h);
  ctx.quadraticCurveTo(left, top + h, left, top + h - radius);
  ctx.lineTo(left, top + radius);
  ctx.quadraticCurveTo(left, top, left + radius, top);
  ctx.closePath();
  ctx.fillStyle = opts.surface;
  ctx.fill();
  ctx.strokeStyle = opts.line;
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.fillStyle = opts.ink;
  ctx.font = opts.font;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(label.text, (left + right) / 2, (top + bottom) / 2);
}
