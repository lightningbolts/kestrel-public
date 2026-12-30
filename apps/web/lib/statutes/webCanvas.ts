// Canvas 2D renderer and hit-testing for the interactive law web (K-631).
// Drawing 300 nodes, 600 edges, and labels on a Retina-scaled Canvas takes < 1 ms per frame with
// zero DOM mutations, zero SVG re-rasterization, and zero hover/zoom flicker.
import { placeNodeLabels, type NodeLabelInput } from "@/lib/graph/nodeLabels";
import type { WebBill, WebLabel } from "@/components/StatuteWeb";
import type { WebNode } from "@/lib/statutes/views";
import type { SimLink, SimNode, View } from "@/lib/statutes/webSim";

export type WebTheme = {
  surface: string;
  line: string;
  lineStrong: string;
  ink: string;
  ink2: string;
  muted: string;
  navy: string;
  s2: string;
  s3: string;
  sans: string;
};

const FALLBACK_THEME: WebTheme = {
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
};

/** Read the current light/dark CSS tokens from the canvas element once per mount or theme change. */
export function readWebTheme(el: Element | null): WebTheme {
  const tokens = readThemeTokens(el);
  const pick = (name: string, fallback: string) => tokens[name] || fallback;
  return {
    surface: pick("--surface", FALLBACK_THEME.surface),
    line: pick("--line", FALLBACK_THEME.line),
    lineStrong: pick("--line-strong", FALLBACK_THEME.lineStrong),
    ink: pick("--ink", FALLBACK_THEME.ink),
    ink2: pick("--ink-2", FALLBACK_THEME.ink2),
    muted: pick("--muted", FALLBACK_THEME.muted),
    navy: pick("--navy", FALLBACK_THEME.navy),
    s2: pick("--s2", FALLBACK_THEME.s2),
    s3: pick("--s3", FALLBACK_THEME.s3),
    sans: pick("--sans", FALLBACK_THEME.sans),
  };
}

/** The CSS custom properties the shared canvas reads, read in a single getComputedStyle pass. */
const THEME_TOKEN_NAMES = [
  "--surface",
  "--line",
  "--line-strong",
  "--ink",
  "--ink-2",
  "--muted",
  "--navy",
  "--amber",
  "--s1",
  "--s2",
  "--s3",
  "--dem",
  "--rep",
  "--ind",
  "--sans",
  "--mono",
] as const;

/**
 * Read the raw light/dark tokens from an element for any canvas surface (the law web, the bill
 * graph, or the connections graph). Returns an empty object when there is no element or window.
 * `readWebTheme` and the connections theme reader both build on this so the two never drift apart.
 */
export function readThemeTokens(el: Element | null): Record<string, string> {
  if (!el || typeof window === "undefined") return {};
  const cs = window.getComputedStyle(el);
  const out: Record<string, string> = {};
  for (const name of THEME_TOKEN_NAMES) {
    const value = cs.getPropertyValue(name).trim();
    if (value) out[name] = value;
  }
  return out;
}

/** A node's radius in screen pixels: grows gently with zoom and never drops below 4 px. */
export function screenNodeRadius(r: number, k: number, mode: "web" | "tree"): number {
  const base = mode === "tree" ? Math.min(r, 6) : r;
  return Math.max(base * Math.min(1.6, Math.max(0.35, Math.sqrt(k))), 4);
}

/** Find the topmost node or bill under screen coordinates (px, py) with a forgiving click radius. */
export function hitTestWeb(
  nodes: readonly WebNode[],
  bills: readonly WebBill[],
  sim: ReadonlyMap<string, SimNode>,
  view: View,
  mode: "web" | "tree",
  px: number,
  py: number,
): string | null {
  let bestId: string | null = null;
  let bestDist2 = Infinity;

  for (let i = bills.length - 1; i >= 0; i--) {
    const id = `bill:${bills[i]!.id}`;
    const at = sim.get(id);
    if (!at) continue;
    const sx = at.x * view.k + view.x;
    const sy = at.y * view.k + view.y;
    const dx = px - sx;
    const dy = py - sy;
    const hitR = 12;
    const d2 = dx * dx + dy * dy;
    if (d2 <= hitR * hitR && d2 < bestDist2) {
      bestDist2 = d2;
      bestId = id;
    }
  }

  for (let i = nodes.length - 1; i >= 0; i--) {
    const cite = nodes[i]!.cite;
    const at = sim.get(cite);
    if (!at) continue;
    const sx = at.x * view.k + view.x;
    const sy = at.y * view.k + view.y;
    const dx = px - sx;
    const dy = py - sy;
    const r = screenNodeRadius(at.r, view.k, mode);
    const hitR = Math.max(r + 7, 14);
    const d2 = dx * dx + dy * dy;
    if (d2 <= hitR * hitR && d2 < bestDist2) {
      bestDist2 = d2;
      bestId = cite;
    }
  }

  return bestId;
}

/**
 * Find the topmost node under screen coordinates (px, py) with a forgiving click radius. Shared by
 * the law web's hit test and the connections graph's, so both agree on the same rounding rules.
 * `radiusOf` returns each id's drawn radius; `pad` and `minHit` widen the click target.
 */
export function hitTestNodeAt(
  ids: readonly string[],
  radiusOf: (id: string) => number,
  pad: number,
  minHit: number,
  sim: ReadonlyMap<string, SimNode>,
  view: View,
  px: number,
  py: number,
): string | null {
  let bestId: string | null = null;
  let bestDist2 = Infinity;
  for (let i = ids.length - 1; i >= 0; i--) {
    const id = ids[i]!;
    const at = sim.get(id);
    if (!at) continue;
    const sx = at.x * view.k + view.x;
    const sy = at.y * view.k + view.y;
    const dx = px - sx;
    const dy = py - sy;
    const hitR = Math.max(radiusOf(id) + pad, minHit);
    const d2 = dx * dx + dy * dy;
    if (d2 <= hitR * hitR && d2 < bestDist2) {
      bestDist2 = d2;
      bestId = id;
    }
  }
  return bestId;
}

/**
 * Draw one canvas text label with the shared surface halo (crisp screen pixels, steady on hover).
 * The caller sets `ctx.lineWidth`/`ctx.lineJoin`/`ctx.textBaseline`/`ctx.textAlign` once, then calls
 * this per label so the law web, the bill graph, and the connections graph all render text alike.
 */
export function drawHaloText(
  ctx: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  fill: string,
  halo: string,
): void {
  ctx.strokeStyle = halo;
  ctx.strokeText(text, x, y);
  ctx.fillStyle = fill;
  ctx.fillText(text, x, y);
}

export type WebDrawState = {
  mode: "web" | "tree";
  view: View;
  theme: WebTheme;
  nodes: readonly WebNode[];
  bills: readonly WebBill[];
  links: readonly SimLink[];
  sim: ReadonlyMap<string, SimNode>;
  expanded: ReadonlySet<string>;
  expandable: ReadonlySet<string>;
  loading: ReadonlySet<string>;
  pinned?: ReadonlySet<string>;
  selected: string | null;
  hover: string | null;
  lit: ReadonlySet<string>;
  labelled: ReadonlySet<string> | null;
  radialLabelled: ReadonlySet<string> | null;
  radialLabels: ReadonlyMap<string, WebLabel> | null;
  webTextFor: (node: WebNode, focus: boolean) => { cite: string; sub: string | null };
  treeTextFor: (node: WebNode) => string;
  zoomedIn: boolean;
  reduceMotion: boolean;
  now: number;
};

/** Paint one complete frame of the law web onto a 2D canvas at device pixel ratio. */
export function drawWebFrame(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  dpr: number,
  state: WebDrawState,
): void {
  const {
    mode,
    view,
    theme,
    nodes,
    bills,
    links,
    sim,
    expanded,
    expandable,
    loading,
    pinned,
    selected,
    hover,
    labelled,
    radialLabelled,
    radialLabels,
    webTextFor,
    treeTextFor,
    zoomedIn,
    reduceMotion,
    now,
  } = state;

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const k = view.k;
  const vx = view.x;
  const vy = view.y;
  const hasHover = hover !== null;
  const pad = 40;

  // 1. Edges: keep the whole graph calm and steady on hover (no screen-wide dimming flash);
  //    draw hovered edges highlighted cleanly on top.
  const drawEdgePass = (kind: SimLink["kind"], hotOnly: boolean) => {
    ctx.beginPath();
    let count = 0;
    for (let i = 0; i < links.length; i++) {
      const l = links[i]!;
      if (l.kind !== kind) continue;
      if (kind === "ref" && mode !== "web") continue;
      const isHot = hasHover && (l.source === hover || l.target === hover);
      if (hotOnly && !isHot) continue;
      if (!hotOnly && isHot) continue;
      const a = sim.get(l.source);
      const b = sim.get(l.target);
      if (!a || !b) continue;
      const ax = a.x * k + vx;
      const ay = a.y * k + vy;
      const bx = b.x * k + vx;
      const by = b.y * k + vy;
      if ((ax < -pad && bx < -pad) || (ax > width + pad && bx > width + pad)) continue;
      if ((ay < -pad && by < -pad) || (ay > height + pad && by > height + pad)) continue;
      ctx.moveTo(ax, ay);
      ctx.lineTo(bx, by);
      count++;
    }
    if (count === 0) return;
    ctx.setLineDash(kind === "bill" ? [3, 3] : []);
    if (hotOnly) {
      ctx.strokeStyle = theme.navy;
      ctx.lineWidth = 2;
      ctx.globalAlpha = 1;
    } else {
      ctx.strokeStyle = kind === "ref" ? theme.s3 : kind === "bill" ? theme.muted : theme.lineStrong;
      ctx.lineWidth = kind === "ref" ? 1.35 : kind === "bill" ? 1 : 1.25;
      ctx.globalAlpha = kind === "ref" ? 0.42 : 0.85;
    }
    ctx.stroke();
  };

  if (mode === "web") drawEdgePass("ref", false);
  drawEdgePass("tree", false);
  drawEdgePass("bill", false);
  if (hasHover) {
    if (mode === "web") drawEdgePass("ref", true);
    drawEdgePass("tree", true);
    drawEdgePass("bill", true);
  }
  ctx.setLineDash([]);

  // 2. Nodes
  const pulse = reduceMotion ? 0.5 : 0.45 + 0.55 * (0.5 + 0.5 * Math.sin(now / 260));
  for (let i = 0; i < nodes.length; i++) {
    const node = nodes[i]!;
    const at = sim.get(node.cite);
    if (!at) continue;
    const sx = at.x * k + vx;
    const sy = at.y * k + vy;
    if (sx < -pad || sx > width + pad || sy < -pad || sy > height + pad) continue;

    const r = screenNodeRadius(at.r, k, mode);
    const isOpen = expanded.has(node.cite);
    const isExp = expandable.has(node.cite);
    const isSel = selected === node.cite;
    const isHov = hover === node.cite;
    const isLoad = loading.has(node.cite);

    ctx.globalAlpha = isLoad ? pulse : 1;

    ctx.beginPath();
    ctx.arc(sx, sy, r, 0, Math.PI * 2);
    if (isOpen) {
      ctx.fillStyle = theme.navy;
      ctx.strokeStyle = theme.surface;
      ctx.lineWidth = 2;
    } else if (node.level === "section") {
      ctx.fillStyle = theme.muted;
      ctx.strokeStyle = theme.surface;
      ctx.lineWidth = 1.5;
    } else if (isHov) {
      ctx.fillStyle = theme.s3;
      ctx.strokeStyle = theme.navy;
      ctx.lineWidth = 2;
    } else {
      ctx.fillStyle = theme.s2;
      ctx.strokeStyle = isExp ? theme.navy : theme.surface;
      ctx.lineWidth = 1.5;
    }
    ctx.fill();
    if (isExp && !isOpen && !isHov) {
      ctx.globalAlpha = 0.45;
      ctx.stroke();
      ctx.globalAlpha = isLoad ? pulse : 1;
    } else {
      ctx.stroke();
    }

    if (pinned?.has(node.cite) && !isSel) {
      ctx.beginPath();
      ctx.setLineDash([2.5, 2.5]);
      ctx.arc(sx, sy, r + 3, 0, Math.PI * 2);
      ctx.strokeStyle = theme.navy;
      ctx.lineWidth = 1.5;
      ctx.globalAlpha = 0.75;
      ctx.stroke();
      ctx.setLineDash([]);
    }

    if (isSel || isHov) {
      ctx.beginPath();
      ctx.arc(sx, sy, r + 3, 0, Math.PI * 2);
      ctx.strokeStyle = theme.navy;
      ctx.lineWidth = isSel ? 2.25 : 1.75;
      ctx.globalAlpha = isSel ? 1 : 0.85;
      ctx.stroke();
    }
  }

  // 3. Bills
  for (let i = 0; i < bills.length; i++) {
    const bill = bills[i]!;
    const id = `bill:${bill.id}`;
    const at = sim.get(id);
    if (!at) continue;
    const sx = at.x * k + vx;
    const sy = at.y * k + vy;
    if (sx < -pad || sx > width + pad || sy < -pad || sy > height + pad) continue;
    ctx.globalAlpha = 1;
    ctx.beginPath();
    ctx.arc(sx, sy, 4.5, 0, Math.PI * 2);
    ctx.fillStyle = theme.muted;
    ctx.strokeStyle = theme.surface;
    ctx.lineWidth = 1.25;
    ctx.fill();
    ctx.stroke();
    if (selected === id || hover === id) {
      ctx.beginPath();
      ctx.arc(sx, sy, 7.5, 0, Math.PI * 2);
      ctx.strokeStyle = theme.navy;
      ctx.lineWidth = 2;
      ctx.stroke();
    }
  }

  // 4. Labels (drawn in crisp screen pixels with surface halo — steady on hover, focused label on top).
  ctx.lineJoin = "round";
  ctx.lineWidth = 3.5;
  ctx.strokeStyle = theme.surface;
  ctx.textBaseline = "middle";
  ctx.globalAlpha = 1;

  if (mode === "tree" && radialLabels && radialLabelled) {
    ctx.font = `500 12px ${theme.sans}`;
    for (let i = 0; i < nodes.length; i++) {
      const node = nodes[i]!;
      const isFocus = hover === node.cite || selected === node.cite;
      if (!isFocus && !radialLabelled.has(node.cite)) continue;
      const label = radialLabels.get(node.cite);
      const at = sim.get(node.cite);
      if (!label || !at) continue;
      const r = screenNodeRadius(at.r, k, "tree");
      const angle = Math.atan2(label.y - at.y, label.x - at.x);
      const sx = at.x * k + vx + Math.cos(angle) * (r + 7);
      const sy = at.y * k + vy + Math.sin(angle) * (r + 7);
      if (sx < -180 || sx > width + 180 || sy < -180 || sy > height + 180) continue;
      ctx.save();
      ctx.translate(sx, sy);
      ctx.rotate((label.rotation * Math.PI) / 180);
      ctx.textAlign = label.anchor === "end" ? "right" : "left";
      ctx.font = `${isFocus ? "600" : "500"} 12px ${theme.sans}`;
      const text = treeTextFor(node);
      ctx.strokeText(text, 0, 0);
      ctx.fillStyle = theme.ink;
      ctx.fillText(text, 0, 0);
      ctx.restore();
    }
  } else if (mode === "web" && labelled) {
    ctx.textAlign = "center";
    // Recheck the actual glyph widths on this frame, including the optional bill overlay.
    const inputs: NodeLabelInput[] = [];
    const headFont = `600 12px ${theme.sans}`;
    const subFont = `400 11.5px ${theme.sans}`;
    const billFont = `600 11.5px ${theme.sans}`;
    for (const node of nodes) {
      const id = node.cite;
      const focus = hover === id || selected === id;
      if (!focus && !labelled.has(id)) continue;
      const at = sim.get(id);
      if (!at) continue;
      const x = at.x * k + vx;
      const y = at.y * k + vy + screenNodeRadius(at.r, k, "web") + 10;
      if (x < -160 || x > width + 160 || y < -60 || y > height + 60) continue;
      const { cite, sub } = webTextFor(node, focus);
      ctx.font = headFont;
      const headW = ctx.measureText(cite).width;
      ctx.font = subFont;
      inputs.push({ id, x, y, head: cite, headW, sub, subW: sub ? ctx.measureText(sub).width : 0,
        priority: focus ? 100 : at.r, keepBoth: focus });
    }
    ctx.font = billFont;
    for (const bill of bills) {
      const id = `bill:${bill.id}`;
      const focus = hover === id || selected === id;
      const at = sim.get(id);
      if (!at || (!zoomedIn && !focus)) continue;
      inputs.push({ id, x: at.x * k + vx, y: at.y * k + vy - 11, head: bill.identifier,
        headW: ctx.measureText(bill.identifier).width, sub: null, subW: 0, priority: focus ? 100 : 0, keepBoth: focus });
    }
    for (const label of placeNodeLabels(inputs)) {
      ctx.font = label.id.startsWith("bill:") ? billFont : headFont;
      drawHaloText(ctx, label.head, label.x, label.y, theme.ink, theme.surface);
      if (label.sub) {
        ctx.font = subFont;
        drawHaloText(ctx, label.sub, label.x, label.y + 14.5, theme.ink2, theme.surface);
      }
    }
  }

  // 5. Tree bill labels (web bills were placed above).
  if (mode === "tree" && bills.length > 0) {
    ctx.textAlign = "center";
    ctx.font = `600 11.5px ${theme.sans}`;
    for (let i = 0; i < bills.length; i++) {
      const bill = bills[i]!;
      const id = `bill:${bill.id}`;
      if (!zoomedIn && hover !== id && selected !== id) continue;
      const at = sim.get(id);
      if (!at) continue;
      const sx = at.x * k + vx;
      const sy = at.y * k + vy;
      if (sx < -100 || sx > width + 100 || sy < -40 || sy > height + 40) continue;
      ctx.strokeText(bill.identifier, sx, sy - 11);
      ctx.fillStyle = theme.ink;
      ctx.fillText(bill.identifier, sx, sy - 11);
    }
  }

  ctx.globalAlpha = 1;
}
