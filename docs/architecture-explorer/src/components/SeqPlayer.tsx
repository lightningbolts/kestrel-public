import type { ComponentChildren } from "preact";
import { useEffect, useId, useRef, useState } from "preact/hooks";
import { GROUP_COLORS, prefersReducedMotion, type Group } from "../lib/geometry";

export interface Actor {
  id: string;
  label: string;
  g?: Group;
}

export interface Step {
  from: string;
  to: string;
  msg: string;
  note?: ComponentChildren;
  reply?: boolean;
}

interface Props {
  title: string;
  actors: Actor[];
  steps: Step[];
  intro?: string;
  w?: number;
}

const ROW = 44;
const HEAD = 50;

export function SeqPlayer({ title, actors, steps, intro, w = 1100 }: Props) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const [cur, setCur] = useState(-1);
  const [playing, setPlaying] = useState(false);
  const tok = useRef<SVGCircleElement>(null);
  const col = (w - 20) / actors.length;
  const xOf = (id: string) => 10 + col * actors.findIndex((a) => a.id === id) + col / 2;
  const yOf = (i: number) => HEAD + 44 + i * ROW;
  const H = yOf(steps.length) + 4;

  useEffect(() => {
    if (!playing) return;
    if (cur >= steps.length - 1) {
      setPlaying(false);
      return;
    }
    const t = setTimeout(() => setCur((c) => c + 1), cur < 0 ? 0 : 2300);
    return () => clearTimeout(t);
  }, [playing, cur, steps.length]);

  useEffect(() => {
    const el = tok.current;
    const s = steps[cur];
    if (!el || !s) return;
    const a = xOf(s.from);
    const b = xOf(s.to);
    const y = yOf(cur);
    const self = s.from === s.to;
    const place = (t: number) => {
      const x = self ? a + 44 * Math.sin(Math.PI * t) : a + (b - a) * t;
      el.setAttribute("cx", String(x));
      el.setAttribute("cy", String(self ? y - 8 + 16 * t : y));
    };
    if (prefersReducedMotion()) return place(1);
    let raf = 0;
    const start = performance.now();
    const frame = (now: number) => {
      const t = Math.min(1, (now - start) / 650);
      place(t);
      if (t < 1) raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [cur]);

  const step = steps[cur];
  return (
    <div class="seq">
      <div class="ctrl">
        <button onClick={() => setCur(-1)} disabled={cur < 0}>
          Reset
        </button>
        <button onClick={() => setCur((c) => Math.max(-1, c - 1))} disabled={cur < 0}>
          Prev
        </button>
        <button
          class="primary"
          onClick={() => {
            if (!playing && cur >= steps.length - 1) setCur(-1);
            setPlaying((p) => !p);
          }}
        >
          {playing ? "Pause" : "Play"}
        </button>
        <button onClick={() => setCur((c) => Math.min(steps.length - 1, c + 1))} disabled={cur >= steps.length - 1}>
          Next
        </button>
        <button onClick={() => setCur(steps.length - 1)}>Show all</button>
        <span class="count">
          {Math.max(0, cur + 1)} / {steps.length}
        </span>
      </div>
      <div class="caption" aria-live="polite">
        {step ? (
          <>
            <b>
              {cur + 1}. {step.msg}
            </b>
            {step.note && <div>{step.note}</div>}
          </>
        ) : (
          <span class="muted">{intro ?? "Press Play, or Next to go one step at a time. Click any message to jump to it."}</span>
        )}
      </div>
      <svg class="seqsvg" viewBox={`0 0 ${w} ${H}`} role="img" aria-label={title}>
        <defs>
          <marker id={`k${uid}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" fill="#334155" />
          </marker>
          <marker id={`h${uid}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" fill="#d97706" />
          </marker>
        </defs>
        {actors.map((a) => {
          const x = xOf(a.id);
          const c = GROUP_COLORS[a.g ?? "ext"];
          const lines = a.label.split("\n");
          return (
            <g key={a.id}>
              <line class="life" x1={x} y1={10 + HEAD} x2={x} y2={H} />
              <rect x={x - col / 2 + 5} y={10} width={col - 10} height={HEAD} rx={8} fill={c.fill} stroke={c.stroke} stroke-width="1.5" />
              <text class="plabel" text-anchor="middle" dominant-baseline="middle">
                {lines.map((ln, i) => (
                  <tspan key={i} x={x} y={10 + HEAD / 2 + (i - (lines.length - 1) / 2) * 14} class={i === 0 ? "t1" : ""}>
                    {ln}
                  </tspan>
                ))}
              </text>
            </g>
          );
        })}
        {steps.map((s, i) => {
          const a = xOf(s.from);
          const b = xOf(s.to);
          const y = yOf(i);
          const self = s.from === s.to;
          const state = i < cur ? "past" : i === cur ? "cur" : "future";
          const marker = `url(#${state === "cur" ? "h" : "k"}${uid})`;
          const dir = b > a ? 1 : -1;
          return (
            <g key={i} class={`msg ${state}`} onClick={() => (setPlaying(false), setCur(i))}>
              <rect x={Math.min(a, b) - 12} y={y - 22} width={Math.max(Math.abs(b - a), 220) + 24} height={ROW - 4} fill="transparent" />
              {self ? (
                <path class="mline" d={`M${a},${y - 8} h44 v16 h-40`} marker-end={marker} />
              ) : (
                <line class={`mline${s.reply ? " reply" : ""}`} x1={a} y1={y} x2={b - dir * 2} y2={y} marker-end={marker} />
              )}
              <circle class="num" cx={a} cy={self ? y - 8 : y} r={9} />
              <text class="numt" x={a} y={(self ? y - 8 : y) + 3.5} text-anchor="middle">
                {i + 1}
              </text>
              <text class="mtext" x={self ? a + 54 : (a + b) / 2} y={self ? y + 4 : y - 8} text-anchor={self ? "start" : "middle"}>
                {s.msg}
              </text>
            </g>
          );
        })}
        <circle ref={tok} class="tok" r={6} cx={-20} cy={-20} visibility={cur < 0 ? "hidden" : "visible"} />
      </svg>
    </div>
  );
}
