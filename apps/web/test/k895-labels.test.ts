// K-895 (decision 0798): node labels cull their sublabel instead of overlapping, edge pills avoid
// the node circles and the surviving identifier/sublabel boxes, and the bill graph shows a short
// metric pill ("76%") or none, like Connections.
import { describe, expect, it } from "vitest";
import { boxesOverlap, keepBothKeys, placeNodeLabels, type NodeLabelInput } from "@/lib/graph/nodeLabels";
import { placeEdgeLabels, type EdgeLabelBox, type EdgeLabelInput } from "@/lib/graph/edgeLabels";
import { buildBillEdgeInputs } from "@/lib/bills/billCanvas";
import { edgeLabel } from "@/components/BillGraph";
import type { BillGraphEdge } from "@/lib/data/billGraph";
import type { SimNode, View } from "@/lib/statutes/webSim";

function simNode(id: string, x: number, y: number, r = 10): SimNode {
  return { id, x, y, vx: 0, vy: 0, r, fx: null, fy: null };
}

function edgeOverlap(a: EdgeLabelBox, b: EdgeLabelBox, pad: number): boolean {
  return !(
    a.right + pad < b.left ||
    a.left - pad > b.right ||
    a.bottom + pad < b.top ||
    a.top - pad > b.bottom
  );
}

const VIEW: View = { x: 0, y: 0, k: 1 };

describe("placeNodeLabels (K-895)", () => {
  it("drops a crowded node's sublabel but keeps the centre and the selected node's", () => {
    // Three node labels whose title lines sit on top of one another. The centre and the selected
    // node keep both lines; the crowded third keeps only its identifier line.
    const inputs: NodeLabelInput[] = [
      { id: "center", x: 0, y: 0, head: "HB 1001", headW: 60, sub: "Center title", subW: 220, priority: 3, keepBoth: true },
      { id: "selected", x: 0, y: 40, head: "SB 5001", headW: 60, sub: "Selected title", subW: 220, priority: 2, keepBoth: true },
      { id: "crowded", x: 200, y: 0, head: "HB 2001", headW: 60, sub: "Crowded title", subW: 220, priority: 0, keepBoth: false },
    ];
    const placed = placeNodeLabels(inputs);
    const byId = new Map(placed.map((p) => [p.id, p]));
    expect(byId.get("center")!.sub).toBe("Center title");
    expect(byId.get("selected")!.sub).toBe("Selected title");
    expect(byId.get("crowded")!.sub).toBeNull();
    // The crowded identifier keeps its own spot; only its title line yields.
    expect(byId.get("crowded")!.head).toBe("HB 2001");
    const boxes = placed.flatMap((p) => p.subBox ? [p.headBox, p.subBox] : [p.headBox]);
    for (const [i, box] of boxes.entries()) {
      for (const other of boxes.slice(i + 1)) expect(boxesOverlap(box, other)).toBe(false);
    }
  });

  it("keeps every identifier and never overlaps two kept sublabels", () => {
    const inputs: NodeLabelInput[] = [];
    for (let i = 0; i < 20; i++) {
      inputs.push({
        id: `n${i}`,
        x: i * 240,
        y: 0,
        head: `N${i}`,
        headW: 30,
        sub: `Title ${i}`,
        subW: 120,
        priority: i % 3,
        keepBoth: false,
      });
    }
    const placed = placeNodeLabels(inputs);
    expect(placed).toHaveLength(20);
    const keptSubs = placed.filter((p) => p.subBox !== null);
    expect(keptSubs.length).toBeGreaterThan(0);
    for (let i = 0; i < keptSubs.length; i++) {
      for (let j = i + 1; j < keptSubs.length; j++) {
        expect(boxesOverlap(keptSubs[i]!.subBox!, keptSubs[j]!.subBox!)).toBe(false);
      }
    }
  });
});

it("never moves a label off its own node, where it would read as a neighbour's", () => {
  // B sits 48 px below A, and a higher-priority label C already holds B's spot. B's identifier
  // must not move up into A's empty label spot (it would read as A's bill): it is dropped.
  const base = { x: 0, headW: 60, sub: null, subW: 0, keepBoth: false };
  const inputs: NodeLabelInput[] = [
    { ...base, id: "c", y: 48, head: "HB 3000", priority: 2 },
    { ...base, id: "b", y: 48, head: "HB 1012", priority: 1 },
    { ...base, id: "a", y: 0, head: "HB 1011", priority: 0 },
  ];
  const placed = placeNodeLabels(inputs);
  const at = new Map(inputs.map((n) => [n.id, n.y]));
  for (const p of placed) expect(p.y).toBe(at.get(p.id));
  expect(placed.map((p) => p.id).sort()).toEqual(["a", "c"]);
});

describe("edge pills avoid node labels (K-895)", () => {
  it("keeps the centre and the selected node but not the centre's other neighbours", () => {
    // The centre keeps both lines; a selected node that is not the centre keeps both and drags its
    // own neighbours along. The centre's other neighbours do not keep both, so a dense centre still
    // yields its titles (K-895 decision 0798).
    const edges = [
      { from: "c", to: "n1" },
      { from: "c", to: "n2" },
      { from: "n2", to: "n3" },
    ];
    const keep = keepBothKeys("c", "c", null, edges); // selected defaults to the centre
    expect(keep.has("c")).toBe(true);
    expect(keep.has("n1")).toBe(false);
    expect(keep.has("n2")).toBe(false);

    const selected = keepBothKeys("c", "n2", null, edges);
    expect(selected.has("n2")).toBe(true);
    expect(selected.has("n3")).toBe(true);
    expect(selected.has("n1")).toBe(false);

    const hovered = keepBothKeys("c", "c", "n2", edges);
    expect(hovered.has("n2")).toBe(true);
    expect(hovered.has("n3")).toBe(true);
  });

  it("places edge labels that never overlap a node label box or each other", () => {
    const nodes: SimNode[] = [];
    const edges: EdgeLabelInput[] = [];
    // A star around a centre, with two-line label boxes on each node as obstacles.
    const nodeBoxes: EdgeLabelBox[] = [];
    nodes.push(simNode("c", 0, 0, 14));
    nodeBoxes.push({ left: -18, right: 18, top: -18, bottom: 18 });
    for (let i = 0; i < 10; i++) {
      const angle = (i / 10) * Math.PI * 2;
      const x = Math.cos(angle) * 260;
      const y = Math.sin(angle) * 260;
      nodes.push(simNode(`n${i}`, x, y));
      // Identifier line (centred) and a sublabel line below it.
      nodeBoxes.push({ left: x - 40, right: x + 40, top: y + 3, bottom: y + 19 });
      nodeBoxes.push({ left: x - 60, right: x + 60, top: y + 17.5, bottom: y + 33.5 });
      edges.push({ key: `c|n${i}`, from: "c", to: `n${i}`, text: `${40 + i}%`, priority: i });
    }
    const sim = new Map(nodes.map((n) => [n.id, n]));

    const placed = placeEdgeLabels(edges, sim, VIEW, { nodeBoxes, measureWidth: (t) => t.length * 6.5, forceCenterAlign: true });

    expect(placed.length).toBeGreaterThan(0);
    for (let i = 0; i < placed.length; i++) {
      for (let j = i + 1; j < placed.length; j++) {
        expect(edgeOverlap(placed[i]!.box, placed[j]!.box, 4)).toBe(false);
      }
    }
    for (const p of placed) {
      for (const nb of nodeBoxes) {
        expect(edgeOverlap(p.box, nb, 2)).toBe(false);
      }
    }
  });
});

describe("bill graph edge pills (K-895)", () => {
  it("shows a similarity edge's percent and nothing for a numberless edge", () => {
    expect(edgeLabel("similar_state", 0.76)).toBe("76%");
    expect(edgeLabel("similar_other_state", 0.81)).toBe("81%");
    expect(edgeLabel("policy", 0.9)).toBe("");
    expect(edgeLabel("companion")).toBe("");
    expect(edgeLabel("prior_session")).toBe("");
    expect(edgeLabel("replaces")).toBe("");
  });

  it("builds one short pill per bill pair, only for similarity", () => {
    const edges: BillGraphEdge[] = [
      { from: "a", to: "b", kind: "similar_state", similarity: 0.76 },
      { from: "a", to: "b", kind: "policy" },
      { from: "a", to: "c", kind: "companion" },
    ];
    const inputs = buildBillEdgeInputs(edges, null, edgeLabel);
    // The a–b pair merges to "76%"; the a–c companion produces no pill.
    expect(inputs).toHaveLength(1);
    expect(inputs[0]!.text).toBe("76%");
    expect(inputs[0]!.from).toBe("a");
    expect(inputs[0]!.to).toBe("b");
  });
});

it("gives hover neighbours first choice and clears every identifier and title", () => {
  const base = { x: 64, y: 64, head: "HB", headW: 50, sub: "Title", subW: 150, priority: 0, keepBoth: false };
  const placed = placeNodeLabels([
    { ...base, id: "a", x: 130 },
    { ...base, id: "b", y: 79 },
    { ...base, id: "z", keepBoth: true },
    ...Array.from({ length: 10 }, (_, i) => ({ ...base, id: String(i) })),
  ]);
  expect(placed[0]?.id).toBe("z");
  expect(placed[0]?.sub).toBe("Title");
  expect(placed.length).toBeLessThan(13);
  const boxes = placed.flatMap((p) => p.subBox ? [p.headBox, p.subBox] : [p.headBox]);
  for (const [i, box] of boxes.entries()) {
    for (const other of boxes.slice(i + 1)) expect(boxesOverlap(box, other)).toBe(false);
  }
});

it("drops even a focused pill if every slide position is occupied", () => {
  const sim = new Map([["a", simNode("a", 0, 0)], ["b", simNode("b", 200, 0)]]);
  expect(placeEdgeLabels([{ key: "ab", from: "a", to: "b", text: "76%", priority: 1 }], sim, VIEW, {
    focusKeys: new Set(["a"]), nodeBoxes: [{ left: 40, right: 160, top: -40, bottom: 40 }],
  })).toEqual([]);
});

it("places 150 two-line nodes and 300 edge candidates within the frame budget", () => {
  const nodes = Array.from({ length: 150 }, (_, i) => simNode(String(i), (i % 15) * 95, Math.floor(i / 15) * 60));
  const sim = new Map(nodes.map((n) => [n.id, n]));
  const inputs = nodes.map(({ id, x, y }) => ({
    id, x, y: y + 17, head: id, headW: 40, sub: "Title", subW: 120, priority: 0, keepBoth: false,
  }));
  const edges = Array.from({ length: 300 }, (_, i) => ({
    from: String(i % 150), to: String((i * 7 + 13) % 150), key: String(i), text: "76%", priority: i,
  }));
  function frame() {
    const nodeBoxes = nodes.map(({ x, y, r }) => ({ left: x - r, right: x + r, top: y - r, bottom: y + r }));
    for (const label of placeNodeLabels(inputs)) {
      for (const box of [label.headBox, label.subBox]) {
        if (box) nodeBoxes.push({ left: box.x0, right: box.x1, top: box.y0, bottom: box.y1 });
      }
    }
    return placeEdgeLabels(edges, sim, VIEW, { nodeBoxes, forceCenterAlign: true });
  }
  expect(frame().length).toBeGreaterThan(0);
  const samples = Array.from({ length: 25 }, () => {
    const start = performance.now();
    frame();
    return performance.now() - start;
  }).sort((a, b) => a - b);
  expect(samples[12]).toBeLessThan(2);
});
