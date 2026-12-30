// Canvas 2D renderer and hit-testing for the bill connections Web / Tree graph (K-632).
// Mirrors apps/web/lib/statutes/webCanvas.ts so bill pages share the same 60-120fps Retina Canvas
// feel, colors, drag-to-pin rings, and crisp screen-pixel typography.
import type { BillGraphEdge, BillGraphEdgeKind, BillGraphNode } from "@/lib/data/billGraph";
import type { BillGraphOverlay, BillPositionSide } from "@/lib/data/billGraphOverlay";
import { truncateLabel } from "@/lib/bills/graphView";
import {
  drawEdgeLabelPill,
  placeEdgeLabels,
  type EdgeLabelBox,
  type EdgeLabelInput,
  type PlacedEdgeLabel,
} from "@/lib/graph/edgeLabels";
import { keepBothKeys, placeNodeLabels, type NodeLabelInput } from "@/lib/graph/nodeLabels";
import type { SimNode, View } from "@/lib/statutes/webSim";

export type BillCanvasTheme = {
  surface: string;
  line: string;
  lineStrong: string;
  ink: string;
  ink2: string;
  muted: string;
  navy: string;
  amber: string;
  s1: string;
  s2: string;
  s3: string;
  sans: string;
  mono: string;
};

const FALLBACK_THEME: BillCanvasTheme = {
  surface: "#faf9f7",
  line: "#dcd8d0",
  lineStrong: "#b8b2a8",
  ink: "#1a2332",
  ink2: "#3a4556",
  muted: "#5c6573",
  navy: "#1f3d61",
  amber: "#b45309",
  s1: "#c9d5e3",
  s2: "#93aaca",
  s3: "#5d7faa",
  sans: "system-ui, -apple-system, sans-serif",
  mono: "ui-monospace, monospace",
};

export function readBillCanvasTheme(el: Element | null): BillCanvasTheme {
  if (!el || typeof window === "undefined") return FALLBACK_THEME;
  const cs = window.getComputedStyle(el);
  const pick = (name: string, fallback: string) => cs.getPropertyValue(name).trim() || fallback;
  return {
    surface: pick("--surface", FALLBACK_THEME.surface),
    line: pick("--line", FALLBACK_THEME.line),
    lineStrong: pick("--line-strong", FALLBACK_THEME.lineStrong),
    ink: pick("--ink", FALLBACK_THEME.ink),
    ink2: pick("--ink-2", FALLBACK_THEME.ink2),
    muted: pick("--muted", FALLBACK_THEME.muted),
    navy: pick("--navy", FALLBACK_THEME.navy),
    amber: pick("--amber", FALLBACK_THEME.amber),
    s1: pick("--s1", FALLBACK_THEME.s1),
    s2: pick("--s2", FALLBACK_THEME.s2),
    s3: pick("--s3", FALLBACK_THEME.s3),
    sans: pick("--sans", FALLBACK_THEME.sans),
    mono: pick("--mono", FALLBACK_THEME.mono),
  };
}

export function billScreenRadius(isCenter: boolean, k: number): number {
  const base = isCenter ? 12 : 8.5;
  return Math.max(base * Math.min(1.5, Math.max(0.55, Math.sqrt(k))), isCenter ? 8 : 5.5);
}

export function hitTestBillGraph(
  nodes: readonly BillGraphNode[],
  centerId: string,
  sim: ReadonlyMap<string, SimNode>,
  view: View,
  px: number,
  py: number,
): string | null {
  let bestId: string | null = null;
  let bestDist2 = Infinity;
  for (let i = nodes.length - 1; i >= 0; i--) {
    const node = nodes[i]!;
    const at = sim.get(node.id);
    if (!at) continue;
    const sx = at.x * view.k + view.x;
    const sy = at.y * view.k + view.y;
    const dx = px - sx;
    const dy = py - sy;
    const r = billScreenRadius(node.id === centerId, view.k);
    const hitR = Math.max(r + 8, 16);
    const d2 = dx * dx + dy * dy;
    if (d2 <= hitR * hitR && d2 < bestDist2) {
      bestDist2 = d2;
      bestId = node.id;
    }
  }
  return bestId;
}

export type BillDrawState = {
  centerId: string;
  centerAbbr: string;
  view: View;
  theme: BillCanvasTheme;
  nodes: readonly BillGraphNode[];
  edges: readonly BillGraphEdge[];
  sim: ReadonlyMap<string, SimNode>;
  overlay: BillGraphOverlay | null;
  expanded: ReadonlySet<string>;
  pinned: ReadonlySet<string>;
  loadingId: string | null;
  selectedId: string | null;
  hoverId: string | null;
  lit: ReadonlySet<string>;
  edgeText: (kind: BillGraphEdgeKind, similarity?: number) => string;
  reduceMotion: boolean;
  now: number;
};

function edgeStyle(kind: BillGraphEdgeKind, theme: BillCanvasTheme): { color: string; width: number; dash: number[] } {
  if (kind === "companion") return { color: theme.navy, width: 2, dash: [] };
  if (kind === "prior_session") return { color: theme.s3, width: 1.75, dash: [6, 4] };
  if (kind === "replaces") return { color: theme.amber, width: 1.75, dash: [] };
  if (kind === "policy") return { color: theme.muted, width: 1.5, dash: [9, 4] };
  if (kind === "similar_state") return { color: theme.s2, width: 1.5, dash: [] };
  return { color: theme.muted, width: 1.4, dash: [2, 4] };
}

function positionFill(side: BillPositionSide, theme: BillCanvasTheme): string {
  if (side === "support") return theme.navy;
  if (side === "oppose") return theme.amber;
  if (side === "none") return theme.s1;
  return theme.muted;
}

function edgePriority(kind: BillGraphEdgeKind): number {
  if (kind === "companion") return 0;
  if (kind === "replaces") return 1;
  if (kind === "prior_session") return 2;
  if (kind === "similar_state") return 3;
  return 4;
}

type EdgePairGroup = {
  pairKey: string;
  lo: string;
  hi: string;
  edges: BillGraphEdge[];
  hot: boolean;
  priority: number;
};

function groupBillEdges(edges: readonly BillGraphEdge[], hoverId: string | null): EdgePairGroup[] {
  const byPair = new Map<string, EdgePairGroup>();
  for (let i = 0; i < edges.length; i++) {
    const edge = edges[i]!;
    const lo = edge.from < edge.to ? edge.from : edge.to;
    const hi = edge.from < edge.to ? edge.to : edge.from;
    const pairKey = `${lo}|${hi}`;
    const isHot = hoverId !== null && (edge.from === hoverId || edge.to === hoverId);
    const prio = edgePriority(edge.kind);
    let g = byPair.get(pairKey);
    if (!g) {
      g = { pairKey, lo, hi, edges: [], hot: isHot, priority: prio };
      byPair.set(pairKey, g);
    } else {
      if (isHot) g.hot = true;
      if (prio < g.priority) g.priority = prio;
    }
    g.edges.push(edge);
  }
  for (const g of byPair.values()) {
    g.edges.sort((a, b) => edgePriority(a.kind) - edgePriority(b.kind));
  }
  return Array.from(byPair.values());
}

/**
 * Build the grouped, merged edge-label inputs for the bill graph: parallel edges between one bill
 * pair collapse into a single label in priority order, so a pair shows at most one pill (K-895,
 * decision 0798). Numberless edge kinds contribute no text, so only a similarity edge's percent
 * survives; the line style, the legend, and the side panel carry the edge kind.
 */
export function buildBillEdgeInputs(
  edges: readonly BillGraphEdge[],
  hoverId: string | null,
  edgeText: (kind: BillGraphEdgeKind, similarity?: number) => string,
): EdgeLabelInput[] {
  const groups = groupBillEdges(edges, hoverId);
  const inputs: EdgeLabelInput[] = [];
  for (const group of groups) {
    // Deduplicate formatted labels within a parallel-edge pair in priority order.
    const parts: string[] = [];
    for (const e of group.edges) {
      const label = edgeText(e.kind, e.similarity);
      if (label && !parts.includes(label)) parts.push(label);
    }
    const text = parts.join(" · ");
    if (!text) continue;
    inputs.push({
      key: group.pairKey,
      from: group.lo,
      to: group.hi,
      text,
      // `edgePriority` is 0 for the most important kind; the shared placer wants higher first.
      priority: 5 - group.priority,
      pad: group.edges.length > 1 ? 15 : 11,
    });
  }
  return inputs;
}

/**
 * Place the bill graph's edge pills in screen space without overlapping each other or a bill node's
 * circle or label. A thin adapter over the shared `placeEdgeLabels` (K-891, decision 0794) that now
 * draws the short metric pill like Connections (K-895, decision 0798). Pass `nodeBoxes` to use
 * accurate label boxes; without it, only the node circles are avoided (the legacy test path).
 */
export function placeBillEdgeLabels(
  edges: readonly BillGraphEdge[],
  nodes: readonly BillGraphNode[],
  centerId: string,
  sim: ReadonlyMap<string, SimNode>,
  view: View,
  hoverId: string | null,
  edgeText: (kind: BillGraphEdgeKind, similarity?: number) => string,
  measureWidth?: (text: string) => number,
  nodeBoxes?: readonly EdgeLabelBox[],
  selectedId?: string | null,
): PlacedEdgeLabel[] {
  const inputs = buildBillEdgeInputs(edges, hoverId, edgeText);

  let obstacles: EdgeLabelBox[];
  if (nodeBoxes) {
    obstacles = [...nodeBoxes];
  } else {
    obstacles = [];
    const k = view.k;
    const vx = view.x;
    const vy = view.y;
    for (let i = 0; i < nodes.length; i++) {
      const node = nodes[i]!;
      const at = sim.get(node.id);
      if (!at) continue;
      const sx = at.x * k + vx;
      const sy = at.y * k + vy;
      const r = billScreenRadius(node.id === centerId, k);
      obstacles.push({ left: sx - r - 4, right: sx + r + 4, top: sy - r - 4, bottom: sy + r + 24 });
    }
  }

  const focusKeys = new Set<string>();
  if (hoverId) focusKeys.add(hoverId);
  if (selectedId && selectedId !== centerId) focusKeys.add(selectedId);
  return placeEdgeLabels(inputs, sim, view, {
    focusKeys,
    centerKey: centerId,
    nodeBoxes: obstacles,
    measureWidth,
    forceCenterAlign: true,
  });
}

export function drawBillGraphFrame(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  dpr: number,
  state: BillDrawState,
): void {
  const {
    centerId,
    centerAbbr,
    view,
    theme,
    nodes,
    edges,
    sim,
    overlay,
    expanded,
    pinned,
    loadingId,
    selectedId,
    hoverId,
    edgeText,
    reduceMotion,
    now,
  } = state;

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const k = view.k;
  const vx = view.x;
  const vy = view.y;
  const groups = groupBillEdges(edges, hoverId);

  // 1. Edges (parallel edges between the same bill pair curve subtly apart so each line style stays visible)
  for (let g = 0; g < groups.length; g++) {
    const group = groups[g]!;
    const a = sim.get(group.lo);
    const b = sim.get(group.hi);
    if (!a || !b) continue;
    const ax = a.x * k + vx;
    const ay = a.y * k + vy;
    const bx = b.x * k + vx;
    const by = b.y * k + vy;
    const len = Math.hypot(bx - ax, by - ay) || 1;
    const nx = -(by - ay) / len;
    const ny = (bx - ax) / len;
    const count = group.edges.length;

    for (let j = 0; j < count; j++) {
      const edge = group.edges[j]!;
      const st = edgeStyle(edge.kind, theme);
      ctx.beginPath();
      ctx.setLineDash(st.dash);
      ctx.moveTo(ax, ay);
      if (count === 1) {
        ctx.lineTo(bx, by);
      } else {
        const bend = (j - (count - 1) / 2) * 24;
        const cpx = (ax + bx) / 2 + nx * bend;
        const cpy = (ay + by) / 2 + ny * bend;
        ctx.quadraticCurveTo(cpx, cpy, bx, by);
      }
      ctx.strokeStyle = group.hot ? theme.navy : st.color;
      ctx.lineWidth = group.hot ? st.width + 0.75 : st.width;
      ctx.globalAlpha = group.hot ? 1 : 0.85;
      ctx.stroke();
    }
  }
  ctx.setLineDash([]);

  // Reserve visible circles and surviving text before placing metric pills.
  const keepBothKeysSet = keepBothKeys(centerId, selectedId, hoverId, edges);

  const headFont = `600 12px ${theme.mono}`;
  const subFont = `400 11.5px ${theme.sans}`;
  const nodeCircles: EdgeLabelBox[] = [];
  const labelInputs: NodeLabelInput[] = [];
  for (let i = 0; i < nodes.length; i++) {
    const node = nodes[i]!;
    const at = sim.get(node.id);
    if (!at) continue;
    const sx = at.x * k + vx;
    const sy = at.y * k + vy;
    const isCenter = node.id === centerId;
    const r = billScreenRadius(isCenter, k);
    if (sx + r >= 0 && sx - r <= width && sy + r >= 0 && sy - r <= height) {
      nodeCircles.push({ left: sx - r - 4, right: sx + r + 4, top: sy - r - 4, bottom: sy + r + 4 });
    }
    if (sx < -160 || sx > width + 160 || sy < -60 || sy > height + 60) continue;
    const isFocus = node.id === hoverId || node.id === selectedId || isCenter;
    const prefix = node.abbr !== centerAbbr ? `${node.abbr.toUpperCase()} ` : "";
    const head = `${prefix}${node.identifier}`;
    const showSub = keepBothKeysSet.has(node.id) || (nodes.length <= 28 && k >= 0.6) || k >= 1.05;
    const sub = showSub && node.title ? truncateLabel(node.title, isFocus ? 42 : 28) : "";
    const y0 = sy + r + 11;
    ctx.font = headFont;
    const headW = ctx.measureText(head).width;
    let subW = 0;
    if (sub) {
      ctx.font = subFont;
      subW = ctx.measureText(sub).width;
    }
    labelInputs.push({
      id: node.id,
      x: sx,
      y: y0,
      head,
      headW,
      sub: sub || null,
      subW,
      priority: isCenter ? 3 : node.id === selectedId ? 2 : node.id === hoverId ? 1 : 0,
      keepBoth: keepBothKeysSet.has(node.id),
    });
  }
  const placedNodeLabels = placeNodeLabels(labelInputs);
  const nodeBoxes: EdgeLabelBox[] = [
    ...nodeCircles,
    ...placedNodeLabels.map((l) => ({ left: l.headBox.x0, right: l.headBox.x1, top: l.headBox.y0, bottom: l.headBox.y1 })),
    ...placedNodeLabels
      .filter((l) => l.subBox !== null)
      .map((l) => ({ left: l.subBox!.x0, right: l.subBox!.x1, top: l.subBox!.y0, bottom: l.subBox!.y1 })),
  ];

  ctx.font = `500 11px ${theme.sans}`;
  const edgeLabels = placeBillEdgeLabels(
    edges,
    nodes,
    centerId,
    sim,
    view,
    hoverId,
    edgeText,
    (text) => ctx.measureText(text).width,
    nodeBoxes,
    selectedId,
  );
  ctx.textBaseline = "middle";
  ctx.lineJoin = "round";
  ctx.lineWidth = 1;
  ctx.globalAlpha = 1;
  for (let i = 0; i < edgeLabels.length; i++) {
    const lbl = edgeLabels[i]!;
    ctx.globalAlpha = lbl.hot ? 1 : 0.9;
    drawEdgeLabelPill(ctx, lbl, {
      surface: theme.surface,
      line: theme.line,
      ink: lbl.hot ? theme.ink : theme.muted,
      font: `500 11px ${theme.sans}`,
    });
  }

  // 2. Nodes
  const pulse = reduceMotion ? 0.5 : 0.45 + 0.55 * (0.5 + 0.5 * Math.sin(now / 260));
  for (let i = 0; i < nodes.length; i++) {
    const node = nodes[i]!;
    const at = sim.get(node.id);
    if (!at) continue;
    const sx = at.x * k + vx;
    const sy = at.y * k + vy;
    if (sx < -60 || sx > width + 60 || sy < -60 || sy > height + 60) continue;

    const isCenter = node.id === centerId;
    const isExp = expanded.has(node.id);
    const isSel = node.id === selectedId;
    const isHov = node.id === hoverId;
    const isLoad = loadingId === node.id;
    const r = billScreenRadius(isCenter, k);

    ctx.globalAlpha = isLoad ? pulse : 1;

    if (isCenter) {
      ctx.beginPath();
      ctx.arc(sx, sy, r + 4.5, 0, Math.PI * 2);
      ctx.strokeStyle = theme.navy;
      ctx.lineWidth = 1.75;
      ctx.stroke();
    }

    ctx.beginPath();
    ctx.arc(sx, sy, r, 0, Math.PI * 2);
    if (overlay) {
      const side: BillPositionSide = overlay.positions[node.id] ?? "untracked";
      ctx.fillStyle = positionFill(side, theme);
    } else if (isCenter || isExp) {
      ctx.fillStyle = theme.navy;
    } else if (isHov) {
      ctx.fillStyle = theme.s3;
    } else {
      ctx.fillStyle = theme.s2;
    }
    ctx.fill();
    ctx.strokeStyle = theme.surface;
    ctx.lineWidth = 2;
    ctx.stroke();

    if (pinned.has(node.id) && !isSel) {
      ctx.beginPath();
      ctx.setLineDash([2.5, 2.5]);
      ctx.arc(sx, sy, r + 3.5, 0, Math.PI * 2);
      ctx.strokeStyle = theme.navy;
      ctx.lineWidth = 1.5;
      ctx.globalAlpha = 0.75;
      ctx.stroke();
      ctx.setLineDash([]);
    }

    if (isSel || isHov) {
      ctx.beginPath();
      ctx.arc(sx, sy, r + 3.5, 0, Math.PI * 2);
      ctx.strokeStyle = theme.navy;
      ctx.lineWidth = isSel ? 2.25 : 1.75;
      ctx.globalAlpha = isSel ? 1 : 0.85;
      ctx.stroke();
    }
  }

  // 3. Labels (crisp screen pixels with surface halo, steady on hover); draw only the survivors
  // from the shared placer above so no two drawn boxes overlap.
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.lineJoin = "round";
  ctx.lineWidth = 3.5;
  ctx.strokeStyle = theme.surface;
  ctx.globalAlpha = 1;

  for (let i = 0; i < placedNodeLabels.length; i++) {
    const d = placedNodeLabels[i]!;
    ctx.font = headFont;
    ctx.strokeText(d.head, d.x, d.y);
    ctx.fillStyle = theme.ink;
    ctx.fillText(d.head, d.x, d.y);
    if (d.sub) {
      ctx.font = subFont;
      ctx.strokeText(d.sub, d.x, d.y + 14.5);
      ctx.fillStyle = theme.ink2;
      ctx.fillText(d.sub, d.x, d.y + 14.5);
    }
  }

  ctx.globalAlpha = 1;
}
