// Where the connections web writes its names (K-958, decision 0860). A name sits below its record,
// or above it, or beside it, or in a corner between two lines, wherever it covers no line, no
// record, and no other name. When no place is free it drops its second line, then the others drop
// theirs, then it goes: hovering or choosing the record shows it.
import type { EdgeLabelBox } from "@/lib/graph/edgeLabels";
import type { NodeLabelInput, PlacedNodeLabel } from "@/lib/graph/nodeLabels";

export type Segment = { x1: number; y1: number; x2: number; y2: number };

const LINE_HALF = 7;
const SUB_OFFSET = 14.5;
const PAD_X = 3;
const EDGE = 4;
/** How much further out than a name beside its record a corner place may sit, in pixels. */
const CORNER_STEPS = [0, 10, 22, 38];
/** A name this close to a record, in pixels, looks like that record's own. */
const TOUCHING = 8;
/** Corner places and second tries are for maps this small; a larger one is drawn as fast as before. */
const SMALL = 24;

/** Whether a segment enters a box (Liang and Barsky's clip). */
export function segmentHitsBox(s: Segment, b: EdgeLabelBox): boolean {
  const dx = s.x2 - s.x1;
  const dy = s.y2 - s.y1;
  let t0 = 0;
  let t1 = 1;
  for (const [p, q] of [[-dx, s.x1 - b.left], [dx, b.right - s.x1], [-dy, s.y1 - b.top], [dy, b.bottom - s.y1]] as const) {
    if (p === 0) {
      if (q < 0) return false;
      continue;
    }
    const r = q / p;
    if (p < 0) t0 = Math.max(t0, r);
    else t1 = Math.min(t1, r);
    if (t0 > t1) return false;
  }
  return true;
}

const overlap = (a: EdgeLabelBox, b: EdgeLabelBox) =>
  a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

/** Whether a name out in a corner would read as another record's: close to it, and nearer than to its own. */
function readsAsAnother(n: { x: number; cy: number }, box: EdgeLabelBox, records: readonly EdgeLabelBox[]): boolean {
  const gap = (r: EdgeLabelBox) =>
    Math.hypot(Math.max(0, r.left - box.right, box.left - r.right), Math.max(0, r.top - box.bottom, box.top - r.bottom));
  const own = records.find((r) => n.x > r.left && n.x < r.right && n.cy > r.top && n.cy < r.bottom);
  return own !== undefined && records.some((r) => r !== own && gap(r) < TOUCHING && gap(r) <= gap(own));
}

/** One name to place: `reach` is how far the record's own shape extends, `cy` its middle. */
export type ConnectionLabelInput = NodeLabelInput & { cy: number; reach: number };

/**
 * Places every name it can. When a name finds no room, the others give up their second lines, the
 * chosen records' last, and whichever try names the most records is drawn.
 */
export function placeConnectionLabels(
  inputs: readonly ConnectionLabelInput[],
  taken: readonly EdgeLabelBox[],
  lines: readonly Segment[],
  width: number,
  height: number,
): PlacedNodeLabel[] {
  let best = placeOnce(inputs, taken, lines, width, height);
  if (inputs.length > SMALL) return best;
  for (const keeps of [(n: ConnectionLabelInput) => n.priority > 0, () => false]) {
    if (best.length === inputs.length) break;
    const next = placeOnce(inputs.map((n) => (n.sub && !keeps(n) ? { ...n, sub: null } : n)), taken, lines, width, height);
    if (next.length > best.length) best = next;
  }
  return best;
}

function placeOnce(
  inputs: readonly ConnectionLabelInput[],
  taken: readonly EdgeLabelBox[],
  lines: readonly Segment[],
  width: number,
  height: number,
): PlacedNodeLabel[] {
  const sorted = [...inputs].sort(
    (a, b) => b.priority - a.priority || Number(b.keepBoth) - Number(a.keepBoth) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0),
  );
  const boxes: EdgeLabelBox[] = [...taken];
  const out: PlacedNodeLabel[] = [];
  const free = (box: EdgeLabelBox) =>
    box.left >= 0 && box.right <= width && box.top >= 0 && box.bottom <= height &&
    !boxes.some((b) => overlap(b, box)) && !lines.some((s) => segmentHitsBox(s, box));

  for (const n of sorted) {
    let done = false;
    for (const sub of n.sub ? [n.sub, null] : [null]) {
      const w = Math.max(n.headW, sub ? n.subW : 0);
      const half = w / 2 + PAD_X;
      // Below or above, a name near the canvas edge slides in, staying over or under its record.
      const slide = Math.max(-half + 8, Math.min(half - 8, Math.max(half + EDGE, Math.min(width - half - EDGE, n.x)) - n.x));
      const extra = sub ? SUB_OFFSET : 0;
      // Clear of the record's own outline, which for a triangle reaches below where its base is drawn.
      const drop = Math.max(n.y - n.cy, n.reach + LINE_HALF + 2);
      const below = n.cy + drop;
      const above = n.cy - drop - extra;
      const beside = n.cy - extra / 2;
      const side = n.reach + half + 5;
      const places: [number, number][] = [[n.x + slide, below], [n.x + slide, above], [n.x + side, beside], [n.x - side, beside]];
      // Then the corners between two lines, the nearest first.
      for (const step of inputs.length > SMALL ? [] : CORNER_STEPS) {
        for (const up of [LINE_HALF + 3, n.reach / 2 + LINE_HALF, n.reach + LINE_HALF]) {
          for (const dx of [side + step, -side - step]) places.push([n.x + dx, n.cy + up], [n.x + dx, n.cy - up - extra]);
        }
      }
      for (const [i, [x, y]] of places.entries()) {
        const box = { left: x - half, right: x + half, top: y - LINE_HALF, bottom: y + extra + LINE_HALF };
        if (!free(box) || (i >= 4 && readsAsAnother(n, box, taken))) continue;
        boxes.push(box);
        const line = (at: number, lw: number) => ({ x0: x - lw / 2 - PAD_X, x1: x + lw / 2 + PAD_X, y0: at - LINE_HALF, y1: at + LINE_HALF });
        out.push({ id: n.id, x, y, head: n.head, sub, headBox: line(y, n.headW), subBox: sub ? line(y + SUB_OFFSET, n.subW) : null });
        done = true;
        break;
      }
      if (done) break;
    }
  }
  return out;
}
