"use client";
// The web view (K-562, rebuilt in K-616, Canvas 2D in K-631, decision 0642): the code as a live
// network rendered on a Retina-scaled HTML5 Canvas for locked 60-120fps pan, zoom, and drag with
// zero SVG DOM thrash or label flicker. Scroll or pinch zooms smoothly around the pointer,
// dragging the background pans, and dragging a part pulls it while the rest of the web follows.
// Clicking a part opens its parts in place, read from the server on demand; double-clicking goes
// to the part's own page. "Tree" draws the same parts as a tidy radial tree. With scripts off the
// server's Outline is what the page shows.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent, ReactNode } from "react";
import { displayHeading, type ReferenceEdge } from "@/lib/data/statutes";
import { formatCount, plural } from "@/lib/format";
import { WEB_BILL_CAP, WEB_NODE_CAP, webBillsLabel, webBillsNote, webExpandable, webFilingsNote, type LawSubject, type WebNode } from "@/lib/statutes/views";
import {
  drawWebFrame,
  hitTestWeb,
  readWebTheme,
  screenNodeRadius,
  type WebTheme,
} from "@/lib/statutes/webCanvas";
import {
  compileLinks,
  coolAlpha,
  fitView,
  nodeRadius,
  seedNear,
  simTickCompiled,
  toWorld,
  zoomAt,
  type CompiledLink,
  type SimLink,
  type SimNode,
  type View,
} from "@/lib/statutes/webSim";
import { GraphControls } from "@/lib/graph/GraphControls";
import { LabelGrid } from "@/lib/graph/labelGrid";
import { organizeLayout } from "@/lib/graph/organize";
import { SegThumb } from "./SegThumb";
import { useSoftNav } from "@/lib/softNav";

export type WebBill = { id: string; identifier: string; title: string; path: string; cites: string[] };

const WIDTH = 900;
const HEIGHT = 560;
const CENTER = { x: WIDTH / 2, y: HEIGHT / 2 };
const BILL_CAP = WEB_BILL_CAP;
const BASE_RADIUS = 70;
const DEPTH_GAP = 90;
/** The line a label needs around the circle, so neighbours' boxes never meet. */
const LABEL_THICKNESS = 14;
const LABEL_PAD = 6;
/** How far a label sits beyond its node along the node's angle. */
const LABEL_GAP = 12;

type Pt = { x: number; y: number };

/** The most characters a web label shows; the full heading is in its `<title>`. */
export const WEB_LABEL_CHARS = 24;
/** Above this many nodes the labels show only the cite, so the circle stays readable. */
export const WEB_DENSE_NODES = 24;

export type WebLabel = {
  cite: string;
  text: string;
  x: number;
  y: number;
  /** Degrees, so text runs outward along the node's angle and reads left to right. */
  rotation: number;
  anchor: "start" | "end";
};

export function webLabelText(node: WebNode, dense: boolean): string {
  const full = displayHeading(node.heading)?.replace(/\.$/, "") || node.cite;
  const text = dense ? node.cite : full;
  return text.length > WEB_LABEL_CHARS ? `${text.slice(0, WEB_LABEL_CHARS - 1)}…` : text;
}

/** The full heading, for the label's `<title>` when the visible one is cut or a cite. */
export function webLabelTitle(node: WebNode): string {
  return displayHeading(node.heading)?.replace(/\.$/, "") || node.cite;
}

export function isDenseWeb(nodes: WebNode[]): boolean {
  return nodes.length > WEB_DENSE_NODES;
}

/** The smallest angle between neighbours on a ring; a full turn when there is only one. */
function minAngularGap(angles: number[]): number {
  if (angles.length < 2) return Math.PI * 2;
  const sorted = [...angles].sort((a, b) => a - b);
  let gap = sorted[0]! + Math.PI * 2 - sorted[sorted.length - 1]!;
  for (let i = 1; i < sorted.length; i++) gap = Math.min(gap, sorted[i]! - sorted[i - 1]!);
  return gap;
}

/**
 * The radial tree's points. Angles come from the leaf counts in code order; each ring's radius is
 * then sized from its closest pair of neighbours, so a label there has room for its line. A single
 * root sits in the centre, and each deeper ring sits outside the one before it.
 */
export function radialLayout(
  roots: WebNode[],
  children: Record<string, WebNode[]>,
  expanded: Set<string>,
): Map<string, Pt> {
  const leaves = (node: WebNode): number => {
    const kids = expanded.has(node.cite) ? (children[node.cite] ?? []) : [];
    return kids.length === 0 ? 1 : kids.reduce((n, kid) => n + leaves(kid), 0);
  };
  const total = roots.reduce((n, root) => n + leaves(root), 0) || 1;
  const placed: { cite: string; angle: number; depth: number }[] = [];
  const anglesByDepth = new Map<number, number[]>();
  let cursor = -Math.PI / 2;
  const place = (list: WebNode[], depth: number) => {
    for (const node of list) {
      const span = (leaves(node) / total) * Math.PI * 2;
      const angle = cursor + span / 2;
      placed.push({ cite: node.cite, angle, depth });
      const ring = anglesByDepth.get(depth) ?? [];
      anglesByDepth.set(depth, ring);
      ring.push(angle);
      if (expanded.has(node.cite) && (children[node.cite] ?? []).length > 0) {
        place(children[node.cite]!, depth + 1);
      } else {
        cursor += span;
      }
    }
  };
  place(roots, 0);

  const radii = new Map<number, number>();
  let previous = 0;
  for (const depth of [...anglesByDepth.keys()].sort((a, b) => a - b)) {
    let radius: number;
    if (depth === 0 && roots.length === 1) {
      radius = 0;
    } else {
      const gap = minAngularGap(anglesByDepth.get(depth)!);
      const roomForLabels = (LABEL_THICKNESS + LABEL_PAD) / Math.max(gap, 0.000001);
      radius = Math.max(BASE_RADIUS + depth * DEPTH_GAP, roomForLabels);
      if (depth > 0 && previous > 0) radius = Math.max(radius, previous + DEPTH_GAP);
    }
    radii.set(depth, radius);
    previous = radius;
  }

  const positions = new Map<string, Pt>();
  for (const node of placed) {
    const radius = radii.get(node.depth) ?? 0;
    positions.set(node.cite, {
      x: radius === 0 ? CENTER.x : CENTER.x + Math.cos(node.angle) * radius,
      y: radius === 0 ? CENTER.y : CENTER.y + Math.sin(node.angle) * radius,
    });
  }
  return positions;
}

/**
 * Label anchors around a node: outside it along its angle from the centre, start-anchored on the
 * right half and end-anchored on the left, so no label crosses its node or reads upside down.
 */
export function webLabels(nodes: WebNode[], positions: Map<string, Pt>, dense = isDenseWeb(nodes)): WebLabel[] {
  const labels: WebLabel[] = [];
  for (const node of nodes) {
    const at = positions.get(node.cite);
    if (!at) continue;
    const angle = Math.atan2(at.y - CENTER.y, at.x - CENTER.x);
    const right = Math.cos(angle) >= 0;
    labels.push({
      cite: node.cite,
      text: webLabelText(node, dense),
      x: at.x + Math.cos(angle) * LABEL_GAP,
      y: at.y + Math.sin(angle) * LABEL_GAP,
      rotation: ((right ? angle : angle + Math.PI) * 180) / Math.PI,
      anchor: right ? "start" : "end",
    });
  }
  return labels;
}

function billMatches(bill: WebBill, node: WebNode): boolean {
  return bill.cites.some(
    (cite) => cite === node.cite || cite.startsWith(`${node.cite}.`) || cite.startsWith(`${node.cite} `),
  );
}

/** A part's heading in reading case, without its closing full stop, cut to `max` characters. */
export function webHeading(node: WebNode, max = 36): string {
  const text = (displayHeading(node.heading) ?? "").replace(/\.$/, "");
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

/**
 * The parts drawn: every root, then the parts of each open part whose own node is drawn, the part
 * opened last first, until `cap`. A part the reader just opened always gets its room, however many
 * parts opened earlier hold (K-616). `capped` is true when any part was left out.
 */
export function visibleWeb(
  roots: WebNode[],
  kids: Record<string, WebNode[]>,
  openOrder: readonly string[],
  cap = WEB_NODE_CAP,
): { nodes: WebNode[]; capped: boolean } {
  const nodes: WebNode[] = [];
  const shown = new Set<string>();
  let capped = false;
  for (const root of roots) {
    if (nodes.length >= cap) {
      capped = true;
      break;
    }
    nodes.push(root);
    shown.add(root.cite);
  }
  const pending = [...openOrder].reverse();
  let progress = true;
  while (progress) {
    progress = false;
    for (let i = 0; i < pending.length; i++) {
      const cite = pending[i]!;
      if (!shown.has(cite)) continue;
      pending.splice(i, 1);
      i -= 1;
      progress = true;
      for (const kid of kids[cite] ?? []) {
        if (shown.has(kid.cite)) continue;
        if (nodes.length >= cap) {
          capped = true;
          break;
        }
        nodes.push(kid);
        shown.add(kid.cite);
      }
    }
  }
  return { nodes, capped };
}

export type LabelBox = { id: string; x: number; y: number; w: number; h: number; priority: number; must: boolean };

/**
 * The labels to draw: highest priority first, each only where it overlaps no label already placed,
 * with the chosen part and the part under the pointer first. Boxes are in screen pixels.
 */
export function placeLabels(boxes: LabelBox[], gap = 3): Set<string> {
  const placed = new LabelGrid();
  const out = new Set<string>();
  const sorted = [...boxes].sort((a, b) => Number(b.must) - Number(a.must) || b.priority - a.priority);
  for (const box of sorted) {
    const bounds = { left: box.x, top: box.y, right: box.x + box.w, bottom: box.y + box.h };
    if (placed.hits(bounds)) continue;
    placed.add(bounds, gap);
    out.add(box.id);
  }
  return out;
}

/**
 * Build an `openOrder` that expands visible expandable parts breadth-first until `cap` nodes are
 * shown or nothing else with known children remains. Preserves any already-open cites.
 */
export function expandAllOrder(
  roots: WebNode[],
  kids: Record<string, WebNode[]>,
  existingOrder: readonly string[],
  cap = WEB_NODE_CAP,
): { order: string[]; count: number; capped: boolean } {
  const order = [...existingOrder];
  const openSet = new Set(order);
  const shown = new Set<string>();
  const queue: WebNode[] = [];
  let count = 0;
  let capped = false;
  for (const root of roots) {
    if (count >= cap) {
      capped = true;
      break;
    }
    shown.add(root.cite);
    queue.push(root);
    count += 1;
  }
  let head = 0;
  while (head < queue.length) {
    const node = queue[head++]!;
    if (!webExpandable(node)) continue;
    const childList = kids[node.cite];
    if (!childList || childList.length === 0) continue;
    if (!openSet.has(node.cite)) {
      if (count >= cap) {
        capped = true;
        break;
      }
      openSet.add(node.cite);
      order.push(node.cite);
    }
    for (const kid of childList) {
      if (shown.has(kid.cite)) continue;
      if (count >= cap) {
        capped = true;
        break;
      }
      shown.add(kid.cite);
      queue.push(kid);
      count += 1;
    }
    if (capped) break;
  }
  return { order, count, capped };
}

export type RadialLabelCandidate = {
  id: string;
  /** Screen-space anchor coordinates (world coords * zoom k). */
  sx: number;
  sy: number;
  /** True when the node has open children sitting on an outer ring. */
  hasOpenChildren: boolean;
  priority: number;
  must: boolean;
};

/**
 * Cull crowded radial labels in Tree mode so adjacent labels keep at least `minGap` screen pixels
 * between their anchors. When zoomed out so far that concentric rings sit closer than one label's
 * width (`ringGapPx < 56`), inner expanded parents yield to the outer perimeter unless focused.
 */
export function placeRadialLabels(
  candidates: RadialLabelCandidate[],
  ringGapPx: number,
  minGap = 15,
): Set<string> {
  const out = new Set<string>();
  const placed: { sx: number; sy: number }[] = [];
  const minGap2 = minGap * minGap;
  const hideInner = ringGapPx < 56;
  const sorted = [...candidates].sort((a, b) => Number(b.must) - Number(a.must) || b.priority - a.priority);
  for (const c of sorted) {
    if (!c.must && hideInner && c.hasOpenChildren) continue;
    let clear = true;
    for (let i = 0; i < placed.length; i++) {
      const p = placed[i]!;
      const dx = c.sx - p.sx;
      const dy = c.sy - p.sy;
      if (dx * dx + dy * dy < minGap2) {
        clear = false;
        break;
      }
    }
    if (!clear && !c.must) continue;
    placed.push({ sx: c.sx, sy: c.sy });
    out.add(c.id);
  }
  return out;
}

/** Discrete zoom tier for label density so labels never flicker on every wheel pixel. */
export function zoomTier(k: number): 0 | 1 | 2 {
  if (k >= 1.2) return 2;
  if (k >= 0.72) return 1;
  return 0;
}

/** A small-text character's width in pixels, roughly, for label boxes. */
const LABEL_CHAR_PX = 6.6;

type Mode = "web" | "tree";
type Gesture =
  | { kind: "pan"; sx: number; sy: number; view: View }
  | { kind: "node"; id: string; sx: number; sy: number; moved: boolean }
  | { kind: "pinch"; dist: number; mid: { x: number; y: number }; view: View };

/** A press that moves less than this many pixels is a click, not a drag. */
const DRAG_SLOP = 4;
const DOUBLE_CLICK_MS = 350;
const ZOOM_STEP = 1.35;
/** Below this many parts every label shows; above it, labels show as the reader zooms in. */
const ALL_LABELS_UNDER = 40;
const LABELS_FROM_ZOOM = 1.15;
const WHEEL_SETTLE_MS = 120;
const BULK_CITE_BATCH = 120;
/** Canvas renderer holds far more nodes smoothly so Expand all actually opens the whole code. */
export const WEB_CANVAS_NODE_CAP = 3000;
/** Fit padding for the web: clear of the zoom toolbar above and the line legend below (K-895). */
const WEB_FIT_PAD = { x: 32, top: 80, bottom: 64 } as const;

export function StatuteWeb({
  roots,
  kids: initialKids,
  edges: initialEdges,
  bills,
  billTotal,
  fallback,
  outlineHref,
  abbr,
  session = null,
  subject = "statutes",
  changesHref = "#bills",
}: {
  roots: WebNode[];
  kids: Record<string, WebNode[]>;
  edges: ReferenceEdge[];
  bills: WebBill[];
  /** Every bill that changes this part of the code this session; `bills` holds the newest few. */
  billTotal: number;
  fallback: ReactNode;
  outlineHref: string;
  /** The code's legislature, for reading deeper parts; without it the web shows what the page sent. */
  abbr?: string;
  session?: string | null;
  /** "rules" draws a rule code, with register filings where the statutes have bills (K-1233). */
  subject?: LawSubject;
  /** Where every bill or filing behind the web is listed. */
  changesHref?: string;
}) {
  const rules = subject === "rules";
  const nav = useSoftNav();
  const [ready, setReady] = useState(false);
  const [kids, setKids] = useState(initialKids);
  const [edges, setEdges] = useState(initialEdges);
  const [openOrder, setOpenOrder] = useState<string[]>([]);
  const [loading, setLoading] = useState<ReadonlySet<string>>(new Set());
  const [expandingAll, setExpandingAll] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [pinned, setPinned] = useState<ReadonlySet<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("web");
  const [showBills, setShowBills] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [lastOpened, setLastOpened] = useState<string | null>(null);
  const [reduceMotion, setReduceMotion] = useState(false);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const zoomReadoutRef = useRef<HTMLSpanElement | null>(null);
  const sizeRef = useRef({ w: 900, h: 560, dpr: 1 });
  const themeRef = useRef<WebTheme>(readWebTheme(null));

  // Mutable animation & interaction state kept in refs so pan/zoom/hover/physics cause ZERO React re-renders.
  const sim = useRef(new Map<string, SimNode>());
  const simList = useRef<SimNode[]>([]);
  const compiledLinks = useRef<CompiledLink[]>([]);
  const targets = useRef(new Map<string, { x: number; y: number }>());
  const alpha = useRef(0);
  const raf = useRef(0);
  const dragging = useRef(false);
  const wheelActive = useRef(false);
  const wheelTimer = useRef(0);
  const prefetchTimer = useRef(0);
  const inflightPrefetch = useRef(new Set<string>());
  const fitted = useRef(false);
  const expandRun = useRef(0);
  const fitWhenSettled = useRef<"no" | "always">("no");
  const organizeAfter = useRef(false);
  const focusAfter = useRef<string | null>(null);
  const lastMode = useRef(mode);
  const viewRef = useRef<View>({ x: 0, y: 0, k: 1 });
  const viewGoal = useRef<View | null>(null);
  const hoverRef = useRef<string | null>(null);
  const litRef = useRef<Set<string>>(new Set());
  const labelledRef = useRef<Set<string> | null>(null);
  const radialLabelsRef = useRef<Map<string, WebLabel> | null>(null);
  const radialLabelledRef = useRef<Set<string> | null>(null);
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<Gesture | null>(null);
  const lastClick = useRef<{ id: string; at: number } | null>(null);

  const modeRef = useRef(mode);
  modeRef.current = mode;
  const kidsRef = useRef(kids);
  kidsRef.current = kids;
  const openRef = useRef(openOrder);
  openRef.current = openOrder;
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const lastOpenedRef = useRef(lastOpened);
  lastOpenedRef.current = lastOpened;
  const loadingRef = useRef(loading);
  loadingRef.current = loading;
  const pinnedRef = useRef(pinned);
  pinnedRef.current = pinned;
  const reduceRef = useRef(reduceMotion);
  reduceRef.current = reduceMotion;

  useEffect(() => {
    setReady(true);
    setReduceMotion(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false);
  }, []);

  const expanded = useMemo(() => new Set(openOrder), [openOrder]);
  const hierarchyCap = showBills ? WEB_CANVAS_NODE_CAP - BILL_CAP : WEB_CANVAS_NODE_CAP;
  const { nodes, capped } = useMemo(() => visibleWeb(roots, kids, openOrder, hierarchyCap), [roots, kids, openOrder, hierarchyCap]);
  const byCite = useMemo(() => new Map(nodes.map((node) => [node.cite, node])), [nodes]);
  const expandableSet = useMemo(() => {
    const s = new Set<string>();
    for (const n of nodes) {
      if (webExpandable(n) && kids[n.cite]?.length !== 0) s.add(n.cite);
    }
    return s;
  }, [nodes, kids]);
  const shownBills = useMemo(() => {
    if (!showBills) return [];
    const seen = new Set<string>();
    return bills
      .filter((bill) => {
        if (seen.has(bill.id)) return false;
        const hit = nodes.some((node) => billMatches(bill, node));
        if (hit) seen.add(bill.id);
        return hit;
      })
      .slice(0, BILL_CAP);
  }, [bills, nodes, showBills]);
  const billHost = useMemo(
    () => new Map(shownBills.map((bill) => [bill.id, nodes.find((n) => billMatches(bill, n))?.cite ?? null])),
    [shownBills, nodes],
  );
  const simLinks = useMemo(() => {
    const out: SimLink[] = [];
    for (const node of nodes) {
      if (node.parent && byCite.has(node.parent) && expanded.has(node.parent)) {
        out.push({ source: node.parent, target: node.cite, kind: "tree" });
      }
    }
    for (const edge of edges) {
      if (edge.from !== edge.to && byCite.has(edge.from) && byCite.has(edge.to)) {
        out.push({ source: edge.from, target: edge.to, kind: "ref" });
      }
    }
    for (const bill of shownBills) {
      const host = billHost.get(bill.id);
      if (host) out.push({ source: `bill:${bill.id}`, target: host, kind: "bill" });
    }
    return out;
  }, [nodes, byCite, expanded, edges, shownBills, billHost]);

  const nodesRef = useRef(nodes);
  nodesRef.current = nodes;
  const byCiteRef = useRef(byCite);
  byCiteRef.current = byCite;
  const expandedRef = useRef(expanded);
  expandedRef.current = expanded;
  const expandableRef = useRef(expandableSet);
  expandableRef.current = expandableSet;
  const shownBillsRef = useRef(shownBills);
  shownBillsRef.current = shownBills;
  const simLinksRef = useRef(simLinks);
  simLinksRef.current = simLinks;

  const recomputeLit = useCallback(() => {
    const h = hoverRef.current;
    const set = new Set<string>();
    if (h) {
      set.add(h);
      for (const l of simLinksRef.current) {
        if (l.source === h) set.add(l.target);
        if (l.target === h) set.add(l.source);
      }
    }
    litRef.current = set;
  }, []);

  /** Recompute label visibility sets in screen-scaled space (called only on settle/topology/focus). */
  const recomputeLabels = useCallback(() => {
    const curNodes = nodesRef.current;
    const curByCite = byCiteRef.current;
    const curExpanded = expandedRef.current;
    const curKids = kidsRef.current;
    const k = viewRef.current.k;
    const h = hoverRef.current;
    const sel = selectedRef.current;
    const lit = litRef.current;
    const openedCite = lastOpenedRef.current;

    if (modeRef.current === "tree") {
      const posMap = new Map<string, Pt>();
      for (const n of curNodes) {
        const p = sim.current.get(n.cite);
        if (p) posMap.set(n.cite, { x: p.x + CENTER.x, y: p.y + CENTER.y });
      }
      const rLabels = new Map(
        webLabels(curNodes, posMap).map((label) => [label.cite, { ...label, x: label.x - CENTER.x, y: label.y - CENTER.y }]),
      );
      radialLabelsRef.current = rLabels;
      radialLabelledRef.current = placeRadialLabels(
        curNodes.flatMap((node) => {
          const label = rLabels.get(node.cite);
          if (!label) return [];
          const focus = h === node.cite || sel === node.cite;
          const top = !node.parent || !curByCite.has(node.parent);
          const opened = node.parent === openedCite;
          const hasOpenChildren = curExpanded.has(node.cite) && (curKids[node.cite]?.length ?? 0) > 0;
          return [
            {
              id: node.cite,
              sx: label.x * k,
              sy: label.y * k,
              hasOpenChildren,
              priority: (lit.has(node.cite) ? 300 : 0) + (opened ? 200 : 0) + (top ? 100 : 0),
              must: focus,
            },
          ];
        }),
        DEPTH_GAP * k,
      );
      labelledRef.current = null;
      return;
    }

    const dense = curNodes.length > ALL_LABELS_UNDER;
    const zoomedIn = k >= LABELS_FROM_ZOOM;
    labelledRef.current = placeLabels(
      curNodes.flatMap((node) => {
        const at = sim.current.get(node.cite);
        if (!at) return [];
        const focus = h === node.cite || sel === node.cite;
        const top = !node.parent || !curByCite.has(node.parent);
        const opened = node.parent === openedCite;
        const wanted = !dense || zoomedIn || focus || lit.has(node.cite) || top || opened || at.r >= 12;
        if (!wanted) return [];
        const two = Boolean(node.heading) && (zoomedIn || focus || !dense);
        const chars = Math.max(node.cite.length, two ? webHeading(node, focus ? 60 : 36).length : 0);
        const w = chars * LABEL_CHAR_PX + 4;
        const sx = at.x * k;
        const sy = at.y * k + screenNodeRadius(at.r, k, "web") + 4;
        return [
          {
            id: node.cite,
            x: sx - w / 2,
            y: sy,
            w,
            h: two ? 30 : 15,
            priority: (lit.has(node.cite) ? 300 : 0) + (opened ? 200 : 0) + (top ? 100 : 0) + at.r,
            must: focus,
          },
        ];
      }),
    );
    radialLabelsRef.current = null;
    radialLabelledRef.current = null;
  }, []);

  /** Paint one atomic frame onto the 2D Canvas (< 1 ms). */
  const paintNow = useCallback((now = performance.now()) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const { w, h, dpr } = sizeRef.current;
    if (w <= 0 || h <= 0) return;
    const v = viewRef.current;
    const readout = zoomReadoutRef.current;
    if (readout) readout.textContent = `${Math.round(v.k * 100)}%`;

    const curNodes = nodesRef.current;
    const dense = curNodes.length > ALL_LABELS_UNDER;
    const zoomedIn = v.k >= LABELS_FROM_ZOOM;
    const treeDense = isDenseWeb(curNodes) && !zoomedIn;

    drawWebFrame(ctx, w, h, dpr, {
      mode: modeRef.current,
      view: v,
      theme: themeRef.current,
      nodes: curNodes,
      bills: shownBillsRef.current,
      links: simLinksRef.current,
      sim: sim.current,
      expanded: expandedRef.current,
      expandable: expandableRef.current,
      loading: loadingRef.current,
      pinned: pinnedRef.current,
      selected: selectedRef.current,
      hover: hoverRef.current,
      lit: litRef.current,
      labelled: labelledRef.current,
      radialLabelled: radialLabelledRef.current,
      radialLabels: radialLabelsRef.current,
      webTextFor: (node, focus) => ({
        cite: node.cite,
        sub: node.heading && (zoomedIn || focus || !dense) ? webHeading(node, focus ? 60 : 36) : null,
      }),
      treeTextFor: (node) => webLabelText(node, treeDense),
      zoomedIn,
      reduceMotion: reduceRef.current,
      now,
    });
  }, []);

  // Single coalesced rAF loop: physics, smooth camera glide, loading pulse, and atomic Canvas paint.
  const stepRef = useRef<() => void>(() => {});
  const lastStep = useRef(0);
  stepRef.current = () => {
    raf.current = 0;
    const now = performance.now();
    const dtMs = lastStep.current ? Math.min(64, now - lastStep.current) : 16.7;
    lastStep.current = now;
    const ticks = Math.max(1, Math.min(6, Math.round(dtMs / 16.7)));
    const list = simList.current;
    let simMoving = false;

    if (modeRef.current === "web") {
      if (alpha.current > 0) {
        for (let i = 0; i < ticks && alpha.current > 0; i++) {
          simTickCompiled(list, compiledLinks.current, alpha.current);
          alpha.current = coolAlpha(alpha.current);
        }
        simMoving = true;
      }
    } else {
      for (let i = 0; i < list.length; i++) {
        const n = list[i]!;
        if (n.fx !== null && n.fy !== null) {
          n.x = n.fx;
          n.y = n.fy;
          continue;
        }
        const t = targets.current.get(n.id);
        if (!t) continue;
        const dx = t.x - n.x;
        const dy = t.y - n.y;
        if (Math.abs(dx) + Math.abs(dy) > 0.5) {
          const ease = 1 - Math.exp(-dtMs * 0.014);
          n.x += dx * ease;
          n.y += dy * ease;
          simMoving = true;
        } else if (dx !== 0 || dy !== 0) {
          n.x = t.x;
          n.y = t.y;
        }
      }
    }

    let camMoving = false;
    const goal = viewGoal.current;
    if (goal) {
      const v = viewRef.current;
      const ease = 1 - Math.exp(-dtMs * 0.018);
      const next = {
        x: v.x + (goal.x - v.x) * ease,
        y: v.y + (goal.y - v.y) * ease,
        k: v.k + (goal.k - v.k) * ease,
      };
      const done = Math.abs(goal.x - next.x) + Math.abs(goal.y - next.y) < 0.4 && Math.abs(goal.k - next.k) < 0.0015;
      viewRef.current = done ? goal : next;
      if (done) {
        viewGoal.current = null;
        if (!wheelActive.current) recomputeLabels();
      } else {
        camMoving = true;
      }
    }

    const nearlySettled = modeRef.current === "web" ? alpha.current < 0.08 : !simMoving;
    if (nearlySettled && !dragging.current && !viewGoal.current) {
      const { w, h } = sizeRef.current;
      const focus = focusAfter.current;
      if (w > 0 && h > 0 && focus) {
        focusAfter.current = null;
        // Only gently glide in when currently zoomed out; keep the reader's camera steady if zoomed in.
        if (viewRef.current.k < 0.55) {
          const kidsOf = (kidsRef.current[focus] ?? []).map((k) => sim.current.get(k.cite)).filter((n): n is SimNode => Boolean(n));
          const self = sim.current.get(focus);
          if (self && kidsOf.length > 0) {
            viewGoal.current = fitView([self, ...kidsOf], w, h, 110);
            camMoving = true;
          }
        }
      } else if (w > 0 && h > 0 && fitWhenSettled.current === "always") {
        fitWhenSettled.current = "no";
        viewGoal.current = fitView(list, w, h, modeRef.current === "tree" ? 84 : WEB_FIT_PAD, sim.current.get(roots[0]?.cite ?? ""));
        camMoving = true;
      }
    }

    const stillSim = modeRef.current === "web" ? alpha.current > 0 : simMoving;
    if (!stillSim && simMoving) recomputeLabels();

    paintNow(now);

    const pulseActive = loadingRef.current.size > 0 && !reduceRef.current;
    if (stillSim || camMoving || dragging.current || pulseActive) {
      raf.current = requestAnimationFrame(() => stepRef.current());
    } else {
      lastStep.current = 0;
    }
  };

  const kick = useCallback(() => {
    if (!raf.current) raf.current = requestAnimationFrame(() => stepRef.current());
  }, []);

  useEffect(
    () => () => {
      cancelAnimationFrame(raf.current);
      raf.current = 0;
      if (wheelTimer.current) window.clearTimeout(wheelTimer.current);
      if (prefetchTimer.current) window.clearTimeout(prefetchTimer.current);
    },
    [],
  );

  const fitNow = useCallback(
    (animate: boolean) => {
      const { w, h } = sizeRef.current;
      if (w <= 0 || h <= 0) return;
      const goal = fitView(simList.current, w, h, modeRef.current === "tree" ? 84 : WEB_FIT_PAD, sim.current.get(roots[0]?.cite ?? ""));
      if (animate && !reduceRef.current) {
        viewGoal.current = goal;
        kick();
      } else {
        viewGoal.current = null;
        viewRef.current = goal;
        recomputeLabels();
        paintNow();
      }
    },
    [roots, kick, paintNow, recomputeLabels],
  );

  const organize = useCallback(() => {
    const list = simList.current;
    const curNodes = nodesRef.current;
    if (curNodes.length < 3) return;
    for (const n of list) {
      n.fx = null;
      n.fy = null;
    }
    setPinned(new Set());

    const shown = shownBillsRef.current;
    const hostOf = (bill: WebBill): string | null => {
      for (const node of curNodes) if (billMatches(bill, node)) return node.cite;
      return null;
    };

    if (modeRef.current === "tree") {
      const radial = radialLayout(roots, kidsRef.current, expandedRef.current);
      targets.current = new Map();
      for (const node of curNodes) {
        const p = radial.get(node.cite);
        if (p) targets.current.set(node.cite, { x: p.x - CENTER.x, y: p.y - CENTER.y });
      }
      shown.forEach((bill, i) => {
        const id = `bill:${bill.id}`;
        const host = hostOf(bill);
        const t = host ? targets.current.get(host) : undefined;
        const angle = (i / Math.max(1, shown.length)) * Math.PI * 2;
        if (t) targets.current.set(id, { x: t.x + Math.cos(angle) * 46, y: t.y + Math.sin(angle) * 46 });
      });
      if (reduceRef.current) {
        for (const n of list) {
          const t = targets.current.get(n.id);
          if (t) {
            n.x = t.x;
            n.y = t.y;
          }
        }
      }
      fitNow(true);
      recomputeLabels();
      paintNow();
      kick();
      return;
    }

    const centerId = roots[0]?.cite ?? curNodes[0]?.cite ?? "";
    const { w, h } = sizeRef.current;
    const positions = organizeLayout(
      curNodes.map((node) => ({
        id: node.cite,
        r: nodeRadius(node.sectionCount, node.level === "section"),
        group: node.level,
        label: node.cite,
      })),
      simLinksRef.current.filter((l) => l.kind === "tree"),
      centerId,
      roots.length > 1 ? { forestAspect: w / h } : {},
    );
    for (const node of curNodes) {
      const p = positions.get(node.cite);
      const n = sim.current.get(node.cite);
      if (p && n) {
        n.x = p.x;
        n.y = p.y;
        n.vx = 0;
        n.vy = 0;
      }
    }
    shown.forEach((bill, i) => {
      const id = `bill:${bill.id}`;
      const host = hostOf(bill);
      const at = (host && sim.current.get(host)) || { x: 0, y: 0 };
      const angle = (i / Math.max(1, shown.length)) * Math.PI * 2;
      const n = sim.current.get(id);
      if (n) {
        n.x = at.x + Math.cos(angle) * 30;
        n.y = at.y + Math.sin(angle) * 30;
        n.vx = 0;
        n.vy = 0;
      }
    });
    // A force reheat pulls unrelated titles together through cross-references.
    // Keep the organized geometry until the reader drags or opens another part.
    alpha.current = 0;
    focusAfter.current = null;
    fitWhenSettled.current = "no";
    fitNow(false);
    kick();
  }, [roots, fitNow, paintNow, kick, recomputeLabels]);
  const organizeRef = useRef(organize);
  organizeRef.current = organize;

  // Sync simulation nodes when graph topology or mode changes.
  useEffect(() => {
    if (!ready) return;
    // Only compute radialLayout when in Tree mode or on initial seed; clicking in Web mode skips it.
    const needRadial = mode === "tree" || !fitted.current;
    const radial = needRadial ? radialLayout(roots, kids, expanded) : null;
    const center = (cite: string) => {
      const p = radial?.get(cite);
      return p ? { x: p.x - CENTER.x, y: p.y - CENTER.y } : null;
    };
    const ids = new Set<string>([...nodes.map((n) => n.cite), ...shownBills.map((b) => `bill:${b.id}`)]);
    for (const id of [...sim.current.keys()]) if (!ids.has(id)) sim.current.delete(id);
    const siblings = new Map<string, number>();
    for (const node of nodes) {
      const r = nodeRadius(node.sectionCount, node.level === "section");
      const have = sim.current.get(node.cite);
      if (have) {
        have.r = r;
        continue;
      }
      const parent = node.parent ? sim.current.get(node.parent) : undefined;
      const i = siblings.get(node.parent ?? "") ?? 0;
      siblings.set(node.parent ?? "", i + 1);
      const at = parent && mode === "web" ? seedNear(parent, i, parent.r + 70) : (center(node.cite) ?? seedNear({ x: 0, y: 0 }, i, 60));
      sim.current.set(node.cite, { id: node.cite, x: at.x, y: at.y, vx: 0, vy: 0, r, fx: null, fy: null });
    }
    if (needRadial) {
      targets.current = new Map();
      for (const node of nodes) {
        const p = center(node.cite);
        if (p) targets.current.set(node.cite, p);
      }
    }
    shownBills.forEach((bill, i) => {
      const id = `bill:${bill.id}`;
      const host = billHost.get(bill.id);
      const at = (host && sim.current.get(host)) || { x: 0, y: 0 };
      const angle = (i / Math.max(1, shownBills.length)) * Math.PI * 2;
      const t = host ? targets.current.get(host) : undefined;
      if (t) targets.current.set(id, { x: t.x + Math.cos(angle) * 46, y: t.y + Math.sin(angle) * 46 });
      if (!sim.current.has(id)) {
        sim.current.set(id, { id, x: at.x + Math.cos(angle) * 30, y: at.y + Math.sin(angle) * 30, vx: 0, vy: 0, r: 4, fx: null, fy: null });
      }
    });

    const list = [...sim.current.values()];
    simList.current = list;
    compiledLinks.current = compileLinks(list, simLinks);

    if (mode === "web") {
      alpha.current = Math.max(alpha.current, fitted.current ? 0.5 : 1);
      if (!organizeAfter.current && (!fitted.current || reduceMotion)) {
        const maxTicks = reduceMotion ? 220 : 140;
        for (let i = 0; i < maxTicks && alpha.current > 0; i++) {
          simTickCompiled(list, compiledLinks.current, alpha.current);
          alpha.current = coolAlpha(alpha.current);
        }
      }
    } else if (!fitted.current || reduceMotion) {
      for (const n of list) {
        const t = targets.current.get(n.id);
        if (t) {
          n.x = t.x;
          n.y = t.y;
        }
      }
    }
    const modeChanged = lastMode.current !== mode;
    lastMode.current = mode;
    if (modeChanged && pinnedRef.current.size > 0) {
      for (const n of list) {
        n.fx = null;
        n.fy = null;
      }
      setPinned(new Set());
    }
    recomputeLit();
    if (!fitted.current) {
      fitted.current = true;
      fitNow(false);
      if (alpha.current >= 0.02) fitWhenSettled.current = "always";
    } else if (modeChanged) {
      fitWhenSettled.current = "always";
      recomputeLabels();
    } else {
      recomputeLabels();
    }
    if (organizeAfter.current) {
      organizeAfter.current = false;
      organizeRef.current();
    }
    paintNow();
    kick();
  }, [ready, mode, nodes, shownBills, billHost, simLinks, roots, kids, expanded, reduceMotion, fitNow, kick, paintNow, recomputeLabels, recomputeLit]);

  // Repaint when selection, pins, or loading pulse changes (zero layout/physics restart).
  useEffect(() => {
    if (!ready) return;
    recomputeLabels();
    paintNow();
    if (loading.size > 0 && !reduceRef.current) kick();
  }, [ready, selected, pinned, loading, kick, paintNow, recomputeLabels]);

  // Refit smoothly when toggling full screen, and let Escape exit full screen.
  useEffect(() => {
    if (ready && fitted.current) requestAnimationFrame(() => fitNow(false));
    if (!fullscreen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFullscreen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullscreen, ready, fitNow]);

  // Measure canvas at Retina devicePixelRatio and keep theme tokens synced with light/dark mode.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!ready || !canvas) return;
    const syncTheme = () => {
      themeRef.current = readWebTheme(canvas);
      paintNow();
    };
    const measure = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.max(1, Math.round(rect.width));
      const h = Math.max(1, Math.round(rect.height));
      if (sizeRef.current.w !== w || sizeRef.current.h !== h || sizeRef.current.dpr !== dpr) {
        const firstMeasure = sizeRef.current.w === 900 && sizeRef.current.h === 560 && !gesture.current;
        sizeRef.current = { w, h, dpr };
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        if (firstMeasure && simList.current.length > 0) fitNow(false);
        else paintNow();
      }
    };
    syncTheme();
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(canvas);
    const mo = new MutationObserver(syncTheme);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class", "style"] });
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    mq?.addEventListener?.("change", syncTheme);
    return () => {
      ro.disconnect();
      mo.disconnect();
      mq?.removeEventListener?.("change", syncTheme);
    };
  }, [ready, fitNow, paintNow]);

  // Wheel zoom around the pointer: 1:1 immediate for trackpad, smooth eased glide for mouse wheels.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!ready || !canvas) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const px = e.clientX - rect.left;
      const py = e.clientY - rect.top;
      const pixels = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1);
      const factor = Math.min(1.28, Math.max(0.78, Math.exp(-pixels * (e.ctrlKey ? 0.01 : 0.0022))));
      const stepped = e.deltaMode !== 0 || (!e.ctrlKey && Math.abs(e.deltaY) >= 48);

      if (hoverRef.current !== null) {
        hoverRef.current = null;
        litRef.current = new Set();
      }
      wheelActive.current = true;

      if (stepped && !reduceRef.current) {
        const base = viewGoal.current ?? viewRef.current;
        viewGoal.current = zoomAt(base, base.k * factor, px, py);
      } else {
        viewGoal.current = null;
        viewRef.current = zoomAt(viewRef.current, viewRef.current.k * factor, px, py);
      }

      if (wheelTimer.current) window.clearTimeout(wheelTimer.current);
      wheelTimer.current = window.setTimeout(() => {
        wheelTimer.current = 0;
        wheelActive.current = false;
        recomputeLabels();
        paintNow();
      }, WHEEL_SETTLE_MS);
      kick();
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, [ready, kick, paintNow, recomputeLabels]);

  const nodeFor = (id: string): WebNode | undefined => byCite.get(id);
  const billFor = (id: string): WebBill | undefined =>
    id.startsWith("bill:") ? shownBills.find((b) => `bill:${b.id}` === id) : undefined;

  const fetchChildren = async (stateAbbr: string, cite: string): Promise<{ nodes: WebNode[]; edges: ReferenceEdge[] }> => {
    const params = new URLSearchParams({ cite });
    if (session) params.set("session", session);
    const abbr = stateAbbr;
    const res = await fetch(rules ? `/api/rules/${encodeURIComponent(abbr)}/children?${params}` : `/api/statutes/${encodeURIComponent(abbr)}/children?${params}`);
    if (!res.ok) throw new Error(String(res.status));
    return (await res.json()) as { nodes: WebNode[]; edges: ReferenceEdge[] };
  };

  const fetchChildrenBatch = async (stateAbbr: string, cites: string[]): Promise<Record<string, WebNode[]>> => {
    const params = new URLSearchParams({ cites: cites.join(",") });
    if (session) params.set("session", session);
    const res = await fetch(rules ? `/api/rules/${encodeURIComponent(stateAbbr)}/children?${params}` : `/api/statutes/${encodeURIComponent(stateAbbr)}/children?${params}`);
    if (!res.ok) throw new Error(String(res.status));
    const data = (await res.json()) as { byParent: Record<string, WebNode[]> };
    return data.byParent ?? {};
  };

  const toggle = async (cite: string) => {
    if (openRef.current.includes(cite)) {
      setOpenOrder((old) => old.filter((c) => c !== cite));
      return;
    }
    const node = nodeFor(cite);
    let list = kidsRef.current[cite];
    const partial = list !== undefined && list.length > 0 && node?.children !== undefined && list.length < node.children;
    if ((list === undefined || partial) && abbr) {
      setLoading((old) => new Set(old).add(cite));
      setError(null);
      try {
        const data = await fetchChildren(abbr, cite);
        list = data.nodes;
        setKids((old) => ({ ...old, [cite]: data.nodes }));
        setEdges((old) => {
          const seen = new Set(old.map((e) => `${e.from}>${e.to}`));
          return [...old, ...data.edges.filter((e) => !seen.has(`${e.from}>${e.to}`))];
        });
      } catch {
        setError(`The parts of ${cite} did not load. Click it to try again.`);
        return;
      } finally {
        setLoading((old) => {
          const next = new Set(old);
          next.delete(cite);
          return next;
        });
      }
    }
    if (list && list.length > 0) {
      focusAfter.current = reduceRef.current ? null : cite;
      setLastOpened(cite);
      setOpenOrder((old) => (old.includes(cite) ? old : [...old, cite]));
    }
  };

  const expandAll = async () => {
    const run = ++expandRun.current;
    setError(null);
    focusAfter.current = null;
    let currentKids = { ...kidsRef.current };
    const toFetch = nodes.filter((node) => {
      if (!webExpandable(node)) return false;
      const list = currentKids[node.cite];
      return list === undefined || (list.length > 0 && node.children !== undefined && list.length < node.children);
    });

    if (toFetch.length === 0 || !abbr) {
      const next = expandAllOrder(roots, currentKids, openRef.current, hierarchyCap);
      if (next.order.length !== openRef.current.length) {
        fitWhenSettled.current = "always";
        organizeAfter.current = true;
        setOpenOrder(next.order);
      }
      return;
    }

    // Fetch all missing children in 1 bulk request (or chunks of 120), then apply once atomically.
    setExpandingAll(true);
    try {
      const chunks: string[][] = [];
      for (let i = 0; i < toFetch.length; i += BULK_CITE_BATCH) {
        chunks.push(toFetch.slice(i, i + BULK_CITE_BATCH).map((n) => n.cite));
      }
      const results = await Promise.allSettled(chunks.map((cites) => fetchChildrenBatch(abbr, cites)));
      if (expandRun.current !== run) return;
      const addedKids: Record<string, WebNode[]> = {};
      let failed = 0;
      for (const r of results) {
        if (r.status === "fulfilled") Object.assign(addedKids, r.value);
        else failed += 1;
      }
      currentKids = { ...currentKids, ...addedKids };
      const next = expandAllOrder(roots, currentKids, openRef.current, hierarchyCap);
      fitWhenSettled.current = "always";
      organizeAfter.current = true;
      setKids(currentKids);
      setOpenOrder(next.order);
      if (failed > 0) {
        setError("Some parts did not load. Click any closed part to try again.");
      }
    } finally {
      if (expandRun.current === run) setExpandingAll(false);
    }
  };

  const collapseAll = () => {
    expandRun.current += 1;
    setExpandingAll(false);
    setError(null);
    focusAfter.current = null;
    setLastOpened(null);
    for (const n of simList.current) {
      n.fx = null;
      n.fy = null;
    }
    setPinned(new Set());
    fitWhenSettled.current = "always";
    setOpenOrder([]);
  };

  const unpinNode = (id: string) => {
    const n = sim.current.get(id);
    if (n) {
      n.fx = null;
      n.fy = null;
    }
    setPinned((old) => {
      if (!old.has(id)) return old;
      const next = new Set(old);
      next.delete(id);
      return next;
    });
    if (modeRef.current === "web") alpha.current = Math.max(alpha.current, 0.1);
    kick();
  };

  const open = (id: string) => {
    const href = nodeFor(id)?.href ?? billFor(id)?.path;
    if (href) nav(href);
  };

  const activate = (id: string) => {
    const now = Date.now();
    const last = lastClick.current;
    if (last && last.id === id && now - last.at < DOUBLE_CLICK_MS) {
      lastClick.current = null;
      open(id);
      return;
    }
    lastClick.current = { id, at: now };
    selectedRef.current = id;
    paintNow();
    setSelected(id);
    const node = nodeFor(id);
    if (node && webExpandable(node)) void toggle(id);
  };

  const local = (e: { clientX: number; clientY: number }) => {
    const rect = canvasRef.current!.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  };

  const releaseNode = () => {
    const g = gesture.current;
    if (g?.kind !== "node") return;
    const n = sim.current.get(g.id);
    if (n) {
      if (modeRef.current === "tree") {
        targets.current.set(g.id, { x: n.x, y: n.y });
      }
      // Keep the dragged part pinned exactly where dropped, with a gentle local neighbor settle.
      n.fx = n.x;
      n.fy = n.y;
      setPinned((old) => (old.has(g.id) ? old : new Set(old).add(g.id)));
      setSelected(g.id);
      if (modeRef.current === "web") alpha.current = Math.max(alpha.current, 0.06);
    }
    dragging.current = false;
    kick();
  };

  const onPointerDown = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    const p = local(e);
    pointers.current.set(e.pointerId, p);
    e.currentTarget.setPointerCapture(e.pointerId);
    viewGoal.current = null;
    if (pointers.current.size === 2) {
      releaseNode();
      hoverRef.current = null;
      litRef.current = new Set();
      const [a, b] = [...pointers.current.values()] as [{ x: number; y: number }, { x: number; y: number }];
      gesture.current = {
        kind: "pinch",
        dist: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)),
        mid: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 },
        view: viewRef.current,
      };
      return;
    }
    const id = hitTestWeb(nodesRef.current, shownBillsRef.current, sim.current, viewRef.current, modeRef.current, p.x, p.y);
    gesture.current = id
      ? { kind: "node", id, sx: p.x, sy: p.y, moved: false }
      : { kind: "pan", sx: p.x, sy: p.y, view: viewRef.current };
    if (!id && hoverRef.current !== null) {
      hoverRef.current = null;
      litRef.current = new Set();
      kick();
    }
  };

  const onPointerMove = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const p = local(e);
    const g = gesture.current;
    if (!pointers.current.has(e.pointerId)) {
      // Passive mouse hover: pure Canvas highlight + silent prefetch, ZERO label reshuffle or flash.
      if (e.pointerType === "mouse" && !g && !wheelActive.current) {
        const hit = hitTestWeb(nodesRef.current, shownBillsRef.current, sim.current, viewRef.current, modeRef.current, p.x, p.y);
        if (hit !== hoverRef.current) {
          hoverRef.current = hit;
          recomputeLit();
          if (canvasRef.current) canvasRef.current.style.cursor = hit ? "pointer" : "grab";
          kick();
          if (prefetchTimer.current) {
            window.clearTimeout(prefetchTimer.current);
            prefetchTimer.current = 0;
          }
          if (hit && abbr && !hit.startsWith("bill:") && !inflightPrefetch.current.has(hit)) {
            const node = byCiteRef.current.get(hit);
            const list = kidsRef.current[hit];
            const needsLoad =
              node &&
              webExpandable(node) &&
              (list === undefined || (list.length > 0 && node.children !== undefined && list.length < node.children));
            if (needsLoad) {
              prefetchTimer.current = window.setTimeout(() => {
                prefetchTimer.current = 0;
                if (inflightPrefetch.current.has(hit)) return;
                inflightPrefetch.current.add(hit);
                void fetchChildren(abbr, hit)
                  .then((data) => {
                    kidsRef.current = { ...kidsRef.current, [hit]: data.nodes };
                    setKids((old) => (old[hit] ? old : { ...old, [hit]: data.nodes }));
                    if (data.edges.length > 0) {
                      setEdges((old) => {
                        const seen = new Set(old.map((edge) => `${edge.from}>${edge.to}`));
                        const fresh = data.edges.filter((edge) => !seen.has(`${edge.from}>${edge.to}`));
                        return fresh.length > 0 ? [...old, ...fresh] : old;
                      });
                    }
                  })
                  .catch(() => {})
                  .finally(() => inflightPrefetch.current.delete(hit));
              }, 120);
            }
          }
        }
      }
      return;
    }
    pointers.current.set(e.pointerId, p);
    if (!g) return;
    if (g.kind === "pinch") {
      const [a, b] = [...pointers.current.values()] as [{ x: number; y: number }, { x: number; y: number }];
      if (!a || !b) return;
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const zoomed = zoomAt(g.view, (g.view.k * Math.hypot(a.x - b.x, a.y - b.y)) / g.dist, g.mid.x, g.mid.y);
      viewRef.current = { ...zoomed, x: zoomed.x + mid.x - g.mid.x, y: zoomed.y + mid.y - g.mid.y };
      kick();
      return;
    }
    if (g.kind === "pan") {
      viewRef.current = { ...g.view, x: g.view.x + p.x - g.sx, y: g.view.y + p.y - g.sy };
      kick();
      return;
    }
    if (!g.moved && Math.hypot(p.x - g.sx, p.y - g.sy) < DRAG_SLOP) return;
    if (!g.moved) {
      g.moved = true;
      hoverRef.current = null;
      litRef.current = new Set();
    }
    dragging.current = true;
    const n = sim.current.get(g.id);
    if (!n) return;
    const w = toWorld(viewRef.current, p.x, p.y);
    n.fx = w.x;
    n.fy = w.y;
    if (modeRef.current === "web") alpha.current = Math.max(alpha.current, 0.08);
    kick();
  };

  const onPointerLeave = () => {
    if (prefetchTimer.current) {
      window.clearTimeout(prefetchTimer.current);
      prefetchTimer.current = 0;
    }
    if (gesture.current || hoverRef.current === null) return;
    hoverRef.current = null;
    litRef.current = new Set();
    if (canvasRef.current) canvasRef.current.style.cursor = "grab";
    kick();
  };

  const endPointer = (e: ReactPointerEvent<HTMLCanvasElement>, cancelled: boolean) => {
    if (!pointers.current.has(e.pointerId)) return;
    pointers.current.delete(e.pointerId);
    const g = gesture.current;
    if (g?.kind === "node") {
      if (g.moved) {
        releaseNode();
        recomputeLabels();
      } else if (!cancelled) {
        activate(g.id);
      }
    }
    if (g?.kind === "pan" && !cancelled) {
      const p = local(e);
      if (Math.hypot(p.x - g.sx, p.y - g.sy) < DRAG_SLOP) setSelected(null);
    }
    if (pointers.current.size === 0) {
      const wasPinch = g?.kind === "pinch";
      gesture.current = null;
      if (wasPinch) {
        recomputeLabels();
        kick();
      }
    } else if (g?.kind === "pinch") {
      const [rest] = [...pointers.current.values()] as [{ x: number; y: number }];
      gesture.current = { kind: "pan", sx: rest.x, sy: rest.y, view: viewRef.current };
    }
  };

  const zoomBy = (factor: number) => {
    const { w, h } = sizeRef.current;
    if (w <= 0 || h <= 0) return;
    const base = viewGoal.current ?? viewRef.current;
    const goal = zoomAt(base, base.k * factor, w / 2, h / 2);
    if (reduceRef.current) {
      viewGoal.current = null;
      viewRef.current = goal;
      recomputeLabels();
      paintNow();
    } else {
      viewGoal.current = goal;
      kick();
    }
  };

  const onCanvasKey = (e: ReactKeyboardEvent<HTMLCanvasElement>) => {
    const pan = (dx: number, dy: number) => {
      viewGoal.current = null;
      viewRef.current = { ...viewRef.current, x: viewRef.current.x + dx, y: viewRef.current.y + dy };
      paintNow();
    };
    if (e.key === "+" || e.key === "=") zoomBy(ZOOM_STEP);
    else if (e.key === "-" || e.key === "_") zoomBy(1 / ZOOM_STEP);
    else if (e.key === "0") fitNow(true);
    else if (e.key === "o" || e.key === "O") organize();
    else if (e.key === "ArrowLeft") pan(60, 0);
    else if (e.key === "ArrowRight") pan(-60, 0);
    else if (e.key === "ArrowUp") pan(0, 60);
    else if (e.key === "ArrowDown") pan(0, -60);
    else if (e.key === "Escape") setSelected(null);
    else return;
    e.preventDefault();
  };

  const hasExpandable = expandableSet.size > 0;
  const canExpandMore = useMemo(() => {
    if (!hasExpandable || capped) return false;
    return nodes.some((n) => expandableSet.has(n.cite) && !expanded.has(n.cite));
  }, [hasExpandable, capped, nodes, expandableSet, expanded]);

  const chosen = selected ? (nodeFor(selected) ?? null) : null;
  const chosenBill = selected ? (billFor(selected) ?? null) : null;
  const hasRefLinks = mode === "web" && simLinks.some((l) => l.kind === "ref");

  // The server sends the whole frame, so the page keeps its height when the drawing starts; a browser
  // with scripts off hides the frame (dashboards.css) and reads the outline.
  return (
    <div className="law-web" data-law-web={ready ? "" : undefined}>
      <noscript>
        <div className="law-web-fallback">{fallback}</div>
      </noscript>
      <div className="law-web-controls">
        <nav className="seg" aria-label="Web layout">
          <SegThumb />
          <button type="button" aria-pressed={mode === "web"} onClick={() => setMode("web")}>
            Web
          </button>
          <button type="button" aria-pressed={mode === "tree"} onClick={() => setMode("tree")}>
            Tree
          </button>
        </nav>
        {hasExpandable ? (
          <div className="law-web-expand-group" role="group" aria-label="Expand or collapse parts">
            <button
              type="button"
              className="btn small"
              disabled={!canExpandMore || expandingAll}
              onClick={() => void expandAll()}
            >
              {expandingAll ? "Expanding…" : "Expand all"}
            </button>
            <button
              type="button"
              className="btn small"
              disabled={openOrder.length === 0 && !expandingAll}
              onClick={collapseAll}
            >
              Collapse all
            </button>
          </div>
        ) : null}
        <label className="law-bills-toggle">
          <input type="checkbox" checked={showBills} onChange={(e) => {
            // The new dots push the parts apart, so the view follows once they rest.
            fitWhenSettled.current = "always";
            setShowBills(e.target.checked);
          }} />
          {rules ? <span>{billTotal > 0 ? `Filings (${formatCount(billTotal)})` : "Filings"}</span> : <span>{webBillsLabel(billTotal)}</span>}
        </label>
      </div>
      <p className="note law-web-help">
        Drag a part to place it, drag the background to pan, scroll to zoom, click to expand, double-click to open.
      </p>
      <div className={`law-web-stage${fullscreen ? " fullscreen" : ""}`}>
        <canvas
          ref={canvasRef}
          className="law-web-svg"
          role="application"
          aria-label="Web of the code. Plus and minus zoom, arrows move, 0 fits."
          tabIndex={0}
          onKeyDown={onCanvasKey}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerLeave={onPointerLeave}
          onPointerUp={(e) => endPointer(e, false)}
          onPointerCancel={(e) => endPointer(e, true)}
          onLostPointerCapture={(e) => endPointer(e, true)}
        />
        {ready ? null : <p className="note law-web-wait" aria-hidden="true">Drawing the web…</p>}
        <GraphControls
          zoomReadoutRef={zoomReadoutRef}
          onZoomOut={() => zoomBy(1 / ZOOM_STEP)}
          onZoomIn={() => zoomBy(ZOOM_STEP)}
          onFit={() => fitNow(true)}
          onOrganize={organize}
          onToggleFullscreen={() => setFullscreen((f) => !f)}
          fullscreen={fullscreen}
          canOrganize={nodes.length >= 3}
        />
        {hasRefLinks || showBills || openOrder.length > 0 ? (
          <div className="law-web-key" aria-hidden="true">
            {openOrder.length > 0 ? (
              <span className="law-web-key-item">
                <span className="law-web-key-line law-web-key-tree" />
                Hierarchy
              </span>
            ) : null}
            {hasRefLinks ? (
              <span className="law-web-key-item">
                <span className="law-web-key-line law-web-key-ref" />
                Cross-reference
              </span>
            ) : null}
            {showBills ? (
              <span className="law-web-key-item">
                <span className="law-web-key-line law-web-key-bill" />
                {rules ? "Filing" : "Bill"}
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
      <div className="law-web-detail" aria-live="polite">
        {chosen ? (
          <>
            <div className="law-web-detail-name">
              <span className="law-web-card-cite">{chosen.cite}</span>
              {chosen.heading ? <span className="law-web-card-heading">{webHeading(chosen, 120)}</span> : null}
              <span className="note">
                {chosen.level === "section"
                  ? "Section, "
                  : chosen.sectionCount > 0
                    ? `${plural(chosen.sectionCount, "section")}, `
                    : ""}
                {chosen.bills > 0 ? (
                  <a href={`${chosen.href}${rules ? "#rule-filings" : "#bills"}`}>{plural(chosen.bills, rules ? "filing" : "bill")}</a>
                ) : (
                  rules ? "no filings on file" : "no bills this session"
                )}
              </span>
            </div>
            <div className="law-web-detail-actions">
              {pinned.has(chosen.cite) ? (
                <button type="button" className="btn small" onClick={() => unpinNode(chosen.cite)}>
                  Unpin
                </button>
              ) : null}
              {webExpandable(chosen) && kids[chosen.cite]?.length !== 0 ? (
                <button type="button" className="btn small" onClick={() => void toggle(chosen.cite)}>
                  {loading.has(chosen.cite) ? "Loading…" : expanded.has(chosen.cite) ? "Hide its parts" : "Show its parts"}
                </button>
              ) : null}
              <a className="btn small primary" href={chosen.href}>
                Open this {chosen.word ?? chosen.level}
              </a>
            </div>
          </>
        ) : chosenBill ? (
          <>
            <div className="law-web-detail-name">
              <span className="law-web-card-cite">{chosenBill.identifier}</span>
              <span className="law-web-card-heading">{chosenBill.title}</span>
            </div>
            <div className="law-web-detail-actions">
              <a className="btn small primary" href={chosenBill.path}>
                Open this {rules ? "filing" : "bill"}
              </a>
            </div>
          </>
        ) : (
          <p className="note m-0">Click a part to see its sections and {rules ? "filings" : "bills"} here.</p>
        )}
      </div>
      {error ? (
        <p className="note" role="alert">
          {error}
        </p>
      ) : null}
      <p className="note" role="status">
        {`${formatCount(nodes.length)} ${nodes.length === 1 ? "part" : "parts"} shown.`}
        {capped ? ` The web holds ${formatCount(WEB_CANVAS_NODE_CAP)} parts at once; hide a part's parts to open another.` : ""}
        {showBills && webBillsNote(shownBills.length, billTotal) ? (
          <>
            {" "}
            {rules ? webFilingsNote(shownBills.length, billTotal) : webBillsNote(shownBills.length, billTotal)}{" "}
            <a href={changesHref}>{changesHref.startsWith("#") ? "The list below has every one" : "See every filing"}</a>.
          </>
        ) : null}{" "}
        <a href={outlineHref}>Read this as an outline instead</a>.
      </p>
    </div>
  );
}
