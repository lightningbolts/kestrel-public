import { LabelGrid } from "./labelGrid";

export type NodeLabelBox = { x0: number; x1: number; y0: number; y1: number };

export type NodeLabelInput = {
  id: string;
  /** Identifier-line centre x, in screen pixels. */
  x: number;
  /** Identifier-line baseline y, in screen pixels. */
  y: number;
  head: string;
  /** Measured identifier-line width, in screen pixels. */
  headW: number;
  sub: string | null;
  /** Measured sublabel-line width, in screen pixels (ignored when `sub` is null). */
  subW: number;
  /** Higher draws earlier, so its label wins any collision. */
  priority: number;
  /** Prefer both lines (centre, selected/hovered node, and their neighbours). */
  keepBoth: boolean;
};

export type PlacedNodeLabel = {
  id: string;
  x: number;
  y: number;
  head: string;
  sub: string | null;
  headBox: NodeLabelBox;
  subBox: NodeLabelBox | null;
};

/** Vertical spacing shared with the renderers: sublabels sit this far below the identifier line. */
export const NODE_SUB_Y_OFFSET = 14.5;
const LINE_HALF = 7;
/** Horizontal breathing room around the measured text, matching the canvas label pass. */
const PAD_X = 2;

export function boxesOverlap(a: NodeLabelBox, b: NodeLabelBox): boolean {
  return a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
}

/**
 * The nodes that get first choice of both lines: the centre, the selected or
 * hovered node, and the neighbours of a selected/hovered node. The centre's neighbours are *not*
 * kept, so a dense centre's crowd still yields its titles; only an explicit focus (hover, or a
 * selection that is not the centre itself) keeps its own neighbourhood readable.
 */
export function keepBothKeys(
  centerKey: string | null | undefined,
  selectedKey: string | null | undefined,
  hoverKey: string | null | undefined,
  edges: readonly { from: string; to: string }[],
): Set<string> {
  const keep = new Set<string>();
  for (const k of [centerKey, selectedKey, hoverKey]) if (k) keep.add(k);
  const focus = new Set<string>();
  if (hoverKey) focus.add(hoverKey);
  if (selectedKey && selectedKey !== centerKey) focus.add(selectedKey);
  for (const e of edges) {
    if (focus.has(e.from)) keep.add(e.to);
    if (focus.has(e.to)) keep.add(e.from);
  }
  return keep;
}

function lineBox(x: number, y: number, width: number) {
  const half = width / 2 + PAD_X;
  return { left: x - half, right: x + half, top: y - LINE_HALF, bottom: y + LINE_HALF };
}

function nodeBox(box: ReturnType<typeof lineBox>): NodeLabelBox {
  return { x0: box.left, x1: box.right, y0: box.top, y1: box.bottom };
}

// A label stays at its own node: moved off it, an identifier would read as a neighbour's (a
// wrong bill number or cite). When its spot is taken, a label drops its title line, then itself.
const ROWS = [0];

export function placeNodeLabels(inputs: readonly NodeLabelInput[]): PlacedNodeLabel[] {
  const sorted = [...inputs].sort(
    (a, b) => b.priority - a.priority || Number(b.keepBoth) - Number(a.keepBoth) ||
      (a.id < b.id ? -1 : a.id > b.id ? 1 : 0),
  );
  const grid = new LabelGrid();
  const out: PlacedNodeLabel[] = [];
  for (const input of sorted) {
    const { id, x, head, headW, sub, subW, keepBoth } = input;
    let choice: PlacedNodeLabel | undefined;
    for (const offset of ROWS) {
      const y = input.y + offset;
      const h = lineBox(x, y, headW);
      if (grid.hits(h)) continue;
      const title = sub && (keepBoth || !offset) ? lineBox(x, y + NODE_SUB_Y_OFFSET, subW) : null;
      if (title && !grid.hits(title)) {
        choice = { id, x, y, head, sub, headBox: nodeBox(h), subBox: nodeBox(title) };
        break;
      }
      choice ??= { id, x, y, head, sub: null, headBox: nodeBox(h), subBox: null };
      if (!keepBoth || !sub) break;
    }
    if (!choice) continue;
    grid.add(lineBox(x, choice.y, headW));
    if (choice.subBox) grid.add(lineBox(x, choice.y + NODE_SUB_Y_OFFSET, subW));
    out.push(choice);
  }
  return out;
}
