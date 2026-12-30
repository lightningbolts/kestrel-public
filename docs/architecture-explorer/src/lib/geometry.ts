export type Group = "src" | "vm" | "store" | "cf" | "ppl" | "ext";

export const GROUP_COLORS: Record<Group, { stroke: string; fill: string; name: string }> = {
  src: { stroke: "#6b7280", fill: "#f3f4f6", name: "Public sources" },
  vm: { stroke: "#0f766e", fill: "#e6f4f2", name: "Worker server (Python)" },
  store: { stroke: "#4f46e5", fill: "#eef2ff", name: "Storage" },
  cf: { stroke: "#7c3aed", fill: "#f3effe", name: "Cloudflare (TypeScript)" },
  ppl: { stroke: "#334155", fill: "#eef2f6", name: "People and clients" },
  ext: { stroke: "#64748b", fill: "#f8fafc", name: "External service" },
};

export type Side = "l" | "r" | "t" | "b";

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

function sidePoint(n: Box, s: Side, off: number): [number, number, number, number] {
  switch (s) {
    case "r":
      return [n.x + n.w, n.y + n.h / 2 + off, 1, 0];
    case "l":
      return [n.x, n.y + n.h / 2 + off, -1, 0];
    case "t":
      return [n.x + n.w / 2 + off, n.y, 0, -1];
    case "b":
      return [n.x + n.w / 2 + off, n.y + n.h, 0, 1];
  }
}

export interface EdgeRoute {
  fs?: Side;
  ts?: Side;
  fo?: number;
  to?: number;
}

/** A cubic curve leaving and entering box sides, plus its midpoint for a label. */
export function edgePath(a: Box, b: Box, r: EdgeRoute = {}): { d: string; mx: number; my: number } {
  let fs = r.fs;
  let ts = r.ts;
  if (!fs || !ts) {
    let auto: [Side, Side];
    if (b.x >= a.x + a.w + 8) auto = ["r", "l"];
    else if (b.x + b.w <= a.x - 8) auto = ["l", "r"];
    else if (b.y > a.y) auto = ["b", "t"];
    else auto = ["t", "b"];
    fs = fs ?? auto[0];
    ts = ts ?? auto[1];
  }
  const [x1, y1, dx1, dy1] = sidePoint(a, fs, r.fo ?? 0);
  const [x2, y2, dx2, dy2] = sidePoint(b, ts, r.to ?? 0);
  const k = Math.max(24, Math.min(120, Math.hypot(x2 - x1, y2 - y1) * 0.4));
  const c1x = x1 + dx1 * k;
  const c1y = y1 + dy1 * k;
  const c2x = x2 + dx2 * k;
  const c2y = y2 + dy2 * k;
  return {
    d: `M${x1},${y1} C${c1x},${c1y} ${c2x},${c2y} ${x2},${y2}`,
    mx: (x1 + 3 * c1x + 3 * c2x + x2) / 8,
    my: (y1 + 3 * c1y + 3 * c2y + y2) / 8,
  };
}

export function cylinderPath(n: Box): string {
  const ry = 10;
  return `M${n.x},${n.y + ry} a${n.w / 2},${ry} 0 0 1 ${n.w},0 v${n.h - 2 * ry} a${n.w / 2},${ry} 0 0 1 ${-n.w},0 z`;
}

export const prefersReducedMotion = (): boolean =>
  typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
