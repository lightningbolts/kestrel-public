// The law web's physics and camera (K-616, decision 0642). Pure functions, so the browser
// component stays thin and the tests run without a browser.
//
// The simulation is a small velocity-Verlet force layout in the manner of d3-force: every pair of
// nodes repels, each link is a spring with a rest length, nodes never overlap, and a weak pull keeps
// the web near the origin. `alpha` cools each tick, so the web settles and stops.

export type SimNode = {
  id: string;
  x: number;
  y: number;
  vx: number;
  vy: number;
  /** Drawn radius, used for collision and link rest length. */
  r: number;
  /** Held here while the reader drags it; null when free. */
  fx: number | null;
  fy: number | null;
};

export type SimLink = { source: string; target: string; kind: "tree" | "ref" | "bill" };

/** A link resolved to node indices and precomputed spring weights, so ticks allocate nothing. */
export type CompiledLink = {
  si: number;
  ti: number;
  rest: number;
  strength: number;
  bias: number;
};

export type View = { x: number; y: number; k: number };

export const ZOOM_MIN = 0.08;
export const ZOOM_MAX = 4;
/** How much alpha drops toward zero each tick: about 230 ticks from 1 to the stop. */
export const ALPHA_DECAY = 0.03;
export const ALPHA_MIN = 0.003;

const CHARGE = 1250;
/** Beyond this distance two nodes stop pushing on each other. */
const CHARGE_RANGE = 700;
const CHARGE_RANGE2 = CHARGE_RANGE * CHARGE_RANGE;
const VELOCITY_KEEP = 0.6;
const GRAVITY = 0.022;
const COLLIDE_PAD = 14;
/** Above this many nodes, repulsion and collision use a spatial hash grid for O(N) ticks. */
const GRID_THRESHOLD = 220;
const GRID_CELL = 240;

const REST: Record<SimLink["kind"], number> = { tree: 110, ref: 170, bill: 48 };
const STRENGTH: Record<SimLink["kind"], number> = { tree: 1, ref: 0.06, bill: 0.6 };

export function clampZoom(k: number): number {
  return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, k));
}

/** The radius a part draws at: a section small, a structural part by the sections under it. */
export function nodeRadius(sectionCount: number, section: boolean): number {
  if (section) return 4.5;
  return Math.min(22, 6 + Math.sqrt(Math.max(0, sectionCount)) * 0.55);
}

/** Resolve string-keyed links to node indices once per topology change so ticks do zero allocations. */
export function compileLinks(nodes: SimNode[], links: SimLink[]): CompiledLink[] {
  const indexById = new Map<string, number>();
  for (let i = 0; i < nodes.length; i++) indexById.set(nodes[i]!.id, i);
  const degree = new Int32Array(nodes.length);
  const pairs: { si: number; ti: number; kind: SimLink["kind"] }[] = [];
  for (let i = 0; i < links.length; i++) {
    const link = links[i]!;
    const si = indexById.get(link.source);
    const ti = indexById.get(link.target);
    if (si === undefined || ti === undefined || si === ti) continue;
    degree[si] = (degree[si] ?? 0) + 1;
    degree[ti] = (degree[ti] ?? 0) + 1;
    pairs.push({ si, ti, kind: link.kind });
  }
  const out: CompiledLink[] = new Array(pairs.length);
  for (let i = 0; i < pairs.length; i++) {
    const p = pairs[i]!;
    const s = nodes[p.si]!;
    const t = nodes[p.ti]!;
    const ds = degree[p.si] || 1;
    const dt = degree[p.ti] || 1;
    out[i] = {
      si: p.si,
      ti: p.ti,
      rest: REST[p.kind] + s.r + t.r,
      strength: STRENGTH[p.kind] / Math.min(ds, dt),
      bias: ds / (ds + dt),
    };
  }
  return out;
}

function buildGrid(nodes: SimNode[], cellSize: number): Map<number, number[]> {
  const grid = new Map<number, number[]>();
  for (let i = 0; i < nodes.length; i++) {
    const n = nodes[i]!;
    const cx = Math.floor(n.x / cellSize);
    const cy = Math.floor(n.y / cellSize);
    const key = ((cx + 32768) << 16) | ((cy + 32768) & 0xffff);
    let bucket = grid.get(key);
    if (!bucket) {
      bucket = [];
      grid.set(key, bucket);
    }
    bucket.push(i);
  }
  return grid;
}

/** One tick using pre-resolved links. Uses a spatial hash grid above GRID_THRESHOLD for O(N) speed. */
export function simTickCompiled(nodes: SimNode[], links: CompiledLink[], alpha: number): void {
  const len = nodes.length;
  const chargeAlpha = CHARGE * alpha;

  // Repulsion between nearby pairs.
  if (len <= GRID_THRESHOLD) {
    for (let i = 0; i < len; i++) {
      const a = nodes[i]!;
      const ax = a.x;
      const ay = a.y;
      for (let j = i + 1; j < len; j++) {
        const b = nodes[j]!;
        let dx = b.x - ax;
        if (dx > CHARGE_RANGE || dx < -CHARGE_RANGE) continue;
        let dy = b.y - ay;
        if (dy > CHARGE_RANGE || dy < -CHARGE_RANGE) continue;
        let l2 = dx * dx + dy * dy;
        if (l2 > CHARGE_RANGE2) continue;
        if (l2 < 1) {
          dx = ((i % 7) - 3) * 0.5 + 0.25;
          dy = ((j % 5) - 2) * 0.5 + 0.25;
          l2 = dx * dx + dy * dy;
        }
        const w = chargeAlpha / l2;
        a.vx -= dx * w;
        a.vy -= dy * w;
        b.vx += dx * w;
        b.vy += dy * w;
      }
    }
  } else {
    const grid = buildGrid(nodes, GRID_CELL);
    for (let i = 0; i < len; i++) {
      const a = nodes[i]!;
      const ax = a.x;
      const ay = a.y;
      const cx = Math.floor(ax / GRID_CELL);
      const cy = Math.floor(ay / GRID_CELL);
      for (let ox = -1; ox <= 1; ox++) {
        for (let oy = -1; oy <= 1; oy++) {
          const bucket = grid.get(((cx + ox + 32768) << 16) | ((cy + oy + 32768) & 0xffff));
          if (!bucket) continue;
          for (let bi = 0; bi < bucket.length; bi++) {
            const j = bucket[bi]!;
            if (j <= i) continue;
            const b = nodes[j]!;
            let dx = b.x - ax;
            let dy = b.y - ay;
            let l2 = dx * dx + dy * dy;
            if (l2 > GRID_CELL * GRID_CELL * 2) continue;
            if (l2 < 1) {
              dx = ((i % 7) - 3) * 0.5 + 0.25;
              dy = ((j % 5) - 2) * 0.5 + 0.25;
              l2 = dx * dx + dy * dy;
            }
            const w = chargeAlpha / l2;
            a.vx -= dx * w;
            a.vy -= dy * w;
            b.vx += dx * w;
            b.vy += dy * w;
          }
        }
      }
    }
  }

  // Springs. A link's pull is shared by the less connected end, as in d3's link force.
  for (let i = 0; i < links.length; i++) {
    const link = links[i]!;
    const s = nodes[link.si]!;
    const t = nodes[link.ti]!;
    let dx = t.x + t.vx - s.x - s.vx;
    let dy = t.y + t.vy - s.y - s.vy;
    const l = Math.sqrt(dx * dx + dy * dy) || 1;
    const k = ((l - link.rest) / l) * alpha * link.strength;
    dx *= k;
    dy *= k;
    const bias = link.bias;
    t.vx -= dx * bias;
    t.vy -= dy * bias;
    s.vx += dx * (1 - bias);
    s.vy += dy * (1 - bias);
  }

  // A weak pull toward the origin keeps loose parts from drifting off; move & damp in one pass.
  // Clamp max per-tick step so dragging/jiggling never abruptly teleports any node.
  const gravAlpha = GRAVITY * alpha;
  const maxStep = 14;
  const maxStep2 = maxStep * maxStep;
  for (let i = 0; i < len; i++) {
    const n = nodes[i]!;
    if (n.fx !== null && n.fy !== null) {
      n.x = n.fx;
      n.y = n.fy;
      n.vx = 0;
      n.vy = 0;
      continue;
    }
    let vx = (n.vx - n.x * gravAlpha) * VELOCITY_KEEP;
    let vy = (n.vy - n.y * gravAlpha) * VELOCITY_KEEP;
    const v2 = vx * vx + vy * vy;
    if (v2 > maxStep2) {
      const s = maxStep / Math.sqrt(v2);
      vx *= s;
      vy *= s;
    }
    n.vx = vx;
    n.vy = vy;
    n.x += vx;
    n.y += vy;
  }

  // No two circles overlap.
  if (len <= GRID_THRESHOLD) {
    for (let i = 0; i < len; i++) {
      const a = nodes[i]!;
      const aHeld = a.fx !== null;
      for (let j = i + 1; j < len; j++) {
        const b = nodes[j]!;
        const min = a.r + b.r + COLLIDE_PAD;
        const dx = b.x - a.x;
        if (dx >= min || dx <= -min) continue;
        const dy = b.y - a.y;
        if (dy >= min || dy <= -min) continue;
        const d2 = dx * dx + dy * dy;
        if (d2 >= min * min || d2 === 0) continue;
        const d = Math.sqrt(d2);
        const push = (min - d) / d / 2;
        const bHeld = b.fx !== null;
        if (!aHeld) {
          const mult = bHeld ? 2 : 1;
          a.x -= dx * push * mult;
          a.y -= dy * push * mult;
        }
        if (!bHeld) {
          const mult = aHeld ? 2 : 1;
          b.x += dx * push * mult;
          b.y += dy * push * mult;
        }
      }
    }
  } else {
    const colCell = 64;
    const grid = buildGrid(nodes, colCell);
    for (let i = 0; i < len; i++) {
      const a = nodes[i]!;
      const aHeld = a.fx !== null;
      const cx = Math.floor(a.x / colCell);
      const cy = Math.floor(a.y / colCell);
      for (let ox = -1; ox <= 1; ox++) {
        for (let oy = -1; oy <= 1; oy++) {
          const bucket = grid.get(((cx + ox + 32768) << 16) | ((cy + oy + 32768) & 0xffff));
          if (!bucket) continue;
          for (let bi = 0; bi < bucket.length; bi++) {
            const j = bucket[bi]!;
            if (j <= i) continue;
            const b = nodes[j]!;
            const min = a.r + b.r + COLLIDE_PAD;
            const dx = b.x - a.x;
            if (dx >= min || dx <= -min) continue;
            const dy = b.y - a.y;
            if (dy >= min || dy <= -min) continue;
            const d2 = dx * dx + dy * dy;
            if (d2 >= min * min || d2 === 0) continue;
            const d = Math.sqrt(d2);
            const push = (min - d) / d / 2;
            const bHeld = b.fx !== null;
            if (!aHeld) {
              const mult = bHeld ? 2 : 1;
              a.x -= dx * push * mult;
              a.y -= dy * push * mult;
            }
            if (!bHeld) {
              const mult = aHeld ? 2 : 1;
              b.x += dx * push * mult;
              b.y += dy * push * mult;
            }
          }
        }
      }
    }
  }
}

/** One tick of the layout. Mutates the nodes; returns nothing. */
export function simTick(nodes: SimNode[], links: SimLink[], alpha: number): void {
  simTickCompiled(nodes, compileLinks(nodes, links), alpha);
}

export function coolAlpha(alpha: number): number {
  const next = alpha + (0 - alpha) * ALPHA_DECAY;
  return next < ALPHA_MIN ? 0 : next;
}

/** A new child's first point: around its parent, on a golden-angle spiral by its index. */
export function seedNear(parent: { x: number; y: number }, index: number, distance = 40): { x: number; y: number } {
  const angle = index * 2.399963229728653;
  const d = distance + index * 1.5;
  return { x: parent.x + Math.cos(angle) * d, y: parent.y + Math.sin(angle) * d };
}

/** Fit the padded bounds up to 1.6x. At minimum zoom keep the root in the middle. */
/** Space to keep clear when fitting: one padding all round, or the sides plus a top and a bottom
 * band for controls drawn over the canvas (the zoom toolbar, the line legend; K-895). */
export type FitPad = number | { x: number; top: number; bottom: number };

export function fitView(points: { x: number; y: number }[], width: number, height: number, pad: FitPad = 48, root = points[0]): View {
  const { x: padX, top, bottom } = typeof pad === "number" ? { x: pad, top: pad, bottom: pad } : pad;
  if (points.length === 0 || width <= 0 || height <= 0) return { x: width / 2, y: height / 2, k: 1 };
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const p of points) {
    minX = Math.min(minX, p.x);
    maxX = Math.max(maxX, p.x);
    minY = Math.min(minY, p.y);
    maxY = Math.max(maxY, p.y);
  }
  const w = Math.max(1, maxX - minX);
  const h = Math.max(1, maxY - minY);
  const k = clampZoom(Math.min((width - padX * 2) / w, (height - top - bottom) / h, 1.6));
  const midY = top + (height - top - bottom) / 2;
  if (k === ZOOM_MIN && root) return { k, x: width / 2 - root.x * k, y: midY - root.y * k };
  return { k, x: width / 2 - ((minX + maxX) / 2) * k, y: midY - ((minY + maxY) / 2) * k };
}

/** Zoom to `k` keeping the world point under screen point (px, py) where it is. */
export function zoomAt(view: View, k: number, px: number, py: number): View {
  const next = clampZoom(k);
  const wx = (px - view.x) / view.k;
  const wy = (py - view.y) / view.k;
  return { k: next, x: px - wx * next, y: py - wy * next };
}

/** The world point under a screen point. */
export function toWorld(view: View, px: number, py: number): { x: number; y: number } {
  return { x: (px - view.x) / view.k, y: (py - view.y) / view.k };
}
