"use client";
// The connections demo (decision 0857): scrolling draws SB 6228's links in the order the steps tell
// them, in the connection graph's own node and line styles. The steps are the page's text and carry
// the links; the canvas repeats them, so it is hidden from assistive technology.
import { useEffect, useRef, type ReactNode } from "react";
import linksJson from "@/lib/landing/links-sb-6228.json";
import type { LinkEdge, LinkNode } from "@/lib/landing";
import { useSoftNav } from "@/lib/softNav";
import { approach, clamp, easeInOut, fitCanvas, frameLoop, latch, mix, prefersStill, reach } from "./motion";

const { nodes, edges } = linksJson as { nodes: LinkNode[]; edges: LinkEdge[] };
/** Nodes 1 to 7 are the bill's own links; the rest are one step further. */
const NEAR = 8;
const HEAD = 57;
/** Line width and dash by edge kind, as the connection graph draws them. */
const DASH: Record<string, [number, number[]]> = {
  similar: [1.4, []],
  sponsor: [1.5, []],
  statute: [1.5, [8, 3, 2, 3]],
  cosponsor: [1.4, [2, 4]],
  member: [1.4, []],
};
const RELATION: Record<string, string> = { Adds: "Added to", Amends: "Amended", Repeals: "Repealed" };

const outCubic = (t: number) => 1 - Math.pow(1 - t, 3);
const overshoot = (t: number) => (t <= 0 ? 0 : t >= 1 ? 1 : 1 + 2.2 * Math.pow(t - 1, 3) + 1.2 * Math.pow(t - 1, 2));

/** When each node arrives, as a share of the scroll: sponsors, statutes, the similar bill, the rest. */
function arrivals(): number[] {
  const rest = nodes.length - NEAR;
  const at = nodes.map((_, i) => (i === 0 ? -1 : i < NEAR ? 0 : 0.66 + (0.16 * ((i * 29) % rest)) / rest));
  const start: Record<LinkNode["kind"], number> = { person: 0.17, statute: 0.35, bill: 0.54, committee: 0.54 };
  const step = { ...start };
  for (let i = 1; i < NEAR; i++) {
    const kind = nodes[i]!.kind;
    at[i] = step[kind];
    step[kind] += 0.035;
  }
  return at;
}
const ARRIVES = arrivals();
const degree = nodes.map((_, i) => edges.filter((e) => e.from === i || e.to === i).length);
/** The outer nodes with two or more links get their names first. */
const HUBS = nodes.map((_, i) => i).filter((i) => i >= NEAR && degree[i]! >= 2);
const LABELS = [...HUBS, ...nodes.map((_, i) => i).filter((i) => i >= NEAR && !HUBS.includes(i))];

/** The line under a near node's name: how it is tied to the bill. */
function tie(i: number): string {
  if (!i) return nodes[0]!.sub;
  const label = edges.find((e) => e.from === 0 && e.to === i)?.label ?? "";
  if (label.startsWith("Similar, ")) return `${label.slice(9)} shared text`;
  return (nodes[i]!.kind === "statute" && RELATION[label.split(" ")[0]!]) || label;
}

type Placed = [x: number, y: number, k: number];

export function BillLinks({ steps, children }: { steps: { heading: string; body: ReactNode }[]; children: [ReactNode, ReactNode] }) {
  const root = useRef<HTMLElement>(null);
  const go = useSoftNav();
  const [head, foot] = children;

  useEffect(() => {
    const el = root.current;
    const pin = el?.querySelector<HTMLElement>(".links-pin");
    const cv = el?.querySelector("canvas");
    const x = cv?.getContext("2d");
    const tip = el?.querySelector<HTMLElement>(".links-tip");
    const list = el?.querySelector<HTMLElement>(".links-steps");
    const foot = el?.querySelector<HTMLElement>(".links-foot");
    const bar = el?.querySelector<HTMLElement>(".links-bar i");
    if (!el || !pin || !cv || !x || !tip || !list || !foot || !bar) return;
    const items = [...list.querySelectorAll("li")];
    const still = prefersStill();
    const style = getComputedStyle(el);
    const token = (name: string) => style.getPropertyValue(name).trim();
    const ink = token("--ink");
    const ink2 = token("--ink-2");
    const bg = token("--bg");
    const muted = token("--muted");
    const billFill = token("--link-bill");
    const lawFill = token("--link-law");
    const party: Record<string, string> = { dem: token("--dem"), rep: token("--rep"), ind: token("--ind") };
    const fill = (n: LinkNode) =>
      n.kind === "bill" ? billFill : n.kind === "statute" ? lawFill : n.kind === "person" ? party[n.party ?? "ind"]! : muted;
    const stroke = (e: LinkEdge) => (e.kind === "statute" ? lawFill : e.kind === "member" ? billFill : muted);
    const sans = `${token("--sans") || "sans-serif"}`;
    const serif = `${token("--serif") || "serif"}`;

    let W = 0;
    let H = 0;
    let p = 0;
    let seen = false;
    let sway = 0;
    let swayTo = 0;
    /** The node held: picked up near, let go far and late (decision 0868). */
    const grip = latch<number>();
    let hover = -1;
    let mouse: { x: number; y: number; over: boolean } | null = null;
    let last = 0;
    /** How far each node and line is dimmed, and how lit each line and ring is: eased, never switched. */
    const dimN = nodes.map(() => 0);
    const ring = nodes.map(() => 0);
    const dimE = edges.map(() => 0);
    const hotE = edges.map(() => 0);
    /** The nodes whose text is on the canvas this frame, and their drawn radii. */
    let done = new Set<number>();
    /** The words beside the figure (heading, steps, links), as boxes on the canvas: no name sits on them. */
    let blocks: number[][] = [];
    let rads: number[] = [];
    let tipOf = -1;
    let tipA = 0;
    let tipW = 0;
    let tipH = 0;
    let step = 0;
    let pressed = "mouse";
    let placed: Placed[] = [];
    /** The side each name sits on, kept while it still fits, so names do not jump. */
    const side = new Map<number, number>();
    const loop = frameLoop(frame);
    const kick = () => {
      if (seen) loop.ask();
    };
    const goal = () => {
      const r = el.getBoundingClientRect();
      return clamp((HEAD - r.top) / Math.max(1, r.height - pin.offsetHeight));
    };
    const related = (i: number) =>
      hover < 0 || hover === i || edges.some((e) => (e.from === hover && e.to === i) || (e.to === hover && e.from === i));

    function draw() {
      [W, H] = fitCanvas(cv!, x!);
      const c = x!;
      const phone = W <= 900;
      const top = phone && !still ? list!.offsetTop + list!.offsetHeight : 0;
      const bottom = phone && !still ? foot!.offsetTop : H;
      const left = phone ? 0 : Math.max(0, (W - 1240) / 2) + 448;
      const out = easeInOut(clamp((p - 0.6) / 0.2));
      const first = easeInOut(clamp(p / 0.17));
      const rw = (W - left) / 2 - (phone ? mix(62, 26, out) : mix(130, 72, out));
      const rh = (bottom - top) / 2 - (phone ? mix(34, 20, out) : mix(56, 40, out));
      const cx = left + (W - left) / 2;
      const cy = (top + bottom) / 2;
      const spread = mix(mix(0.7, 1, first), 1 / 2.95, out);
      const yaw = still ? 0.1 : mix(-0.62, 0.3, p) + sway;
      const cos = Math.cos(yaw);
      const sin = Math.sin(yaw);
      placed = nodes.map(({ at: [nx = 0, ny = 0, nz = 0] }) => {
        const px = nx * cos + nz * sin;
        const k = 1 / (1 - (-nx * sin + nz * cos) * 0.13);
        return [cx + px * k * rw * spread, cy + ny * k * rh * spread, k];
      });
      const radius = (i: number, k: number) =>
        k *
        (i === 0
          ? mix(mix(Math.min(phone ? 78 : 150, rh * 0.8), phone ? 26 : 44, first), phone ? 12 : 19, out)
          : i < NEAR
            ? mix(phone ? 16 : 27, phone ? 8 : 12, out)
            : (phone ? 5.5 : 8.5) * k);
      const grown = nodes.map((_, i) => (still ? 1 : clamp((p - ARRIVES[i]!) / (i < NEAR ? 0.07 : 0.06))));

      for (const outer of [true, false])
        edges.forEach((e, j) => {
          const inner = e.to < NEAR;
          if (inner === outer) return;
          // A line starts at the record already shown and waits for the later one.
          const t = outCubic(Math.min(grown[e.from]!, grown[e.to]!));
          if (t <= 0) return;
          const forward = ARRIVES[e.from]! <= ARRIVES[e.to]!;
          const a = placed[forward ? e.from : e.to]!;
          const b = placed[forward ? e.to : e.from]!;
          const [width, dash] = DASH[e.kind] ?? [1.4, []];
          const hot = hotE[j]!;
          const alpha = mix(inner ? 1 : clamp((0.62 * (a[2] + b[2])) / 2 - 0.05), 0.18, dimE[j]!);
          c.globalAlpha = alpha;
          c.strokeStyle = stroke(e);
          c.lineWidth = mix(width, 2.2, hot) * (inner ? 1.35 : 1);
          c.setLineDash(dash);
          c.beginPath();
          c.moveTo(a[0], a[1]);
          c.lineTo(mix(a[0], b[0], t), mix(a[1], b[1], t));
          c.stroke();
          if (hot > 0.01) {
            c.globalAlpha = alpha * hot;
            c.strokeStyle = ink;
            c.stroke();
          }
        });
      c.setLineDash([]);
      done = new Set();
      rads = [];
      const at0 = cv!.getBoundingClientRect();
      blocks = [...el!.querySelector(".links-in")!.children].flatMap((ch) => {
        const range = document.createRange();
        range.selectNodeContents(ch);
        const b = range.getBoundingClientRect();
        return b.width ? [[b.left - at0.left - 10, b.top - at0.top - 6, b.right - at0.left + 10, b.bottom - at0.top + 6]] : [];
      });

      nodes
        .map((_, i) => i)
        .sort((a, b) => placed[a]![2] - placed[b]![2])
        .forEach((i) => {
          const s = overshoot(clamp(i ? grown[i]! * 1.5 - 0.5 : 1));
          if (s <= 0) return;
          const [px, py, k] = placed[i]!;
          const r = Math.max(0, radius(i, k) * s);
          rads[i] = r;
          const lit = mix(1, 0.3, dimN[i]!);
          c.globalAlpha = lit;
          c.fillStyle = fill(nodes[i]!);
          c.beginPath();
          if (nodes[i]!.kind === "statute") c.roundRect(px - r * 0.88, py - r * 0.88, r * 1.76, r * 1.76, r * 0.22);
          else c.arc(px, py, r, 0, 7);
          c.fill();
          c.lineWidth = 2;
          c.strokeStyle = bg;
          c.stroke();
          const rg = i ? ring[i]! : 1;
          if (rg > 0.01) {
            c.globalAlpha = lit * rg;
            c.strokeStyle = ink;
            c.beginPath();
            c.arc(px, py, r + 5, 0, 7);
            c.stroke();
          }
        });
      c.globalAlpha = 1;
      c.textBaseline = "middle";

      const boxes: number[][] = [];
      const name = (i: number, big: boolean) => {
        const alpha = i ? clamp(grown[i]! * 2 - 1) : still ? 1 : clamp(first * 3 - 1.6);
        if (alpha <= 0) return;
        const [px, py, k] = placed[i]!;
        const size = big ? (phone ? 14 : 16) : 12.5;
        const bold = `600 ${size}px ${sans}`;
        const plain = `400 ${size - 2}px ${sans}`;
        const l1 = nodes[i]!.label;
        const l2 = big && !(phone && out > 0.4) ? tie(i) : "";
        c.font = bold;
        const w1 = c.measureText(l1).width;
        c.font = plain;
        const w = Math.max(w1, l2 ? c.measureText(l2).width : 0);
        const h = l2 ? size * 2.3 : size * 1.3;
        const off = radius(i, k) + (i ? 7 : 11);
        const right = [px + off, py - h / 2];
        const leftOf = [px - off - w, py - h / 2];
        const under = [px - w / 2, py + off - (i ? 2 : 0)];
        const over = [px - w / 2, py - off - h + (i ? 2 : 0)];
        const tries = i && px >= cx ? [right, under, over, leftOf] : [leftOf, i ? under : right, i ? over : under, i ? right : over];
        const kept = side.get(i);
        const order = kept === undefined ? [0, 1, 2, 3] : [kept, ...[0, 1, 2, 3].filter((n) => n !== kept)];
        for (const n of order) {
          const [bx = 0, by = 0] = tries[n]!;
          const b = [bx - 3, by - 1, bx + w + 3, by + h + 1] as const;
          if (b[0] < left + 4 || b[2] > W - 6 || b[1] < top || b[3] > bottom) continue;
          if (blocks.some((o) => b[0] < o[2]! && b[2] > o[0]! && b[1] < o[3]! && b[3] > o[1]!)) continue;
          if (boxes.some((o) => b[0] < o[2]! && b[2] > o[0]! && b[1] < o[3]! && b[3] > o[1]!)) continue;
          const covers = placed.some((o, j) => {
            if (j === i || grown[j]! < 0.5 || (big && j >= NEAR)) return false;
            const q = radius(j, o[2]) + 2;
            return o[0] > b[0] - q && o[0] < b[2] + q && o[1] > b[1] - q && o[1] < b[3] + q;
          });
          if (covers) continue;
          side.set(i, n);
          boxes.push([...b]);
          if (l2 || !big) done.add(i);
          c.globalAlpha = alpha * mix(1, 0.3, dimN[i]!);
          c.lineJoin = "round";
          c.lineWidth = 6;
          c.strokeStyle = bg;
          const y = by + (l2 ? size * 0.6 : h / 2);
          c.font = bold;
          c.strokeText(l1, bx, y);
          c.fillStyle = ink;
          c.fillText(l1, bx, y);
          if (l2) {
            c.font = plain;
            c.strokeText(l2, bx, y + size * 1.15);
            c.fillStyle = ink2;
            c.fillText(l2, bx, y + size * 1.15);
          }
          c.globalAlpha = 1;
          return;
        }
      };

      // The section opens on the bill alone, its number inside the node.
      const open = still ? 0 : 1 - clamp(first * 3);
      if (open > 0) {
        const [px, py] = placed[0]!;
        c.globalAlpha = open;
        c.textAlign = "center";
        c.fillStyle = ink;
        c.font = `600 ${phone ? 30 : 58}px ${serif}`;
        c.fillText(nodes[0]!.label, px, py - (phone ? 8 : 12));
        c.font = `400 ${phone ? 12 : 18}px ${sans}`;
        c.fillText(nodes[0]!.sub, px, py + (phone ? 18 : 30));
        c.textAlign = "start";
        c.globalAlpha = 1;
      }
      for (let i = 0; i < NEAR; i++) name(i, true);
      if (out > 0.6 || still) for (const i of phone ? HUBS : LABELS) name(i, false);
    }

    function frame(now: number) {
      const dt = last ? clamp(now - last, 0, 50) : 16;
      last = now;
      const t = still ? 1 : goal();
      const d = t - p;
      p = Math.abs(d) < 0.0004 ? t : p + d * 0.16;
      if (!still) {
        const s = p < 0.13 ? 0 : p < 0.32 ? 1 : p < 0.51 ? 2 : p < 0.64 ? 3 : 4;
        if (s !== step) {
          items[step]?.classList.remove("on");
          items[s]?.classList.add("on");
          step = s;
        }
        bar!.style.setProperty("--p", p.toFixed(4));
      }
      if (!still && p < 0.95 && grip.held !== null) hold(null);
      // The graph turns with the pointer only while no node is held, and eases back to it after.
      if (hover < 0) {
        swayTo = mouse && !still ? (mouse.x / window.innerWidth - 0.5) * 0.16 : 0;
        const ds = swayTo - sway;
        sway = Math.abs(ds) < 0.0004 ? swayTo : sway + ds * (1 - Math.exp(-dt / 200));
      }
      const busy = ease(still ? Infinity : dt);
      draw();
      const fading = tipFrame(still ? Infinity : dt);
      // Look again at what is under a resting pointer after the graph has moved, so the last step of a turn is not missed.
      const was = hover;
      if (mouse) choose(now);
      if (hover !== was) kick();
      if (p !== t || (hover < 0 && sway !== swayTo) || busy || fading || grip.pending) kick();
      else last = 0;
    }

    /** Moves every emphasis one step towards where the held node says it should be. */
    function ease(dt: number) {
      let busy = false;
      const to = (a: number[], i: number, goal: number) => {
        const v = approach(a[i]!, goal, dt);
        if (v !== goal) busy = true;
        a[i] = v;
      };
      nodes.forEach((_, i) => {
        to(dimN, i, related(i) ? 0 : 1);
        to(ring, i, i === hover ? 1 : 0);
      });
      edges.forEach((e, j) => {
        const lit = hover >= 0 && (e.from === hover || e.to === hover);
        to(dimE, j, hover >= 0 && !lit ? 1 : 0);
        to(hotE, j, lit ? 1 : 0);
      });
      return busy;
    }

    /** The tip is for a node whose text is not drawn. It fades, follows its node, and stays off it. */
    function tipFrame(dt: number) {
      const want = hover >= 0 && !done.has(hover) ? hover : -1;
      if (tipOf !== want && tipA <= 0) {
        tipOf = want;
        tip!.hidden = want < 0;
        if (want >= 0) {
          const b = document.createElement("b");
          b.textContent = nodes[want]!.label;
          tip!.replaceChildren(b, nodes[want]!.sub);
          tipW = tip!.offsetWidth;
          tipH = tip!.offsetHeight;
        }
      }
      tipA = approach(tipA, tipOf === want && want >= 0 ? 1 : 0, dt);
      if (tipOf >= 0) {
        const [px, py] = placed[tipOf]!;
        const gap = (rads[tipOf] ?? 10) + 10;
        const y = py + gap + tipH > H - 8 ? py - gap - tipH : py + gap;
        tip!.style.transform = `translate(${clamp(px - tipW / 2, 8, W - tipW - 8)}px, ${clamp(y, 8, Math.max(8, H - tipH - 8))}px)`;
        tip!.style.opacity = String(tipA * tipA * (3 - 2 * tipA));
      }
      return tipA > 0 && tipA < 1 ? true : tipOf !== want;
    }

    function hold(i: number | null) {
      grip.set(i);
      sync(i);
    }
    function sync(i: number | null) {
      hover = i ?? -1;
      cv!.classList.toggle("hit", hover >= 0);
    }
    /** How far each node is from a point on screen; none is near while the graph is still arriving. */
    const dists = (cx: number, cy: number) => {
      const r = cv.getBoundingClientRect();
      const live = still || p >= 0.95;
      return placed.map((q) => (live ? Math.hypot(q[0] - (cx - r.left), q[1] - (cy - r.top)) : Infinity));
    };
    function choose(now: number) {
      const m = mouse;
      const { want, keep } = reach(m?.over ? dists(m.x, m.y) : placed.map(() => Infinity), grip.held);
      sync(grip.update(now, want, keep));
    }

    const onMove = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      mouse = { x: e.clientX, y: e.clientY, over: e.target === cv };
      choose(performance.now());
      kick();
    };
    // A finger lifting also "leaves" the figure; only the mouse's leaving lets go, or a second touch would find nothing held.
    const onLeave = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      mouse = null;
      hold(null);
      kick();
    };
    const onDown = (e: PointerEvent) => {
      pressed = e.pointerType;
    };
    // A touch shows the record first; a second touch opens it. A mouse opens what it holds.
    const onClick = (e: MouseEvent) => {
      const d = dists(e.clientX, e.clientY);
      if (pressed === "mouse") {
        const { want, keep } = reach(d, grip.held);
        const i = want ?? (keep ? grip.held : null);
        if (i !== null) go(nodes[i]!.href);
        return;
      }
      mouse = null;
      const near = d.indexOf(Math.min(...d));
      const i = d[near]! < 26 ? near : -1;
      if (i >= 0 && i === hover) go(nodes[i]!.href);
      else {
        hold(i >= 0 ? i : null);
        kick();
      }
    };
    // Keyboard focus on a later step's link scrolls to that step.
    const onFocus = (e: FocusEvent) => {
      const item = (e.target as HTMLElement).closest("li");
      const i = item ? items.indexOf(item) : -1;
      if (still || i < 0 || i === step) return;
      const r = el.getBoundingClientRect();
      const share = [0, 0.29, 0.47, 0.61, 1][i] ?? 0;
      window.scrollTo({ top: window.scrollY + r.top - HEAD + (r.height - pin.offsetHeight) * share, behavior: "instant" });
    };
    pin.addEventListener("pointermove", onMove);
    pin.addEventListener("pointerleave", onLeave);
    cv.addEventListener("pointerdown", onDown);
    cv.addEventListener("click", onClick);
    list.addEventListener("focusin", onFocus);
    window.addEventListener("scroll", kick, { passive: true });
    const visible = new IntersectionObserver(([e]) => {
      seen = e?.isIntersecting ?? false;
      if (seen && Math.abs(goal() - p) > 0.5) p = goal();
      kick();
    }, { rootMargin: "100px" });
    visible.observe(el);
    const resized = new ResizeObserver(kick);
    resized.observe(pin);
    void document.fonts.ready.then(kick);
    return () => {
      loop.stop();
      visible.disconnect();
      resized.disconnect();
      pin.removeEventListener("pointermove", onMove);
      pin.removeEventListener("pointerleave", onLeave);
      cv.removeEventListener("pointerdown", onDown);
      cv.removeEventListener("click", onClick);
      list.removeEventListener("focusin", onFocus);
      window.removeEventListener("scroll", kick);
    };
  }, [go]);

  return (
    <section ref={root} className="links dark-band" aria-labelledby="links-h">
      <div className="links-pin">
        <canvas aria-hidden="true" />
        <div className="k-wrap links-in">
          {head}
          <ol className="links-steps">
            {steps.map((s, i) => (
              <li key={s.heading} className={i === 0 ? "on" : undefined}>
                <h3>{s.heading}</h3>
                {s.body}
              </li>
            ))}
          </ol>
          <div className="links-foot">
            <div className="links-bar" aria-hidden="true">
              <i />
            </div>
            {foot}
          </div>
        </div>
        <div className="links-tip" aria-hidden="true" hidden />
      </div>
    </section>
  );
}
