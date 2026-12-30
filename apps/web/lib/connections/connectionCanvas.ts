// Canvas 2D renderer and hit-testing for the universal connections Web / Tree graph (K-889).
// Reuses the shared webCanvas primitives (readWebTheme/readThemeTokens, hitTestNodeAt,
// drawHaloText) and adds only the Connections-specific semantic styling: party colors for
// legislators, navy/amber only for support/oppose positions, and a neutral palette for bills,
// committees, and statutes. Semantic fills never change with focus/expansion/path state; those are
// shown with neutral outlines, widths, and dashes (design spec section 3, AGENTS.md section 8).
// K-943 (decision 0844): organizations, lobbyists, rules, and agencies differ by shape (square,
// diamond, triangle, wide bar; a code section is a hollow triangle), never only by color, and use
// the second ink, the muted gray, and the third blue step, each 3:1 or more on the page in both
// themes. A testimony line is navy or amber only for the organization's own stated position.
import type { ConnectionEdge, ConnectionEdgeKind, ConnectionNode } from "@/lib/data/connections";
import {
  connectionEdgeKey,
  connectionEdgeLabelText,
  connectionEdgePriority,
} from "@/lib/connections/graphView";
import {
  drawEdgeLabelPill,
  placeEdgeLabels,
  type EdgeLabelBox,
  type EdgeLabelInput,
} from "@/lib/graph/edgeLabels";
import { keepBothKeys } from "@/lib/graph/nodeLabels";
import { placeConnectionLabels, segmentHitsBox, type ConnectionLabelInput, type Segment } from "@/lib/connections/labels";
import {
  drawHaloText,
  hitTestNodeAt,
  readThemeTokens,
  readWebTheme,
  type WebTheme,
} from "@/lib/statutes/webCanvas";
import type { SimNode, View } from "@/lib/statutes/webSim";

export type ConnectionTheme = WebTheme & {
  amber: string;
  /** The line of an organization or lobbyist with no single position: lighter than navy, 3:1 on the canvas. */
  neutral: string;
  s1: string;
  dem: string;
  rep: string;
  ind: string;
  mono: string;
};

const FALLBACK_THEME: ConnectionTheme = {
  surface: "#faf9f7",
  line: "#dcd8d0",
  lineStrong: "#b8b2a8",
  ink: "#1a2332",
  ink2: "#3a4556",
  muted: "#5c6573",
  navy: "#1f3d61",
  s2: "#93aaca",
  s3: "#5d7faa",
  sans: "system-ui, -apple-system, sans-serif",
  amber: "#b45309",
  neutral: "#847d72",
  s1: "#c9d5e3",
  dem: "#2563eb",
  rep: "#dc2626",
  ind: "#6b7280",
  mono: "ui-monospace, monospace",
};

export function readConnectionTheme(el: Element | null): ConnectionTheme {
  const base = readWebTheme(el);
  const tokens = readThemeTokens(el);
  const pick = (name: string, fallback: string) => tokens[name] || fallback;
  return {
    ...base,
    amber: pick("--amber", FALLBACK_THEME.amber),
    neutral: pick("--map-line", FALLBACK_THEME.neutral),
    s1: pick("--s1", FALLBACK_THEME.s1),
    dem: pick("--dem", FALLBACK_THEME.dem),
    rep: pick("--rep", FALLBACK_THEME.rep),
    ind: pick("--ind", FALLBACK_THEME.ind),
    mono: pick("--mono", FALLBACK_THEME.mono),
  };
}

/**
 * A node's fill, in the design spec's meaning: navy only for a support position, amber only for an
 * oppose position, party colors only for legislators, and the neutral palette for bills, committees,
 * and statutes. Red and blue never mean anything but party (AGENTS.md section 8). This is the fill
 * in every interaction state; focus/expansion/path are shown with outlines, never a recolour.
 */
export function connectionNodeFill(node: ConnectionNode, theme: ConnectionTheme): string {
  if (node.kind === "organization" || node.kind === "agency") return theme.ink2;
  if (node.kind === "lobbyist") return theme.muted;
  if (node.kind === "rule") return theme.s3;
  if (node.position === "support") return theme.navy;
  if (node.position === "oppose") return theme.amber;
  if (node.party === "dem") return theme.dem;
  if (node.party === "rep") return theme.rep;
  if (node.party === "ind") return theme.ind;
  if (node.kind === "committee") return theme.muted;
  if (node.kind === "statute") return theme.s3;
  return theme.s2;
}

export type ConnectionNodeShape = "circle" | "square" | "diamond" | "triangle" | "bar";

/** A node's shape: the K-884 kinds are circles; each K-943 kind has its own. */
export function connectionNodeShape(node: Pick<ConnectionNode, "kind">): ConnectionNodeShape {
  if (node.kind === "organization") return "square";
  if (node.kind === "lobbyist") return "diamond";
  if (node.kind === "rule") return "triangle";
  // A hexagon this small reads as a dot; a wide bar does not (seen in the K-943 screenshots).
  if (node.kind === "agency") return "bar";
  return "circle";
}

/** How far a shape reaches from its center, so rings and labels clear it. */
export function shapeExtent(shape: ConnectionNodeShape, r: number): number {
  return shape === "bar" ? r * 1.35 : shape === "diamond" ? r * 1.22 : shape === "triangle" ? r * 1.35 : r;
}

/** A code section is drawn hollow, so it reads apart from a rulemaking of the same shape. */
export function connectionNodeHollow(node: Pick<ConnectionNode, "kind" | "ruleType">): boolean {
  return node.kind === "rule" && node.ruleType === "section";
}

/** Trace a node's shape at (x, y) with radius r; every shape covers about the same area as the circle. */
export function traceNodeShape(ctx: CanvasRenderingContext2D, shape: ConnectionNodeShape, x: number, y: number, r: number): void {
  ctx.beginPath();
  if (shape === "square") {
    const h = r * 0.89;
    ctx.rect(x - h, y - h, h * 2, h * 2);
  } else if (shape === "diamond") {
    const h = r * 1.22;
    ctx.moveTo(x, y - h);
    ctx.lineTo(x + h, y);
    ctx.lineTo(x, y + h);
    ctx.lineTo(x - h, y);
    ctx.closePath();
  } else if (shape === "triangle") {
    const h = r * 1.35;
    ctx.moveTo(x, y - h);
    ctx.lineTo(x + h * 0.95, y + h * 0.62);
    ctx.lineTo(x - h * 0.95, y + h * 0.62);
    ctx.closePath();
  } else if (shape === "bar") {
    ctx.rect(x - r * 1.35, y - r * 0.6, r * 2.7, r * 1.2);
  } else {
    ctx.arc(x, y, r, 0, Math.PI * 2);
  }
}

/** An SVG path of a node's shape in a 12×12 box, for the legend (the same geometry as the canvas). */
export function nodeShapeSvgPath(shape: ConnectionNodeShape): string {
  if (shape === "square") return "M1.7 1.7H10.3V10.3H1.7Z";
  if (shape === "diamond") return "M6 0.5L11.5 6L6 11.5L0.5 6Z";
  if (shape === "triangle") return "M6 0.6L11.4 10.4H0.6Z";
  if (shape === "bar") return "M0.5 3.5H11.5V8.5H0.5Z";
  return "M6 1A5 5 0 1 1 5.99 1Z";
}

/** A node's drawing radius in screen pixels, matching the bill graph's gentle zoom growth. */
export function connectionScreenRadius(isCenter: boolean, k: number): number {
  const base = isCenter ? 12 : 8.5;
  return Math.max(base * Math.min(1.5, Math.max(0.55, Math.sqrt(k))), isCenter ? 8 : 5.5);
}

export function hitTestConnection(
  nodes: readonly ConnectionNode[],
  centerKey: string,
  sim: ReadonlyMap<string, SimNode>,
  view: View,
  px: number,
  py: number,
): string | null {
  return hitTestNodeAt(
    nodes.map((n) => n.key),
    (key) => connectionScreenRadius(key === centerKey, view.k),
    8,
    16,
    sim,
    view,
    px,
    py,
  );
}

type EdgeStyle = { color: string; width: number; dash: number[] };

type EdgeToken = "s2" | "s3" | "muted" | "ink2" | "neutral";

/** The token each edge kind's stroke reads, so the canvas and the chip swatches never drift apart. */
export const EDGE_KIND_COLOR: Record<ConnectionEdgeKind, EdgeToken> = {
  companion: "s2",
  policy_opposing: "s3",
  policy_same: "s3",
  statute: "s3",
  sponsor: "muted",
  cosponsor_overlap: "muted",
  committee_member: "s2",
  similar: "muted",
  // Beside these a navy line says support, so none may look like navy (K-1110).
  lobbied: "neutral",
  testified: "neutral",
  lobbyist_for: "neutral",
  lobbyist_bill: "neutral",
  agency_lobbied: "neutral",
  agency_rule: "s3",
  rule_statute: "s3",
  rule_bill: "s3",
  rule_section: "s2",
  section_statute: "s3",
  votes_with: "s3",
  // Its short dash sets it apart from a navy line; a member's own vote is solid, as a sign-in is.
  vote_break: "ink2",
  voted: "neutral",
};

/** The dash pattern each edge kind draws, shared verbatim by the canvas and the chip swatches. */
export const EDGE_KIND_DASH: Record<ConnectionEdgeKind, number[]> = {
  companion: [],
  policy_opposing: [6, 4],
  policy_same: [],
  statute: [8, 3, 2, 3],
  sponsor: [],
  cosponsor_overlap: [2, 4],
  committee_member: [],
  similar: [],
  lobbied: [10, 3],
  testified: [],
  lobbyist_for: [2, 3],
  lobbyist_bill: [10, 3],
  agency_lobbied: [4, 4],
  agency_rule: [],
  rule_statute: [8, 3, 2, 3],
  rule_bill: [5, 3],
  rule_section: [],
  section_statute: [8, 3, 2, 3],
  votes_with: [],
  vote_break: [5, 4],
  voted: [],
};

/** The stroke width each edge kind draws. */
export const EDGE_KIND_WIDTH: Record<ConnectionEdgeKind, number> = {
  companion: 2,
  policy_opposing: 1.75,
  policy_same: 1.75,
  statute: 1.5,
  sponsor: 1.5,
  cosponsor_overlap: 1.4,
  committee_member: 1.4,
  similar: 1.4,
  lobbied: 1.6,
  testified: 1.75,
  lobbyist_for: 1.5,
  lobbyist_bill: 1.4,
  agency_lobbied: 1.4,
  agency_rule: 1.5,
  rule_statute: 1.5,
  rule_bill: 1.6,
  rule_section: 1.5,
  section_statute: 1.4,
  votes_with: 1.6,
  vote_break: 1.75,
  voted: 1.75,
};

const tokenColor = (token: EdgeToken, theme: ConnectionTheme) =>
  token === "ink2" ? theme.ink2 : theme[token];

/**
 * Neutral edge styling: every kind stays off navy/amber, distinguished by width and dash. The one
 * exception is a testimony line, which is navy when every sign-in was pro and amber when every one
 * was con: the organization's own stated position, never an inference (K-943).
 */
export function connectionEdgeStyle(kind: ConnectionEdgeKind, theme: ConnectionTheme, edge?: ConnectionEdge): EdgeStyle {
  let color = tokenColor(EDGE_KIND_COLOR[kind], theme);
  // A lobbying line has a position only when a state's reports state one (K-978, decision 0875).
  const positioned = kind === "testified" || kind === "lobbied";
  if (positioned && edge?.position === "pro") color = theme.navy;
  if (positioned && edge?.position === "con") color = theme.amber;
  return { color, width: EDGE_KIND_WIDTH[kind], dash: EDGE_KIND_DASH[kind] };
}

/** The CSS-token stroke and dash for a chip's 20×8 swatch, from the canvas constants. */
export function connectionEdgeSwatch(kind: ConnectionEdgeKind): { color: string; dash: string } {
  const token = EDGE_KIND_COLOR[kind];
  return {
    color: `var(--${token === "ink2" ? "ink-2" : token === "neutral" ? "map-line" : token})`,
    dash: EDGE_KIND_DASH[kind].join(" ") || "none",
  };
}

type EdgeGroup = {
  lo: string;
  hi: string;
  edges: ConnectionEdge[];
  hot: boolean;
};

function groupEdges(edges: readonly ConnectionEdge[], hoverKey: string | null): EdgeGroup[] {
  const byPair = new Map<string, EdgeGroup>();
  for (const edge of edges) {
    const lo = edge.from < edge.to ? edge.from : edge.to;
    const hi = edge.from < edge.to ? edge.to : edge.from;
    const pairKey = `${lo}|${hi}`;
    let group = byPair.get(pairKey);
    if (!group) {
      group = { lo, hi, edges: [], hot: false };
      byPair.set(pairKey, group);
    }
    if (hoverKey !== null && (edge.from === hoverKey || edge.to === hoverKey)) group.hot = true;
    group.edges.push(edge);
  }
  return Array.from(byPair.values());
}

export type ConnectionDrawState = {
  centerKey: string;
  view: View;
  theme: ConnectionTheme;
  nodes: readonly ConnectionNode[];
  edges: readonly ConnectionEdge[];
  sim: ReadonlyMap<string, SimNode>;
  expanded: ReadonlySet<string>;
  pinned: ReadonlySet<string>;
  loadingKeys: ReadonlySet<string>;
  selectedKey: string | null;
  hoverKey: string | null;
  pathKeys: ReadonlySet<string>;
  reduceMotion: boolean;
  now: number;
};

/** Paint one complete frame of the connections web onto a 2D canvas at device pixel ratio. */
export function drawConnectionFrame(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  dpr: number,
  state: ConnectionDrawState,
): void {
  const { centerKey, view, theme, nodes, edges, sim, expanded, pinned, loadingKeys, selectedKey, hoverKey, pathKeys, reduceMotion, now } =
    state;

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const k = view.k;
  const vx = view.x;
  const vy = view.y;
  const pad = 60;
  const groups = groupEdges(edges, hoverKey);
  const onPath = (edge: ConnectionEdge) => pathKeys.has(connectionEdgeKey(edge));

  const lines: Segment[] = []; // every stroke as drawn, for the labels to keep off

  // 1. Edges: parallel edges between the same pair curve subtly apart; path and hovered edges sit on top.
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
      const st = connectionEdgeStyle(edge.kind, theme, edge);
      ctx.beginPath();
      ctx.setLineDash(st.dash);
      ctx.moveTo(ax, ay);
      if (count === 1) {
        ctx.lineTo(bx, by);
        lines.push({ x1: ax, y1: ay, x2: bx, y2: by });
      } else {
        const bend = (j - (count - 1) / 2) * 22;
        const cpx = (ax + bx) / 2 + nx * bend;
        const cpy = (ay + by) / 2 + ny * bend;
        ctx.quadraticCurveTo(cpx, cpy, bx, by);
        for (let s = 0, px = ax, py = ay; s < 6; s++) {
          const t = (s + 1) / 6;
          const qx = (1 - t) * (1 - t) * ax + 2 * (1 - t) * t * cpx + t * t * bx;
          const qy = (1 - t) * (1 - t) * ay + 2 * (1 - t) * t * cpy + t * t * by;
          lines.push({ x1: px, y1: py, x2: qx, y2: qy });
          px = qx;
          py = qy;
        }
      }
      const isHot = hoverKey !== null && (edge.from === hoverKey || edge.to === hoverKey);
      const isPath = onPath(edge);
      ctx.strokeStyle = isPath || isHot ? theme.ink : st.color;
      ctx.lineWidth = isPath ? st.width + 1 : isHot ? st.width + 0.75 : st.width;
      ctx.globalAlpha = isPath || isHot ? 1 : 0.85;
      ctx.stroke();
    }
  }
  ctx.setLineDash([]);

  // Reserve visible circles and surviving text before placing metric pills.
  const focusKeys = new Set<string>();
  if (selectedKey) focusKeys.add(selectedKey);
  if (hoverKey) focusKeys.add(hoverKey);
  const keepBothKeysSet = keepBothKeys(centerKey, selectedKey, hoverKey, edges);

  const nodeCircles: EdgeLabelBox[] = [];
  const labelInputs: ConnectionLabelInput[] = [];
  const fontByKey = new Map<string, { headFont: string; subFont: string }>();
  for (let i = 0; i < nodes.length; i++) {
    const node = nodes[i]!;
    const at = sim.get(node.key);
    if (!at) continue;
    const sx = at.x * k + vx;
    const sy = at.y * k + vy;
    const isCenter = node.key === centerKey;
    const r = connectionScreenRadius(isCenter, k);
    if (sx + r >= 0 && sx - r <= width && sy + r >= 0 && sy - r <= height) {
      const reach = shapeExtent(connectionNodeShape(node), r) + (isCenter ? 5.5 : 1);
      nodeCircles.push({ left: sx - reach, right: sx + reach, top: sy - reach, bottom: sy + reach });
    }
    if (sx < -160 || sx > width + 160 || sy < -60 || sy > height + 60) continue;
    const isFocus = node.key === hoverKey || node.key === selectedKey || isCenter;
    const narrow = width < 480;
    const head = truncateLabel(node.label, isFocus ? 30 : narrow ? 20 : 24);
    const showSub = keepBothKeysSet.has(node.key) || (nodes.length <= 24 && k >= 0.6) || k >= 1.05;
    const sub = showSub && node.sublabel ? truncateLabel(node.sublabel, isFocus ? (narrow ? 32 : 46) : narrow ? 20 : 28) : "";
    // A diamond reaches further down than the circle it replaces, and the center wears a ring;
    // the label starts below both.
    const y0 = sy + (connectionNodeShape(node) === "triangle" ? r * 0.84 : shapeExtent(connectionNodeShape(node), r)) + (isCenter ? 15 : 11);
    const headFont = `600 12px ${node.kind === "bill" ? theme.mono : theme.sans}`;
    const subFont = `400 11.5px ${theme.sans}`;
    fontByKey.set(node.key, { headFont, subFont });
    ctx.font = headFont;
    const headW = ctx.measureText(head).width;
    let subW = 0;
    if (sub) {
      ctx.font = subFont;
      subW = ctx.measureText(sub).width;
    }
    labelInputs.push({
      id: node.key,
      x: sx,
      y: y0,
      head,
      headW,
      sub: sub || null,
      subW,
      priority: isCenter ? 3 : node.key === selectedKey ? 2 : node.key === hoverKey ? 1 : 0,
      keepBoth: keepBothKeysSet.has(node.key),
      cy: sy,
      reach: shapeExtent(connectionNodeShape(node), r) + (isCenter ? 5.5 : 0),
    });
  }
  const placedNodeLabels = placeConnectionLabels(labelInputs, nodeCircles, lines, width, height);
  const nodeBoxes: EdgeLabelBox[] = [
    ...nodeCircles,
    ...placedNodeLabels.map((l) => ({ left: l.headBox.x0, right: l.headBox.x1, top: l.headBox.y0, bottom: l.headBox.y1 })),
    ...placedNodeLabels
      .filter((l) => l.subBox !== null)
      .map((l) => ({ left: l.subBox!.x0, right: l.subBox!.x1, top: l.subBox!.y0, bottom: l.subBox!.y1 })),
  ];

  const edgeInputs: EdgeLabelInput[] = [];
  for (const group of groups) {
    for (const edge of group.edges) {
      const text = connectionEdgeLabelText(edge);
      if (!text) continue;
      edgeInputs.push({
        key: connectionEdgeKey(edge),
        from: edge.from,
        to: edge.to,
        text,
        priority: connectionEdgePriority(edge),
        pad: 12,
      });
    }
  }
  ctx.font = `500 11px ${theme.sans}`;
  const edgeLabels = placeEdgeLabels(edgeInputs, sim, view, {
    focusKeys,
    centerKey,
    nodeBoxes,
    measureWidth: (text) => ctx.measureText(text).width,
    forceCenterAlign: true,
    besideLine: true,
    clear: (box) =>
      box.left >= 0 && box.right <= width && box.top >= 0 && box.bottom <= height && !lines.some((s) => segmentHitsBox(s, box)),
  });
  ctx.textBaseline = "middle";
  ctx.lineJoin = "round";
  ctx.lineWidth = 1;
  ctx.globalAlpha = 1;
  for (const label of edgeLabels) {
    drawEdgeLabelPill(ctx, label, {
      surface: theme.surface,
      line: theme.line,
      ink: theme.ink2,
      font: `500 11px ${theme.sans}`,
    });
  }

  // 2. Nodes — the semantic fill never changes; focus/expansion/path use neutral outlines only.
  const pulse = reduceMotion ? 0.5 : 0.45 + 0.55 * (0.5 + 0.5 * Math.sin(now / 260));
  for (let i = 0; i < nodes.length; i++) {
    const node = nodes[i]!;
    const at = sim.get(node.key);
    if (!at) continue;
    const sx = at.x * k + vx;
    const sy = at.y * k + vy;
    if (sx < -pad || sx > width + pad || sy < -pad || sy > height + pad) continue;

    const isCenter = node.key === centerKey;
    const isExp = expanded.has(node.key);
    const isSel = node.key === selectedKey;
    const isHov = node.key === hoverKey;
    const isLoad = loadingKeys.has(node.key);
    const r = connectionScreenRadius(isCenter, k);
    // Rings sit just outside the node's own shape (K-943 shapes reach past the circle).
    const ring = shapeExtent(connectionNodeShape(node), r);

    ctx.globalAlpha = isLoad ? pulse : 1;

    if (isCenter) {
      ctx.beginPath();
      ctx.arc(sx, sy, ring + 4.5, 0, Math.PI * 2);
      ctx.strokeStyle = theme.ink;
      ctx.lineWidth = 2;
      ctx.stroke();
    }

    const fill = connectionNodeFill(node, theme);
    traceNodeShape(ctx, connectionNodeShape(node), sx, sy, r);
    if (connectionNodeHollow(node)) {
      ctx.fillStyle = theme.surface;
      ctx.fill();
      ctx.strokeStyle = fill;
      ctx.lineWidth = 2.25;
      ctx.stroke();
    } else {
      ctx.fillStyle = fill;
      ctx.fill();
      ctx.strokeStyle = theme.surface;
      ctx.lineWidth = 2;
      ctx.stroke();
    }
    ctx.globalAlpha = isLoad ? pulse : 1;

    if (isExp && !isCenter) {
      ctx.beginPath();
      ctx.setLineDash([3, 3]);
      ctx.arc(sx, sy, ring + 3.5, 0, Math.PI * 2);
      ctx.strokeStyle = theme.s3;
      ctx.lineWidth = 1.5;
      ctx.globalAlpha = 0.8;
      ctx.stroke();
      ctx.setLineDash([]);
    }

    if (pinned.has(node.key) && !isSel) {
      ctx.beginPath();
      ctx.setLineDash([2.5, 2.5]);
      ctx.arc(sx, sy, ring + 3.5, 0, Math.PI * 2);
      ctx.strokeStyle = theme.s3;
      ctx.lineWidth = 1.5;
      ctx.globalAlpha = 0.75;
      ctx.stroke();
      ctx.setLineDash([]);
    }

    if (isSel || isHov) {
      ctx.beginPath();
      ctx.arc(sx, sy, ring + 3.5, 0, Math.PI * 2);
      ctx.strokeStyle = theme.ink;
      ctx.lineWidth = isSel ? 2.25 : 1.75;
      ctx.globalAlpha = isSel ? 1 : 0.85;
      ctx.stroke();
    }
    ctx.globalAlpha = isLoad ? pulse : 1;
  }

  // 3. Labels (crisp screen pixels with surface halo, steady on hover). The focus-first culling
  // already ran in the edge-pill pass, so this just draws the labels that survived.
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.lineJoin = "round";
  ctx.lineWidth = 3.5;
  ctx.globalAlpha = 1;
  for (const d of placedNodeLabels) {
    const fonts = fontByKey.get(d.id) ?? { headFont: `600 12px ${theme.sans}`, subFont: `400 11.5px ${theme.sans}` };
    ctx.font = fonts.headFont;
    drawHaloText(ctx, d.head, d.x, d.y, theme.ink, theme.surface);
    if (d.sub) {
      ctx.font = fonts.subFont;
      drawHaloText(ctx, d.sub, d.x, d.y + 14.5, theme.ink2, theme.surface);
    }
  }

  ctx.globalAlpha = 1;
}

/** A label's screen box, in CSS pixels. */
export type LabelBox = { x0: number; x1: number; y0: number; y1: number };

/** True when two label boxes share any area. */
export function boxesOverlap(a: LabelBox, b: LabelBox): boolean {
  return a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
}

/** Label drawing order: the centre, then the selected and hovered records, then the rest as given. */
export function labelOrder(
  nodes: readonly { key: string }[],
  centerKey: string | null | undefined,
  selectedKey: string | null | undefined,
  hoverKey: string | null | undefined,
): number[] {
  const rank = (key: string) => (key === centerKey ? 0 : key === selectedKey ? 1 : key === hoverKey ? 2 : 3);
  return nodes.map((_, i) => i).sort((a, b) => rank(nodes[a]!.key) - rank(nodes[b]!.key) || a - b);
}

/** Cut a label to about `max` characters; the full text stays in the node's link and side panel. */
export function truncateLabel(text: string, max = 24): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length <= max) return clean;
  return `${clean.slice(0, Math.max(1, max - 1)).trimEnd()}…`;
}
