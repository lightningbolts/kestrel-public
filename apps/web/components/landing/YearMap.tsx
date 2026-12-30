"use client";
// The home page's hero: the 2026 map (decision 0857). The server draws the states as an SVG of
// links, which is what a reader without scripts gets. With scripts, a canvas raises each state by
// the bills its legislature acted on, week by week, and the whole map locks only when the year's
// last action is counted. The canvas reads its shapes from that SVG, so they are sent once.
import Link from "next/link";
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import type { YearState } from "@/lib/landing";
import { formatCount } from "@/lib/format";
import { MenuSelect } from "@/components/MenuSelect";
import { approach, clamp, countRun, easeInOut, frameLoop, latch, mix, prefersStill, type Point } from "./motion";

export type MapState = Omit<YearState, "path">;
type Rgb = [number, number, number];
type Ring = Point[];

const WEEKS = 52;
const LAST = WEEKS - 1;
const WHOLE = "bill actions in 2026 across 52 legislatures and Congress";
/** The camera settles, then the year runs; milliseconds from the first frame. */
const CAMERA_MS = 3600;
const YEAR_FROM = 2600;
const YEAR_MS = 9500;
const END = YEAR_FROM + YEAR_MS;
/** A bill count that reads as a full-height state. */
const TALL = 9000;
/** No regular session in 2026. */
const NO_SESSION = ["tx", "mt", "nd", "nv"];
/** Too small to hit by its shape: a click near the center counts. */
const SMALL = ["dc", "ri", "de", "ct", "nj", "md", "ma", "nh", "vt", "hi"];
/** The legislature menu's button, which Escape on the map returns focus to. */
const PICK_ID = "rise-pick";
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const BG: Rgb = [14, 28, 47];
const LINE: Rgb = [127, 152, 186];
const INK = "rgb(244, 242, 238)";
const RAMP: Rgb[] = [
  [35, 64, 95],
  [69, 107, 152],
  [147, 170, 202],
  [244, 242, 238],
];

const blend = (a: Rgb, b: Rgb, t: number): Rgb => [mix(a[0], b[0], t), mix(a[1], b[1], t), mix(a[2], b[2], t)];
const css = (c: Rgb) => `rgb(${Math.round(c[0])}, ${Math.round(c[1])}, ${Math.round(c[2])})`;
const wall = (c: Rgb, k: number) => css([c[0] * k * 0.78, c[1] * k, c[2] * k * 1.28]);
function ramp(t: number): Rgb {
  const at = clamp(t) * 3;
  const i = Math.min(2, Math.floor(at));
  return blend(RAMP[i]!, RAMP[i + 1]!, at - i);
}

function weekLabel(i: number): string {
  const d = new Date(Date.UTC(2025, 11, 29 + 7 * i));
  return `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}${i ? "" : ", 2025"}`;
}

/** "M x y l dx dy …z" in fifths of a map unit, back to rings of points, all wound one way. */
function readRings(d: string): Ring[] {
  return d
    .split("z")
    .filter(Boolean)
    .map((part) => {
      const n = (part.slice(1).match(/-?\d+/g) ?? []).map(Number);
      const ring: Ring = [];
      let x = 0;
      let y = 0;
      for (let i = 0; i + 1 < n.length; i += 2) ring.push([(x += n[i]!) / 5, (y += n[i + 1]!) / 5]);
      let area = 0;
      ring.forEach((p, i) => {
        const q = ring[(i + 1) % ring.length]!;
        area += p[0] * q[1] - q[0] * p[1];
      });
      return area < 0 ? ring.reverse() : ring;
    });
}

const ringLength = (r: Ring) => r.reduce((s, p, i) => (i ? s + Math.hypot(p[0] - r[i - 1]![0], p[1] - r[i - 1]![1]) : 0), 0);

/** The ring without points under a pixel apart once the map is small. */
function thin(r: Ring): Ring {
  const out: Ring = [r[0]!];
  for (const p of r) {
    const q = out[out.length - 1]!;
    if (Math.hypot(p[0] - q[0], p[1] - q[1]) >= 2.2) out.push(p);
  }
  return out.length > 3 ? out : r;
}

function shape(state: MapState, d: string) {
  const rings = readRings(d);
  const busy = state.weeks.filter(Boolean).sort((a, b) => a - b);
  const top = Math.max(busy[Math.floor(busy.length * 0.9)] ?? 1, 60);
  const sum = state.weeks.reduce((a, b) => a + b, 0) || 1;
  const [cx = 0, cy = 0] = state.center ?? [];
  let run = 0;
  return {
    key: state.key,
    rings,
    thin: rings.map(thin),
    length: Math.max(...rings.map(ringLength)),
    center: [cx, cy] as Point,
    /** This week's activity, the share of the year done by each week, and the year's height. */
    level: state.weeks.map((a) => Math.pow(clamp(a / top), 0.75)),
    share: state.weeks.map((a) => (run += a) / sum),
    year: Math.sqrt(clamp(state.bills / TALL)),
    /** Distance from Washington State, where the camera starts. */
    far: Math.hypot(cx - 118, cy - 88),
    height: 0,
    tint: 0,
    lift: 0,
    ring: 0,
    path: null as Path2D | null,
    hit: null as Path2D | null,
  };
}

type Camera = { z: number; cx: number; cy: number; tilt: number; ox: number; oy: number };

function projector(c: Camera, yaw: number) {
  const ct = Math.cos(c.tilt);
  const st = Math.sin(c.tilt);
  const cy = Math.cos(yaw);
  const sy = Math.sin(yaw);
  const depth = 2100 * c.z;
  return (px: number, py: number, h: number): Point => {
    const x = (px - c.cx) * c.z;
    const y = (py - c.cy) * c.z;
    const x2 = x * cy - y * sy;
    const y2 = x * sy + y * cy;
    const k = depth / (depth - (y2 * st + h * c.z * ct));
    return [c.ox + x2 * k, c.oy + (y2 * ct - h * c.z * st) * k];
  };
}

type Controls = { toggle(): void; scrub(week: number): void; choose(key: string | null): void };

export function YearMap({ states, weeks, copy, map, months, source }: {
  states: MapState[];
  weeks: number[];
  /** The headline block, the SVG map, the month names, and the source line, drawn on the server. */
  copy: ReactNode;
  map: ReactNode;
  months: ReactNode;
  source: ReactNode;
}) {
  const hero = useRef<HTMLElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const foot = useRef<HTMLDivElement>(null);
  const count = useRef<HTMLParagraphElement>(null);
  const line = useRef<HTMLParagraphElement>(null);
  const range = useRef<HTMLInputElement>(null);
  const controls = useRef<Controls | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [button, setButton] = useState("Pause");

  const total = weeks.reduce((a, b) => a + b, 0);
  const tallest = Math.max(...weeks);

  useEffect(() => {
    const root = hero.current;
    const cv = canvas.current;
    const x = cv?.getContext("2d");
    const footer = foot.current;
    const text = root?.querySelector<HTMLElement>(".rise-copy");
    if (!root || !cv || !x || !footer || !text || !count.current || !line.current || !range.current) return;
    const [number, words, slider] = [count.current, line.current, range.current];
    const bars = [...root.querySelectorAll(".rise-year rect")];
    const still = prefersStill();
    const byKey = new Map(states.map((s) => [s.key, s]));
    const shapes = [...root.querySelectorAll<SVGPathElement>(".rise-map path")]
      .flatMap((p) => {
        const s = byKey.get(p.dataset.key ?? "");
        return s ? [shape(s, p.getAttribute("d") ?? "")] : [];
      })
      .sort((a, b) => a.center[1] - b.center[1]);
    let run = 0;
    const upTo = weeks.map((a) => (run += a));

    let W = 0;
    let H = 0;
    let dpr = 1;
    let fit: Camera | null = null;
    let project = projector({ z: 1, cx: 0, cy: 0, tilt: 0, ox: 0, oy: 0 }, 0);
    let yaw = 0;
    let yawTo = 0;
    /** Where the pointer would turn the map; applied only while no state is held (decision 0868). */
    let yawGoal = 0;
    /** The week the reader dragged to, or -1 while the year plays. */
    let week = -1;
    let chosen: string | null = null;
    let hover: string | null = null;
    const grip = latch<string>();
    let ptr: { clientX: number; clientY: number; over: boolean } | null = null;
    let dirty = true;
    let last = performance.now();
    let clock = still ? END : 0;
    let playing = !still;
    /** Time since the last action was counted: the map locks outward from Washington. */
    let locked = 0;
    let seen = true;
    let shown = -9;

    const loop = frameLoop(frame);
    const kick = () => {
      if (!seen || document.hidden) return;
      loop.ask();
    };
    const wake = () => {
      last = performance.now();
      kick();
    };
    const touch = () => {
      dirty = true;
      wake();
    };
    const label = () => setButton(playing ? "Pause" : clock >= END || week >= 0 ? "Play 2026" : "Play");

    function size() {
      if (!cv || !text || !footer) return;
      W = cv.clientWidth;
      H = cv.clientHeight;
      dpr = Math.min(W < 600 ? 1.5 : 2, window.devicePixelRatio || 1);
      const box = cv.getBoundingClientRect();
      cv.style.setProperty("--mt", `${text.getBoundingClientRect().bottom - box.top}px`);
      cv.style.setProperty("--mb", `${box.bottom - footer.getBoundingClientRect().top}px`);
      cv.width = W * dpr;
      cv.height = H * dpr;
      fit = null;
      touch();
    }

    /** Where the camera ends: the whole country in the space between the words and the controls. */
    function rest(): Camera {
      if (fit) return fit;
      const narrow = W < 900;
      const base: Camera = { z: 1, cx: 487, cy: 305, tilt: W < 700 ? 0.6 : 1.07, ox: 0, oy: 0 };
      const p = projector(base, 0);
      let left = 1e9;
      let right = -1e9;
      let up = 1e9;
      let down = -1e9;
      for (const s of shapes)
        for (const r of s.rings)
          for (const v of r) {
            const q = p(v[0], v[1], 0);
            left = Math.min(left, q[0]);
            right = Math.max(right, q[0]);
            down = Math.max(down, q[1]);
            up = Math.min(up, p(v[0], v[1], 40)[1]);
          }
      const from = text!.offsetTop + text!.offsetHeight + (narrow ? 14 : 6);
      const to = H - footer!.offsetHeight - (narrow ? 10 : 4);
      const z = Math.max(0.05, Math.min((W - (narrow ? 20 : W * 0.04)) / (right - left), (to - from) / (down - up)));
      return (fit = { ...base, z, ox: W / 2 - ((left + right) / 2) * z, oy: (from + to) / 2 - ((up + down) / 2) * z });
    }

    function camera(p: number): Camera {
      const r = rest();
      const e = easeInOut(p);
      const pan = easeInOut(clamp(p * 1.15));
      const close = Math.max(W / 210, H / 150);
      return {
        z: Math.exp(mix(Math.log(close), Math.log(r.z), e)),
        cx: mix(118, r.cx, pan),
        cy: mix(88, r.cy, pan),
        tilt: r.tilt * easeInOut(clamp(p * 1.5 - 0.5)),
        ox: mix(W * 0.5, r.ox, e),
        oy: mix(H * 0.56, r.oy, e),
      };
    }

    const onScreen = (r: Ring) => {
      let left = 1e9;
      let right = -1e9;
      let up = 1e9;
      let down = -1e9;
      for (const p of r) {
        left = Math.min(left, p[0]);
        right = Math.max(right, p[0]);
        up = Math.min(up, p[1]);
        down = Math.max(down, p[1]);
      }
      return right > -20 && left < W + 20 && down > -20 && up < H + 80;
    };

    function draw(c: Camera, outline: number) {
      if (!x) return;
      project = projector(c, yaw);
      x.setTransform(dpr, 0, 0, dpr, 0, 0);
      x.clearRect(0, 0, W, H);
      x.lineJoin = "round";
      for (const s of shapes) {
        const rings = c.z < 0.7 ? s.thin : s.rings;
        const h = s.height * 46 + s.lift * 16;
        const color = blend(BG, ramp(s.year * 0.96 + 0.02), s.tint);
        const tops = rings.map((r) => r.map((p) => project(p[0], p[1], h)));
        if (!tops.some(onScreen)) {
          s.path = s.hit = null;
          continue;
        }
        if (h > 0.3) {
          const light = new Path2D();
          const shade = new Path2D();
          rings.forEach((r, ri) => {
            const top = tops[ri]!;
            const first = project(r[0]![0], r[0]![1], 0);
            let a = first;
            r.forEach((_, i) => {
              const j = (i + 1) % r.length;
              const b = j ? project(r[j]![0], r[j]![1], 0) : first;
              // Only the walls that face the reader.
              if (b[0] < a[0]) {
                const g = b[1] > a[1] ? shade : light;
                g.moveTo(a[0], a[1]);
                g.lineTo(b[0], b[1]);
                g.lineTo(top[j]![0], top[j]![1]);
                g.lineTo(top[i]![0], top[i]![1]);
                g.closePath();
              }
              a = b;
            });
          });
          x.lineWidth = 0.6;
          for (const [g, k] of [[light, 0.5], [shade, 0.36]] as const) {
            x.fillStyle = x.strokeStyle = wall(color, k);
            x.fill(g);
            x.stroke(g);
          }
        }
        const path = new Path2D();
        for (const r of tops) {
          r.forEach((q, i) => (i ? path.lineTo(q[0], q[1]) : path.moveTo(q[0], q[1])));
          path.closePath();
        }
        s.path = path;
        // A lifted state is hit where it stands as well as where it is raised: if only the raised face counted,
        // the pointer on the footprint would let go, the state would drop back, and it would be picked up again.
        s.hit = null;
        if (s.lift > 0.01) {
          s.hit = new Path2D();
          for (const r of rings) {
            r.forEach((p, i) => {
              const q = project(p[0], p[1], s.height * 46);
              if (i) s.hit!.lineTo(q[0], q[1]);
              else s.hit!.moveTo(q[0], q[1]);
            });
            s.hit.closePath();
          }
        }
        if (s.tint > 0.004 || h > 0.3) {
          x.fillStyle = css(color);
          x.fill(path);
        }
        const t = clamp(outline * 1.5 - (s.far / 900) * 0.5);
        if (t > 0) {
          x.strokeStyle = css(blend(LINE, BG, Math.pow(s.tint, 5)));
          x.lineWidth = outline < 1 ? 1.5 : clamp(c.z * 0.75, 0.8, 1.4);
          if (t < 1) {
            const l = s.length * c.z * 1.05;
            x.setLineDash([l * t, l * 2]);
          }
          x.stroke(path);
          x.setLineDash([]);
        }
        if (s.ring > 0.01) {
          x.globalAlpha = s.ring;
          x.strokeStyle = INK;
          x.lineWidth = 2.2;
          x.stroke(path);
          x.globalAlpha = 1;
        }
      }
    }

    function readout(w: number, whole: boolean) {
      const i = clamp(Math.floor(w), 0, LAST);
      const before = i ? upTo[i - 1]! : 0;
      number.textContent = formatCount(Math.round(whole ? total : week >= 0 ? upTo[i]! : before + weeks[i]! * Math.min(1, w - i)));
      const key = whole ? -1 : i;
      if (key === shown) return;
      shown = key;
      words.textContent = whole ? WHOLE : `bill actions logged through the week of ${weekLabel(i)}`;
      bars.forEach((b, j) => b.classList.toggle("p", whole || j <= i));
      slider.value = String(whole ? LAST : i);
      slider.setAttribute("aria-valuetext", whole ? "All of 2026" : `Through the week of ${weekLabel(i)}`);
    }

    function frame(now: number) {
      const dt = clamp(now - last, 0, 50);
      last = now;
      if (playing) clock += dt;
      // Nothing turns under a held state: the turn stops where it is, and goes on after the let-go.
      yawTo = hover === null ? yawGoal : yaw;
      yaw += (yawTo - yaw) * (1 - Math.exp(-dt / 270));
      if (ptr && grip.pending) probe(now);
      let moving = playing || Math.abs(yawTo - yaw) > 0.0004 || grip.pending;
      if (playing && clock >= END) {
        playing = false;
        locked = 0;
        label();
      }
      const dragged = week >= 0;
      const whole = dragged ? week === LAST : clock >= END;
      const w = dragged ? week + 0.999 : WEEKS * countRun((clock - YEAR_FROM) / YEAR_MS);
      const i = Math.min(LAST, Math.floor(w));
      if (whole) locked += dt;
      for (const s of shapes) {
        let height = 0;
        let tint = 0;
        // Nothing is whole until the year's last action is counted.
        if (whole && (dragged || still || locked > s.far * 0.95)) {
          height = s.year;
          tint = 1;
        } else if (dragged || clock > YEAR_FROM) {
          const done = mix(i ? s.share[i - 1]! : 0, s.share[i]!, Math.min(1, w - i));
          height = s.year * done * 0.7 + (dragged || whole ? 0 : s.level[i]! * 0.1);
          tint = done ? 0.1 + 0.5 * done : 0;
        }
        const k = still ? 1 : 1 - Math.exp(-dt / (whole ? 210 : 150));
        const lift = ((s.key === chosen || s.key === hover ? 1 : 0) - s.lift) * (still ? 1 : 1 - Math.exp(-dt / 90));
        if (Math.abs(height - s.height) > 0.002 || Math.abs(tint - s.tint) > 0.002 || Math.abs(lift) > 0.002) moving = true;
        if (whole && !dragged && locked < 1100) moving = true;
        s.height += (height - s.height) * k;
        s.tint += (tint - s.tint) * k;
        s.lift += lift;
        const ring = approach(s.ring, s.key === chosen || s.key === hover ? 1 : 0, still ? Infinity : dt);
        if (ring !== (s.key === chosen || s.key === hover ? 1 : 0)) moving = true;
        s.ring = ring;
      }
      if (moving || dirty) {
        dirty = false;
        readout(w, whole);
        draw(camera(clamp(clock / CAMERA_MS)), clamp(clock / 2400));
        // The map may have moved under a resting pointer: look again at what is there.
        probe(now);
      }
      if (moving) kick();
    }

    const at = (e: { clientX: number; clientY: number }): string | null => {
      const r = cv.getBoundingClientRect();
      const px = e.clientX - r.left;
      const py = e.clientY - r.top;
      x.setTransform(1, 0, 0, 1, 0, 0);
      for (let i = shapes.length - 1; i >= 0; i--) {
        const s = shapes[i]!;
        if ((s.path && x.isPointInPath(s.path, px, py)) || (s.hit && x.isPointInPath(s.hit, px, py))) return s.key;
      }
      let best: string | null = null;
      let near = 20;
      for (const s of shapes) {
        if (!SMALL.includes(s.key)) continue;
        const p = project(s.center[0], s.center[1], s.height * 46);
        const d = Math.hypot(p[0] - px, p[1] - py);
        if (d < near) {
          near = d;
          best = s.key;
        }
      }
      return best;
    };

    controls.current = {
      toggle() {
        if (playing) playing = false;
        else {
          if (clock >= END || week >= 0) {
            week = -1;
            clock = CAMERA_MS;
            locked = 0;
            for (const s of shapes) s.height = s.tint = 0;
          }
          playing = true;
        }
        label();
        touch();
      },
      scrub(to) {
        week = to;
        playing = false;
        clock = END;
        label();
        touch();
      },
      choose(key) {
        chosen = key;
        setSelected(key);
        touch();
      },
    };

    /**
     * The state the pointer holds is the one a click would open: the state under it, taken at once. Only
     * empty map is waited out (a border sliver, a gap), and then the highlight ends for good.
     */
    const probe = (now: number) => {
      if (!ptr) return;
      const key = grip.update(now, clock < CAMERA_MS || !ptr.over ? null : at(ptr), false);
      // A let-go waits for a later frame, which reduced motion does not otherwise ask for.
      if (grip.pending) kick();
      if (key === hover) return;
      hover = key;
      cv.classList.toggle("hit", Boolean(key));
      touch();
    };
    const onMove = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      ptr = { clientX: e.clientX, clientY: e.clientY, over: e.target === cv };
      if (!still) {
        yawGoal = (e.clientX / window.innerWidth - 0.5) * -0.09;
        kick();
      }
      probe(performance.now());
    };
    const onLeave = () => {
      ptr = null;
      yawGoal = 0;
      grip.set(null);
      if (hover === null) return;
      hover = null;
      cv.classList.remove("hit");
      touch();
    };
    const onClick = (e: MouseEvent) => {
      if (clock < CAMERA_MS) return;
      const key = at(e) ?? hover;
      controls.current?.choose(key === chosen ? null : key);
    };
    const onKey = (e: KeyboardEvent) => {
      // An Escape the open menu used to close itself leaves the chosen state alone.
      if (e.key !== "Escape" || !chosen || e.defaultPrevented) return;
      controls.current?.choose(null);
      document.getElementById(PICK_ID)?.focus();
    };
    root.addEventListener("pointermove", onMove);
    root.addEventListener("pointerleave", onLeave);
    cv.addEventListener("click", onClick);
    document.addEventListener("keydown", onKey);
    document.addEventListener("visibilitychange", wake);
    const resized = new ResizeObserver(size);
    resized.observe(root);
    // Nothing runs once the map has left the screen.
    const visible = new IntersectionObserver(([e]) => {
      seen = e?.isIntersecting ?? true;
      if (seen) wake();
    });
    visible.observe(root);
    let gone = false;
    void document.fonts.ready.then(() => {
      if (!gone) size();
    });
    if (still) label();
    return () => {
      gone = true;
      loop.stop();
      controls.current = null;
      root.removeEventListener("pointermove", onMove);
      root.removeEventListener("pointerleave", onLeave);
      cv.removeEventListener("click", onClick);
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("visibilitychange", wake);
      resized.disconnect();
      visible.disconnect();
    };
  }, [states, weeks, total]);

  const state = states.find((s) => s.key === selected) ?? null;
  return (
    <section ref={hero} className="rise dark-band" aria-labelledby="rise-h">
      <Fragment key="map">{map}</Fragment>
      <canvas ref={canvas} aria-hidden="true" />
      <div className="rise-in">
        <Fragment key="copy">{copy}</Fragment>
        <aside className={`rise-card${state ? " on" : ""}${(state?.center?.[0] ?? 0) > 560 ? " l" : ""}`} aria-live="polite">
          {state ? (
            <>
              <button type="button" className="rise-x" aria-label="Close" onClick={() => controls.current?.choose(null)}>
                ×
              </button>
              <h2>{state.name}</h2>
              <dl>
                <div>
                  <dt>bills with action in 2026</dt>
                  <dd>{formatCount(state.bills)}</dd>
                </div>
                <div>
                  <dt>enacted</dt>
                  <dd>{formatCount(state.enacted)}</dd>
                </div>
              </dl>
              {NO_SESSION.includes(state.key) ? (
                <p>No regular session in 2026.</p>
              ) : state.law ? (
                <p>
                  One of its new laws is <Link className="bill-no" href={state.law.href}>{state.law.bill}</Link>, {state.law.title}
                </p>
              ) : null}
              <p>
                <Link className="k-quiet" href={`/dashboards/${state.key}`}>
                  See the {state.name} dashboard
                </Link>
              </p>
            </>
          ) : null}
        </aside>
        <div ref={foot} className="rise-foot">
          <div className="rise-read">
            <div>
              <p ref={count} className="rise-n">{formatCount(total)}</p>
              <p ref={line} className="rise-l">{WHOLE}</p>
            </div>
            <div className="rise-ctl">
              <MenuSelect
                id={PICK_ID}
                label="Choose a legislature"
                placeholder="Choose a legislature"
                options={[{ value: "", label: "Choose a legislature" }, ...states.map((s) => ({ value: s.key, label: s.name }))]}
                value={selected ?? ""}
                onChange={(v) => controls.current?.choose(v || null)}
              />
              <button type="button" className="btn" onClick={() => controls.current?.toggle()}>
                {button}
              </button>
            </div>
          </div>
          <div className="rise-year">
            <svg preserveAspectRatio="none" viewBox="0 0 520 44" aria-hidden="true">
              {weeks.map((a, i) => {
                const h = Math.max(1.5, Math.sqrt(a / tallest) * 43);
                return <rect key={i} x={i * 10 + 1} y={(44 - h).toFixed(1)} width="8" height={h.toFixed(1)} />;
              })}
            </svg>
            <input
              ref={range}
              type="range"
              min={0}
              max={LAST}
              defaultValue={LAST}
              aria-label="Week of 2026"
              onInput={(e) => controls.current?.scrub(Number(e.currentTarget.value))}
            />
            <Fragment key="months">{months}</Fragment>
          </div>
          <Fragment key="source">{source}</Fragment>
        </div>
      </div>
    </section>
  );
}
