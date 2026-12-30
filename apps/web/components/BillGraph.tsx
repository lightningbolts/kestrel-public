"use client";
// Interactive bill connections graph (K-576, upgraded to Canvas Web/Tree in K-632, decision 0612):
// puts the current bill in the centre, shows connected bills as a live force Web or tidy radial
// Tree on a Retina HTML5 Canvas, supports pan, smooth zoom, drag-to-pin with gentle neighbor
// jiggle, Expand all / Collapse all, and Full screen. Before hydration (and with scripts off) it
// renders the server-built List fallback.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import type { BillGraphData, BillGraphEdgeKind, BillGraphNode } from "@/lib/data/billGraph";
import type { BillGraphOverlay, BillPositionSide } from "@/lib/data/billGraphOverlay";
import {
  BILL_GRAPH_NODE_CAP,
  GRAPH_CENTER,
  capBillGraph,
  mergeBillGraph,
  radialBillLayout,
} from "@/lib/bills/graphView";
import {
  drawBillGraphFrame,
  hitTestBillGraph,
  readBillCanvasTheme,
  type BillCanvasTheme,
} from "@/lib/bills/billCanvas";
import {
  compileLinks,
  coolAlpha,
  fitView,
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
import { organizeLayout } from "@/lib/graph/organize";
import { SegThumb } from "./SegThumb";
import { useSoftNav } from "@/lib/softNav";

const EDGE_LEGEND: { kind: BillGraphEdgeKind; label: string; className: string }[] = [
  { kind: "companion", label: "Companion bill", className: "bill-graph-edge-companion" },
  { kind: "prior_session", label: "Earlier session", className: "bill-graph-edge-prior" },
  { kind: "replaces", label: "Replaces", className: "bill-graph-edge-replaces" },
  { kind: "similar_state", label: "Similar in this state", className: "bill-graph-edge-similar-state" },
  { kind: "policy", label: "Same subject", className: "bill-graph-edge-policy" },
  { kind: "similar_other_state", label: "Similar in other states", className: "bill-graph-edge-similar-other" },
];

const POS_LEGEND: { side: BillPositionSide; label: string }[] = [
  { side: "support", label: "Support" },
  { side: "oppose", label: "Oppose" },
  { side: "none", label: "No position" },
  { side: "untracked", label: "Untracked" },
];

/** An edge's short metric label: "85%" for a similarity edge, nothing for a numberless kind (K-895). */
export function edgeLabel(kind: BillGraphEdgeKind, similarity?: number): string {
  if (kind === "similar_state" || kind === "similar_other_state") {
    return similarity != null ? `${Math.round(similarity * 100)}%` : "";
  }
  return "";
}

type Point = { x: number; y: number };

/**
 * Where an edge's label sits: beside the middle of its line, offset along the line's normal, so the
 * text never lies on the stroke (K-614). The normal is the one pointing up, or right for an edge
 * that is close to vertical.
 */
export function edgeLabelSide(a: Point, b: Point): { dx: number; dy: number; anchor: "start" | "middle" | "end" } {
  const len = Math.hypot(b.x - a.x, b.y - a.y) || 1;
  let nx = -(b.y - a.y) / len;
  let ny = (b.x - a.x) / len;
  if (Math.abs(nx) > 0.9 ? nx < 0 : ny > 0) {
    nx = -nx;
    ny = -ny;
  }
  const anchor = nx > 0.3 ? "start" : nx < -0.3 ? "end" : "middle";
  return { dx: nx * 10, dy: ny * 10 + (ny > 0 ? 12 : -2), anchor };
}

/**
 * The angle of the widest gap between the center's edges, for its label; null when it has no
 * edges (the label then stays above it). An angle is in SVG terms: 0 is right, positive is down.
 */
export function centerLabelAngle(
  center: Point,
  edges: { from: string; to: string }[],
  positions: Map<string, Point>,
  centerId: string,
): number | null {
  const angles = edges
    .filter((e) => e.from === centerId || e.to === centerId)
    .map((e) => positions.get(e.from === centerId ? e.to : e.from))
    .filter((p): p is Point => !!p && (p.x !== center.x || p.y !== center.y))
    .map((p) => Math.atan2(p.y - center.y, p.x - center.x))
    .sort((x, y) => x - y);
  if (angles.length === 0) return null;
  let best = { gap: -1, mid: -Math.PI / 2 };
  for (let i = 0; i < angles.length; i++) {
    const from = angles[i]!;
    const to = i + 1 < angles.length ? angles[i + 1]! : angles[0]! + 2 * Math.PI;
    if (to - from > best.gap) best = { gap: to - from, mid: (from + to) / 2 };
  }
  return best.mid;
}

/**
 * Whether the graph draws as the List. Below 640 px its labels are too small to read, so phones
 * always read the List, and the page hides the Graph/List switch there (K-603).
 */
export function graphStartsAsList(width: number): boolean {
  return width < 640;
}

type Mode = "web" | "tree";
type Gesture =
  | { kind: "pan"; sx: number; sy: number; view: View }
  | { kind: "node"; id: string; sx: number; sy: number; moved: boolean }
  | { kind: "pinch"; dist: number; mid: { x: number; y: number }; view: View };

const DRAG_SLOP = 4;
const DOUBLE_CLICK_MS = 350;
const ZOOM_STEP = 1.35;
const EXPAND_BATCH = 4;

export function BillGraph({
  initial,
  overlay,
  fallback,
}: {
  initial: BillGraphData;
  overlay: BillGraphOverlay | null;
  /** Kept for the panel that passes it; the duplicate "Read this as a list instead" link is gone. */
  listHref?: string;
  fallback: ReactNode;
}) {
  const initialCapped = useMemo(
    () => capBillGraph(initial.centerId, initial.nodes, initial.edges, BILL_GRAPH_NODE_CAP),
    [initial],
  );
  const nav = useSoftNav();
  const [ready, setReady] = useState(false);
  const [reduceMotion, setReduceMotion] = useState(false);
  const [mode, setMode] = useState<Mode>("web");
  const [fullscreen, setFullscreen] = useState(false);
  const [graph, setGraph] = useState<{ nodes: BillGraphNode[]; edges: BillGraphData["edges"]; capped: boolean }>(
    () => initialCapped,
  );
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set([initial.centerId]));
  const [pinned, setPinned] = useState<ReadonlySet<string>>(new Set());
  const [loadingId, setLoadingId] = useState<string | null>(null);
  const [expandingAll, setExpandingAll] = useState(false);
  const [errorNote, setErrorNote] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string>(initial.centerId);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const zoomReadoutRef = useRef<HTMLSpanElement | null>(null);
  const sizeRef = useRef({ w: 900, h: 520, dpr: 1 });
  const themeRef = useRef<BillCanvasTheme>(readBillCanvasTheme(null));

  const sim = useRef(new Map<string, SimNode>());
  const simList = useRef<SimNode[]>([]);
  const compiledLinks = useRef<CompiledLink[]>([]);
  const targets = useRef(new Map<string, { x: number; y: number }>());
  const alpha = useRef(0);
  const raf = useRef(0);
  const dragging = useRef(false);
  const fitted = useRef(false);
  const fitWhenSettled = useRef<"no" | "always">("no");
  const organizeAfter = useRef(false);
  const expandRun = useRef(0);
  const lastMode = useRef(mode);
  const viewRef = useRef<View>({ x: 0, y: 0, k: 1 });
  const viewGoal = useRef<View | null>(null);
  const hoverRef = useRef<string | null>(null);
  const litRef = useRef<Set<string>>(new Set());
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<Gesture | null>(null);
  const lastClick = useRef<{ id: string; at: number } | null>(null);

  const modeRef = useRef(mode);
  modeRef.current = mode;
  const graphRef = useRef(graph);
  graphRef.current = graph;
  const expandedRef = useRef(expandedIds);
  expandedRef.current = expandedIds;
  const pinnedRef = useRef(pinned);
  pinnedRef.current = pinned;
  const loadingRef = useRef(loadingId);
  loadingRef.current = loadingId;
  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;
  const overlayRef = useRef(overlay);
  overlayRef.current = overlay;
  const reduceRef = useRef(reduceMotion);
  reduceRef.current = reduceMotion;

  useEffect(() => {
    setReduceMotion(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false);
    const sync = () => setReady(!graphStartsAsList(window.innerWidth));
    sync();
    const small = window.matchMedia?.("(max-width: 639px)");
    small?.addEventListener?.("change", sync);
    return () => small?.removeEventListener?.("change", sync);
  }, []);

  useEffect(() => {
    expandRun.current += 1;
    setExpandingAll(false);
    setGraph(initialCapped);
    setExpandedIds(new Set([initial.centerId]));
    setPinned(new Set());
    setSelectedId(initial.centerId);
    setErrorNote(null);
    fitted.current = false;
  }, [initial.centerId, initialCapped]);

  const byId = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph.nodes]);
  const centerNode = byId.get(initial.centerId);
  const centerAbbr = centerNode?.abbr ?? "";
  const centerAbbrRef = useRef(centerAbbr);
  centerAbbrRef.current = centerAbbr;

  const recomputeLit = useCallback(() => {
    const h = hoverRef.current;
    const set = new Set<string>();
    if (h) {
      set.add(h);
      for (const e of graphRef.current.edges) {
        if (e.from === h) set.add(e.to);
        if (e.to === h) set.add(e.from);
      }
    }
    litRef.current = set;
  }, []);

  const paintNow = useCallback(
    (now = performance.now()) => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const { w, h, dpr } = sizeRef.current;
      if (w <= 0 || h <= 0) return;
      const v = viewRef.current;
      const readout = zoomReadoutRef.current;
      if (readout) readout.textContent = `${Math.round(v.k * 100)}%`;
      drawBillGraphFrame(ctx, w, h, dpr, {
        centerId: initial.centerId,
        centerAbbr: centerAbbrRef.current,
        view: v,
        theme: themeRef.current,
        nodes: graphRef.current.nodes,
        edges: graphRef.current.edges,
        sim: sim.current,
        overlay: overlayRef.current,
        expanded: expandedRef.current,
        pinned: pinnedRef.current,
        loadingId: loadingRef.current,
        selectedId: selectedRef.current,
        hoverId: hoverRef.current,
        lit: litRef.current,
        edgeText: edgeLabel,
        reduceMotion: reduceRef.current,
        now,
      });
    },
    [initial.centerId],
  );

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
      if (done) viewGoal.current = null;
      else camMoving = true;
    }

    const nearlySettled = modeRef.current === "web" ? alpha.current < 0.08 : !simMoving;
    if (nearlySettled && !dragging.current && !viewGoal.current && fitWhenSettled.current === "always") {
      const { w, h } = sizeRef.current;
      if (w > 0 && h > 0) {
        fitWhenSettled.current = "no";
        viewGoal.current = fitView(list, w, h, 80, sim.current.get(initial.centerId));
        camMoving = true;
      }
    }

    paintNow(now);

    const stillSim = modeRef.current === "web" ? alpha.current > 0 : simMoving;
    const pulseActive = loadingRef.current !== null && !reduceRef.current;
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
    },
    [],
  );

  const fitNow = useCallback(
    (animate: boolean) => {
      const { w, h } = sizeRef.current;
      if (w <= 0 || h <= 0) return;
      const goal = fitView(simList.current, w, h, 80, sim.current.get(initial.centerId));
      if (animate && !reduceRef.current) {
        viewGoal.current = goal;
        kick();
      } else {
        viewGoal.current = null;
        viewRef.current = goal;
        paintNow();
      }
    },
    [initial.centerId, kick, paintNow],
  );

  const organize = useCallback(() => {
    const list = simList.current;
    if (list.length < 3) return;
    for (const n of list) {
      n.fx = null;
      n.fy = null;
    }
    setPinned(new Set());

    if (modeRef.current === "tree") {
      const radial = radialBillLayout(initial.centerId, graphRef.current.nodes, graphRef.current.edges);
      targets.current = new Map();
      for (const node of graphRef.current.nodes) {
        const p = radial.get(node.id);
        if (p) targets.current.set(node.id, { x: p.x - GRAPH_CENTER.x, y: p.y - GRAPH_CENTER.y });
      }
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
      paintNow();
      kick();
      return;
    }

    // Web mode: seed from the deterministic BFS rings, grouped by the edge kind back to the centre.
    const byIdMap = new Map(graphRef.current.nodes.map((b) => [b.id, b]));
    const groupOf = (id: string) => {
      if (id === initial.centerId) return "center";
      const e = graphRef.current.edges.find(
        (edge) => (edge.from === initial.centerId && edge.to === id) || (edge.to === initial.centerId && edge.from === id),
      );
      return e?.kind ?? "other";
    };
    const positions = organizeLayout(
      list.map((n) => ({ id: n.id, r: n.r, group: groupOf(n.id), label: byIdMap.get(n.id)?.identifier ?? n.id })),
      graphRef.current.edges.map((e) => ({ source: e.from, target: e.to })),
      initial.centerId,
    );
    for (const n of list) {
      const p = positions.get(n.id);
      if (p) {
        n.x = p.x;
        n.y = p.y;
        n.vx = 0;
        n.vy = 0;
      }
    }
    alpha.current = 1;
    if (reduceRef.current) {
      const maxTicks = 200;
      for (let i = 0; i < maxTicks && alpha.current > 0; i++) {
        simTickCompiled(list, compiledLinks.current, alpha.current);
        alpha.current = coolAlpha(alpha.current);
      }
      fitNow(false);
    } else {
      fitWhenSettled.current = "always";
    }
    paintNow();
    kick();
  }, [initial.centerId, fitNow, paintNow, kick]);
  const organizeRef = useRef(organize);
  organizeRef.current = organize;

  // Sync simulation nodes when graph topology or mode changes.
  useEffect(() => {
    if (!ready) return;
    const radial = radialBillLayout(initial.centerId, graph.nodes, graph.edges);
    const center = (id: string) => {
      const p = radial.get(id);
      return p ? { x: p.x - GRAPH_CENTER.x, y: p.y - GRAPH_CENTER.y } : null;
    };
    const ids = new Set(graph.nodes.map((n) => n.id));
    for (const id of [...sim.current.keys()]) if (!ids.has(id)) sim.current.delete(id);

    graph.nodes.forEach((node, i) => {
      const r = node.id === initial.centerId ? 14 : 10;
      const have = sim.current.get(node.id);
      if (have) {
        have.r = r;
        return;
      }
      const at = center(node.id) ?? seedNear({ x: 0, y: 0 }, i, 80);
      sim.current.set(node.id, { id: node.id, x: at.x, y: at.y, vx: 0, vy: 0, r, fx: null, fy: null });
    });

    targets.current = new Map();
    for (const node of graph.nodes) {
      const p = center(node.id);
      if (p) targets.current.set(node.id, p);
    }

    const list = [...sim.current.values()];
    simList.current = list;
    const simLinks: SimLink[] = graph.edges.map((e) => ({
      source: e.from,
      target: e.to,
      kind: e.kind === "companion" || e.kind === "replaces" ? "tree" : "ref",
    }));
    compiledLinks.current = compileLinks(list, simLinks);

    const modeChanged = lastMode.current !== mode;
    lastMode.current = mode;
    if (modeChanged && pinnedRef.current.size > 0) {
      for (const n of list) {
        n.fx = null;
        n.fy = null;
      }
      setPinned(new Set());
    }

    if (mode === "web") {
      alpha.current = Math.max(alpha.current, fitted.current ? 0.45 : 1);
      if (!fitted.current || reduceMotion) {
        const maxTicks = reduceMotion ? 200 : 120;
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

    recomputeLit();
    if (!fitted.current) {
      fitted.current = true;
      fitNow(false);
    } else if (modeChanged) {
      fitWhenSettled.current = "always";
    }
    if (organizeAfter.current) {
      organizeAfter.current = false;
      organizeRef.current();
    }
    paintNow();
    kick();
  }, [ready, mode, initial.centerId, graph.nodes, graph.edges, reduceMotion, fitNow, kick, paintNow, recomputeLit]);

  useEffect(() => {
    if (!ready) return;
    paintNow();
    if (loadingId && !reduceRef.current) kick();
  }, [ready, selectedId, pinned, loadingId, overlay, kick, paintNow]);

  useEffect(() => {
    if (ready && fitted.current) requestAnimationFrame(() => fitNow(false));
    if (!fullscreen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFullscreen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullscreen, ready, fitNow]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!ready || !canvas) return;
    const syncTheme = () => {
      themeRef.current = readBillCanvasTheme(canvas);
      paintNow();
    };
    const measure = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.max(1, Math.round(rect.width));
      const h = Math.max(1, Math.round(rect.height));
      if (sizeRef.current.w !== w || sizeRef.current.h !== h || sizeRef.current.dpr !== dpr) {
        const firstMeasure = sizeRef.current.w === 900 && sizeRef.current.h === 520 && !gesture.current;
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
      if (stepped && !reduceRef.current) {
        const base = viewGoal.current ?? viewRef.current;
        viewGoal.current = zoomAt(base, base.k * factor, px, py);
      } else {
        viewGoal.current = null;
        viewRef.current = zoomAt(viewRef.current, viewRef.current.k * factor, px, py);
      }
      kick();
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, [ready, kick]);

  const expandNode = async (node: BillGraphNode) => {
    setSelectedId(node.id);
    setErrorNote(null);
    if (expandedRef.current.has(node.id) || loadingRef.current === node.id || graphRef.current.capped) return;
    setLoadingId(node.id);
    try {
      const res = await fetch(`/api/bills/${encodeURIComponent(node.id)}/graph`);
      if (!res.ok) {
        setErrorNote(`Could not load connections for ${node.identifier}.`);
        return;
      }
      const incoming = (await res.json()) as BillGraphData;
      setGraph((current) => {
        const merged = mergeBillGraph(
          {
            centerId: initial.centerId,
            nodes: current.nodes,
            edges: current.edges,
            relatedAt: initial.relatedAt,
            hasRelations: initial.hasRelations,
            hasRelated: initial.hasRelated,
          },
          incoming,
          BILL_GRAPH_NODE_CAP,
        );
        return { nodes: merged.nodes, edges: merged.edges, capped: current.capped || merged.capped };
      });
      setExpandedIds((old) => new Set(old).add(node.id));
    } catch {
      setErrorNote(`Could not load connections for ${node.identifier}.`);
    } finally {
      setLoadingId(null);
    }
  };

  const expandAll = async () => {
    const run = ++expandRun.current;
    setErrorNote(null);
    const toFetch = graphRef.current.nodes.filter((n) => !expandedRef.current.has(n.id));
    if (toFetch.length === 0 || graphRef.current.capped) return;
    setExpandingAll(true);
    try {
      let failed = 0;
      for (let i = 0; i < toFetch.length; i += EXPAND_BATCH) {
        if (expandRun.current !== run || graphRef.current.capped) return;
        const batch = toFetch.slice(i, i + EXPAND_BATCH);
        const results = await Promise.allSettled(
          batch.map(async (node) => {
            const res = await fetch(`/api/bills/${encodeURIComponent(node.id)}/graph`);
            if (!res.ok) throw new Error(String(res.status));
            return { id: node.id, data: (await res.json()) as BillGraphData };
          }),
        );
        if (expandRun.current !== run) return;
        const expandedNow: string[] = [];
        const incomingList: BillGraphData[] = [];
        for (const r of results) {
          if (r.status === "fulfilled") {
            expandedNow.push(r.value.id);
            incomingList.push(r.value.data);
          } else {
            failed += 1;
          }
        }
        if (incomingList.length > 0) {
          setGraph((current) => {
            let next = current;
            for (const incoming of incomingList) {
              const merged = mergeBillGraph(
                {
                  centerId: initial.centerId,
                  nodes: next.nodes,
                  edges: next.edges,
                  relatedAt: initial.relatedAt,
                  hasRelations: initial.hasRelations,
                  hasRelated: initial.hasRelated,
                },
                incoming,
                BILL_GRAPH_NODE_CAP,
              );
              next = { nodes: merged.nodes, edges: merged.edges, capped: next.capped || merged.capped };
            }
            return next;
          });
          setExpandedIds((old) => {
            const next = new Set(old);
            for (const id of expandedNow) next.add(id);
            return next;
          });
          fitWhenSettled.current = "always";
          organizeAfter.current = true;
        }
      }
      if (failed > 0 && expandRun.current === run) {
        setErrorNote("Some connected bills did not load. Click a bill to try again.");
      }
    } finally {
      if (expandRun.current === run) setExpandingAll(false);
    }
  };

  const collapseAll = () => {
    expandRun.current += 1;
    setExpandingAll(false);
    setErrorNote(null);
    for (const n of simList.current) {
      n.fx = null;
      n.fy = null;
    }
    setPinned(new Set());
    setGraph(initialCapped);
    setExpandedIds(new Set([initial.centerId]));
    setSelectedId(initial.centerId);
    fitWhenSettled.current = "always";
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

  const local = (e: { clientX: number; clientY: number }) => {
    const rect = canvasRef.current!.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  };

  const releaseNode = () => {
    const g = gesture.current;
    if (g?.kind !== "node") return;
    const n = sim.current.get(g.id);
    if (n) {
      if (modeRef.current === "tree") targets.current.set(g.id, { x: n.x, y: n.y });
      n.fx = n.x;
      n.fy = n.y;
      setPinned((old) => (old.has(g.id) ? old : new Set(old).add(g.id)));
      setSelectedId(g.id);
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
    const id = hitTestBillGraph(graphRef.current.nodes, initial.centerId, sim.current, viewRef.current, p.x, p.y);
    gesture.current = id
      ? { kind: "node", id, sx: p.x, sy: p.y, moved: false }
      : { kind: "pan", sx: p.x, sy: p.y, view: viewRef.current };
  };

  const onPointerMove = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const p = local(e);
    const g = gesture.current;
    if (!pointers.current.has(e.pointerId)) {
      if (e.pointerType === "mouse" && !g) {
        const hit = hitTestBillGraph(graphRef.current.nodes, initial.centerId, sim.current, viewRef.current, p.x, p.y);
        if (hit !== hoverRef.current) {
          hoverRef.current = hit;
          recomputeLit();
          if (canvasRef.current) canvasRef.current.style.cursor = hit ? "pointer" : "grab";
          kick();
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
      } else if (!cancelled) {
        const now = Date.now();
        const last = lastClick.current;
        const node = graphRef.current.nodes.find((n) => n.id === g.id);
        if (last && last.id === g.id && now - last.at < DOUBLE_CLICK_MS && node && node.id !== initial.centerId) {
          lastClick.current = null;
          nav(node.path);
        } else {
          lastClick.current = { id: g.id, at: now };
          if (node) void expandNode(node);
        }
      }
    }
    if (pointers.current.size === 0) {
      gesture.current = null;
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
    else return;
    e.preventDefault();
  };

  if (!ready) {
    return (
      <div className="bill-graph-fallback">
        {fallback}
        {initialCapped.capped ? (
          <p className="note">Showing the first {BILL_GRAPH_NODE_CAP} connected bills.</p>
        ) : null}
      </div>
    );
  }

  const selectedNode = byId.get(selectedId) ?? centerNode ?? null;
  const presentKinds = new Set(graph.edges.map((e) => e.kind));
  const legendKinds = EDGE_LEGEND.filter((item) => presentKinds.has(item.kind));
  const canExpandMore = !graph.capped && graph.nodes.some((n) => !expandedIds.has(n.id));
  const canCollapse = expandedIds.size > 1 || pinned.size > 0 || expandingAll;

  return (
    <div className="bill-graph" data-bill-graph>
      <div className="law-web-controls">
        <nav className="seg" aria-label="Graph layout">
          <SegThumb />
          <button type="button" aria-pressed={mode === "web"} onClick={() => setMode("web")}>
            Web
          </button>
          <button type="button" aria-pressed={mode === "tree"} onClick={() => setMode("tree")}>
            Tree
          </button>
        </nav>
        <div className="law-web-expand-group" role="group" aria-label="Expand or collapse connections">
          <button
            type="button"
            className="btn small"
            disabled={!canExpandMore || expandingAll}
            onClick={() => void expandAll()}
          >
            {expandingAll ? "Expanding…" : "Expand all"}
          </button>
          <button type="button" className="btn small" disabled={!canCollapse} onClick={collapseAll}>
            Collapse all
          </button>
        </div>
      </div>
      <p className="note law-web-help" role="status">
        Drag a bill to place it, drag the background to pan, scroll to zoom, click to expand, double-click to open.
        {loadingId ? " Loading connections…" : ""}
        {graph.capped ? ` Showing the first ${BILL_GRAPH_NODE_CAP} connected bills.` : ""}
        {errorNote ? ` ${errorNote}` : ""}
      </p>

      <div className={`law-web-stage${fullscreen ? " fullscreen" : ""}`}>
        <canvas
          ref={canvasRef}
          className="law-web-svg bill-graph-canvas"
          role="application"
          aria-label="Bill connections graph. Plus and minus zoom, arrows move, 0 fits."
          tabIndex={0}
          onKeyDown={onCanvasKey}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerLeave={onPointerLeave}
          onPointerUp={(e) => endPointer(e, false)}
          onPointerCancel={(e) => endPointer(e, true)}
          onLostPointerCapture={(e) => endPointer(e, true)}
        />
        <GraphControls
          zoomReadoutRef={zoomReadoutRef}
          onZoomOut={() => zoomBy(1 / ZOOM_STEP)}
          onZoomIn={() => zoomBy(ZOOM_STEP)}
          onFit={() => fitNow(true)}
          onOrganize={organize}
          onToggleFullscreen={() => setFullscreen((f) => !f)}
          fullscreen={fullscreen}
          canOrganize={graph.nodes.length >= 3}
        />
      </div>

      {selectedNode ? (
        <div className="law-web-detail" aria-live="polite">
          <div className="law-web-detail-name">
            <span className="bill-no">
              {selectedNode.abbr !== centerAbbr ? `${selectedNode.abbr.toUpperCase()} ` : ""}
              {selectedNode.identifier}
            </span>
            <span className="law-web-card-heading">{selectedNode.title}</span>
            <span className="note">{selectedNode.sessionName}</span>
          </div>
          <div className="law-web-detail-actions">
            {pinned.has(selectedNode.id) ? (
              <button type="button" className="btn small" onClick={() => unpinNode(selectedNode.id)}>
                Unpin
              </button>
            ) : null}
            {!expandedIds.has(selectedNode.id) && !graph.capped ? (
              <button type="button" className="btn small" onClick={() => void expandNode(selectedNode)}>
                {loadingId === selectedNode.id ? "Loading…" : "Expand connections"}
              </button>
            ) : null}
            {selectedNode.id !== initial.centerId ? (
              <a href={selectedNode.path} className="btn small primary">
                Open {selectedNode.identifier}
              </a>
            ) : null}
          </div>
        </div>
      ) : null}

      <div className="bill-graph-legends">
        <ul className="bill-graph-legend" aria-label="Connection types">
          {legendKinds.map((item) => (
            <li key={item.kind}>
              <svg width="24" height="10" viewBox="0 0 24 10" aria-hidden="true" className="bill-graph-swatch">
                <line x1="0" y1="5" x2="24" y2="5" className={`bill-graph-edge ${item.className}`} />
              </svg>
              <span>{item.label}</span>
            </li>
          ))}
        </ul>

        {overlay ? (
          <ul className="bill-graph-legend" aria-label="Workspace positions">
            {POS_LEGEND.map((item) => (
              <li key={item.side}>
                <span className={`bill-graph-dot bill-graph-pos-${item.side}`} aria-hidden="true" />
                <span>{item.label}</span>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </div>
  );
}
