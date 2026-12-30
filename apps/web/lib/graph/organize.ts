// A deterministic "tidy" seed for the three shared-canvas graphs (K-891, decision 0794).
// After Expand all (or a reader's Organize press) a force web is a tangle; this lays the same
// graph out the same way every time so the sim can reheat from a readable start instead of a knot.
//
// Pure and allocation-free-per-tick: it runs once per organize, not per frame. It never mutates
// the caller's nodes; it returns the seeded positions and the caller applies them, unpins, and
// reheats the simulation (alpha 1) before fitting once it settles.

export type OrganizeNode = {
  id: string;
  /** World-space drawing radius, used for ring spacing and the no-overlap guarantee. */
  r: number;
  /** Which cohort a node belongs to (edge kind or node kind); members of a group sit together. */
  group: string;
  /** Secondary sort key so equal groups still order deterministically. */
  label: string;
};

export type OrganizeLink = { source: string; target: string };

export type OrganizeOptions = {
  /** For a code-level forest, links must be parent-to-child hierarchy edges only. */
  forestAspect?: number;
  /** Radius of the first ring around the centre, in world units. */
  baseRadius?: number;
  /** Minimum radial distance between consecutive rings. */
  ringGap?: number;
  /** Extra breathing room between nodes and rings. */
  pad?: number;
};

export type OrganizePosition = { x: number; y: number };

const BASE_RADIUS = 130;
const RING_GAP = 110;
const PAD = 12;

/**
 * Place one ring's nodes on a circle at `radius`. `baseAngle` is the ring's starting angle.
 */
function placeOnCircle(
  list: readonly OrganizeNode[],
  radius: number,
  baseAngle: number,
  positions: Map<string, OrganizePosition>,
): void {
  for (let i = 0; i < list.length; i++) {
    const angle = baseAngle + (i / Math.max(1, list.length)) * Math.PI * 2;
    positions.set(list[i]!.id, { x: Math.cos(angle) * radius, y: Math.sin(angle) * radius });
  }
}

/**
 * Pack a large ring as concentric sub-rings (a disc) so the extent grows with the square root of
 * the node count, not linearly. Nodes keep their sorted `(group, label, id)` order across the
 * sub-rings; each sub-ring is a circle whose arc between neighbours is at least `spacing`, so the
 * same graph always lands the same way and never spills into one giant circle. Returns the outer
 * radius the disc reached.
 */
function packDisc(
  list: readonly OrganizeNode[],
  innerRadius: number,
  spacing: number,
  baseAngle: number,
  positions: Map<string, OrganizePosition>,
): number {
  let placed = 0;
  let subRing = 0;
  let outer = innerRadius;
  while (placed < list.length) {
    const r = innerRadius + subRing * spacing;
    const cap = Math.max(1, Math.floor((2 * Math.PI * r) / spacing));
    const count = Math.min(cap, list.length - placed);
    const angle0 = baseAngle + subRing * 0.28;
    for (let i = 0; i < count; i++) {
      const angle = angle0 + (i / count) * Math.PI * 2;
      positions.set(list[placed + i]!.id, { x: Math.cos(angle) * r, y: Math.sin(angle) * r });
    }
    placed += count;
    outer = r;
    subRing += 1;
  }
  return outer;
}

function compareNodes(a: OrganizeNode, b: OrganizeNode) {
  return a.group.localeCompare(b.group) || a.label.localeCompare(b.label) || a.id.localeCompare(b.id);
}

// Give each title a disc. On each level distribute siblings over consecutive angular
// slots across all sub-rings, so chapter links stay local even in a large title.
function packForest(nodes: readonly OrganizeNode[], links: readonly OrganizeLink[], pad: number, aspect: number) {
  const children = new Map<string, OrganizeNode[]>();
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const roots = new Set(byId.keys());
  for (const { source, target } of links) {
    if (!byId.has(source) || !roots.delete(target)) continue;
    const siblings = children.get(source) ?? [];
    siblings.push(byId.get(target)!);
    children.set(source, siblings);
  }
  for (const siblings of children.values()) siblings.sort(compareNodes);

  const discs = [...roots].map((id) => {
    const points = new Map([[id, { x: 0, y: 0 }]]);
    let radius = byId.get(id)!.r;
    let level = children.get(id) ?? [];
    while (level.length) {
      const r = Math.max(...level.map((node) => node.r));
      const slots = new Map<string, OrganizePosition>();
      radius = packDisc(level, radius + r + pad, 2 * r + pad, 0, slots) + r;
      const ordered = [...slots.values()].sort((a, b) => Math.atan2(a.y, a.x) - Math.atan2(b.y, b.x));
      level.forEach((node, i) => points.set(node.id, ordered[i]!));
      level = level.flatMap((node) => children.get(node.id) ?? []);
    }
    return { id, points, size: radius * 2 + pad };
  });

  // Pack rows tallest first, matching the canvas aspect ratio.
  discs.sort((a, b) => b.size - a.size || compareNodes(byId.get(a.id)!, byId.get(b.id)!));
  const width = Math.sqrt(aspect * discs.reduce((area, d) => area + d.size ** 2, 0));
  const result = new Map<string, OrganizePosition>();
  let x = 0, y = 0, rowHeight = 0;
  for (const { points, size } of discs) {
    if (x + size > width) {
      x = 0;
      y += rowHeight;
      rowHeight = 0;
    }
    for (const [id, point] of points) {
      result.set(id, { x: x + size / 2 + point.x, y: y + size / 2 + point.y });
    }
    x += size;
    rowHeight = Math.max(rowHeight, size);
  }
  return result;
}

/**
 * Seed `nodes` deterministically: the centre at the origin, every other node on a ring by its
 * breadth-first distance from the centre, ordered around each ring by `(group, label, id)` so a
 * node's group sits together and the same graph always lands the same way. Ring radius grows with
 * both the ring's size and its distance from the centre, and consecutive rings stay far enough
 * apart that no two seeded nodes sit closer than the sum of their radii. A ring too large to fit a
 * single circle at that spacing is packed as concentric sub-rings, so its extent grows with the
 * square root of its node count (K-895, decision 0798).
 */
export function organizeLayout(
  nodes: readonly OrganizeNode[],
  links: readonly OrganizeLink[],
  centerId: string,
  opts: OrganizeOptions = {},
): Map<string, OrganizePosition> {
  const baseRadius = opts.baseRadius ?? BASE_RADIUS;
  const ringGap = opts.ringGap ?? RING_GAP;
  const pad = opts.pad ?? PAD;
  if (opts.forestAspect) return packForest(nodes, links, pad, opts.forestAspect);

  const byId = new Map(nodes.map((n) => [n.id, n]));
  const adj = new Map<string, string[]>();
  for (const link of links) {
    if (!byId.has(link.source) || !byId.has(link.target) || link.source === link.target) continue;
    (adj.get(link.source) ?? adj.set(link.source, []).get(link.source)!).push(link.target);
    (adj.get(link.target) ?? adj.set(link.target, []).get(link.target)!).push(link.source);
  }

  // Breadth-first ring depth from the centre; unreachable nodes land on ring 1 so nothing is lost.
  const ringOf = new Map<string, number>();
  if (byId.has(centerId)) {
    const queue = [centerId];
    ringOf.set(centerId, 0);
    for (let head = 0; head < queue.length; head++) {
      const id = queue[head]!;
      const depth = ringOf.get(id)!;
      for (const next of adj.get(id) ?? []) {
        if (!ringOf.has(next)) {
          ringOf.set(next, depth + 1);
          queue.push(next);
        }
      }
    }
  }

  const byRing = new Map<number, OrganizeNode[]>();
  for (const node of nodes) {
    const ring = ringOf.get(node.id) ?? 1;
    (byRing.get(ring) ?? byRing.set(ring, []).get(ring)!).push(node);
  }

  const positions = new Map<string, OrganizePosition>();
  const center = byId.get(centerId);
  if (center) positions.set(centerId, { x: 0, y: 0 });

  // The widest single node, so two rings always sit farther apart than any two nodes' radii sum.
  let maxDiam = 0;
  for (const node of nodes) maxDiam = Math.max(maxDiam, 2 * node.r);

  let prevRadius = center ? center.r : 0;
  const rings = [...byRing.keys()].filter((r) => r > 0).sort((a, b) => a - b);
  for (const ring of rings) {
    const list = byRing.get(ring)!;
    // A group sits together: sort by group, then label, then id.
    list.sort(compareNodes);

    // Within a ring, the arc between neighbours must exceed any two neighbours' radii sum. Using
    // the two largest radii over-approximates that, so every adjacent pair clears.
    const sortedRadii = list.map((n) => n.r).sort((a, b) => a - b);
    const widestPair =
      sortedRadii.length >= 2
        ? sortedRadii[sortedRadii.length - 1]! + sortedRadii[sortedRadii.length - 2]!
        : (sortedRadii[0] ?? 0) * 2;
    const spacing = widestPair + pad;
    const neededForRing = (list.length * spacing) / (2 * Math.PI);

    // The ring's inner radius: its base depth, kept clear of the ring inside it (and the centre
    // node for ring 1).
    const ringBase = baseRadius + (ring - 1) * ringGap;
    const innerRadius = prevRadius > 0 ? Math.max(ringBase, prevRadius + maxDiam + pad) : ringBase;

    const startAngle = -Math.PI / 2 + (ring - 1) * 0.28;
    const singleCircleCap = Math.max(1, Math.floor((2 * Math.PI * innerRadius) / spacing));
    let outer = innerRadius;
    if (list.length <= singleCircleCap) {
      // Fits on one circle (the common, small case): keep K-891's exact single-ring layout.
      outer = Math.max(innerRadius, neededForRing);
      placeOnCircle(list, outer, startAngle, positions);
    } else {
      // Too many nodes for one circle at this spacing: pack as concentric sub-rings.
      outer = packDisc(list, innerRadius, spacing, startAngle, positions);
    }
    prevRadius = outer;
  }

  return positions;
}
