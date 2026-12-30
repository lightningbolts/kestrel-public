import type { ComponentChildren } from "preact";
import { useId, useMemo, useState } from "preact/hooks";
import { GROUP_COLORS, cylinderPath, edgePath, type EdgeRoute, type Group } from "../lib/geometry";

export interface GNode {
  id: string;
  x: number;
  y: number;
  w: number;
  h: number;
  label: string;
  g?: Group;
  shape?: "box" | "db" | "pill";
}

export interface GEdge extends EdgeRoute {
  id: `${string}>${string}`;
  label?: string;
  dashed?: boolean;
  lx?: number;
  ly?: number;
}

export interface GZone {
  x: number;
  y: number;
  w: number;
  h: number;
  label: string;
  g?: Group;
}

export interface Flow {
  id: string;
  label: string;
  edges: GEdge["id"][];
  caption: string;
}

interface Props {
  title: string;
  w: number;
  h: number;
  nodes: GNode[];
  edges: GEdge[];
  zones?: GZone[];
  /** Show every edge label, not only the highlighted ones. */
  labels?: boolean;
  flows?: Flow[];
  details?: Record<string, { title: string; body: ComponentChildren }>;
  hint?: string;
}

const ends = (id: string) => id.split(">") as [string, string];

export function Graph(p: Props) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const [sel, setSel] = useState<string | null>(null);
  const [flow, setFlow] = useState<string | null>(null);
  const byId = useMemo(() => Object.fromEntries(p.nodes.map((n) => [n.id, n])), [p.nodes]);

  let hotEdges: Set<string> | null = null;
  let hotNodes: Set<string> | null = null;
  if (sel) {
    hotEdges = new Set(p.edges.filter((e) => ends(e.id).includes(sel)).map((e) => e.id));
    hotNodes = new Set([sel, ...[...hotEdges].flatMap(ends)]);
  } else if (flow) {
    const f = p.flows?.find((x) => x.id === flow);
    hotEdges = new Set(f?.edges ?? []);
    hotNodes = new Set([...hotEdges].flatMap(ends));
  }

  const pick = (id: string) => {
    setFlow(null);
    setSel((s) => (s === id ? null : id));
  };
  const detail = sel ? p.details?.[sel] : undefined;
  const activeFlow = flow ? p.flows?.find((f) => f.id === flow) : undefined;

  return (
    <div class="graph-wrap">
      {p.flows && (
        <div class="seg" role="group" aria-label="Highlight a flow">
          <button
            class={!flow && !sel ? "on" : ""}
            onClick={() => {
              setFlow(null);
              setSel(null);
            }}
          >
            Everything
          </button>
          {p.flows.map((f) => (
            <button
              key={f.id}
              class={flow === f.id ? "on" : ""}
              onClick={() => {
                setSel(null);
                setFlow(f.id);
              }}
            >
              {f.label}
            </button>
          ))}
        </div>
      )}
      <div class={p.details ? "graph-grid" : ""}>
        <svg
          class={`graph${p.labels ? " labels" : ""}`}
          viewBox={`0 0 ${p.w} ${p.h}`}
          role="img"
          aria-label={p.title}
        >
          <defs>
            {[
              ["a", "#94a3b8"],
              ["h", "#d97706"],
            ].map(([k, c]) => (
              <marker
                key={k}
                id={`m${k}${uid}`}
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="7"
                markerHeight="7"
                orient="auto-start-reverse"
              >
                <path d="M0,0 L10,5 L0,10 z" fill={c} />
              </marker>
            ))}
          </defs>
          {p.zones?.map((z) => (
            <g class="zone" key={z.label}>
              <rect x={z.x} y={z.y} width={z.w} height={z.h} rx={12} />
              <text x={z.x + 12} y={z.y + 18} fill={z.g ? GROUP_COLORS[z.g].stroke : undefined}>
                {z.label}
              </text>
            </g>
          ))}
          {p.edges.map((e) => {
            const [f, t] = ends(e.id);
            const { d } = edgePath(byId[f]!, byId[t]!, e);
            const hot = hotEdges?.has(e.id);
            const cls = `edge${hot ? " hot" : hotEdges ? " dim" : ""}`;
            return (
              <path
                key={e.id}
                class={cls}
                d={d}
                stroke-dasharray={e.dashed && !hot ? "5 4" : undefined}
                marker-end={`url(#m${hot ? "h" : "a"}${uid})`}
              />
            );
          })}
          {p.nodes.map((n) => {
            const c = GROUP_COLORS[n.g ?? "ext"];
            const lines = n.label.split("\n");
            const cy = n.y + n.h / 2 + (n.shape === "db" ? 6 : 0);
            const cls = `node${hotNodes && !hotNodes.has(n.id) ? " dim" : ""}${sel === n.id ? " sel" : ""}${
              p.details ? " clickable" : ""
            }`;
            return (
              <g
                key={n.id}
                class={cls}
                tabIndex={p.details ? 0 : undefined}
                role={p.details ? "button" : undefined}
                aria-label={p.details ? lines.join(" ") : undefined}
                onClick={p.details ? () => pick(n.id) : undefined}
                onKeyDown={(ev) => {
                  if (p.details && (ev.key === "Enter" || ev.key === " ")) {
                    ev.preventDefault();
                    pick(n.id);
                  }
                }}
              >
                {n.shape === "db" ? (
                  <>
                    <path class="shape" d={cylinderPath(n)} fill={c.fill} stroke={c.stroke} />
                    <path
                      d={`M${n.x},${n.y + 10} a${n.w / 2},10 0 0 0 ${n.w},0`}
                      fill="none"
                      stroke={c.stroke}
                      stroke-width="1.6"
                    />
                  </>
                ) : (
                  <rect
                    class="shape"
                    x={n.x}
                    y={n.y}
                    width={n.w}
                    height={n.h}
                    rx={n.shape === "pill" ? n.h / 2 : 8}
                    fill={c.fill}
                    stroke={c.stroke}
                  />
                )}
                <text x={n.x + n.w / 2} text-anchor="middle" dominant-baseline="middle">
                  {lines.map((ln, i) => (
                    <tspan key={i} x={n.x + n.w / 2} y={cy + (i - (lines.length - 1) / 2) * 15} class={i === 0 ? "t1" : ""}>
                      {ln}
                    </tspan>
                  ))}
                </text>
              </g>
            );
          })}
          {p.edges.map((e) => {
            if (!e.label) return null;
            const [f, t] = ends(e.id);
            const { mx, my } = edgePath(byId[f]!, byId[t]!, e);
            const hot = hotEdges?.has(e.id);
            return (
              <text
                key={e.id}
                class={`elabel${hot ? " on" : hotEdges ? " dim" : ""}`}
                x={mx + (e.lx ?? 0)}
                y={my + (e.ly ?? 0) + 4}
                text-anchor="middle"
              >
                {e.label}
              </text>
            );
          })}
        </svg>
        {p.details && (
          <aside class="detail" aria-live="polite">
            {detail ? (
              <>
                <h4>{detail.title}</h4>
                {detail.body}
              </>
            ) : activeFlow ? (
              <>
                <h4>{activeFlow.label}</h4>
                <p>{activeFlow.caption}</p>
              </>
            ) : (
              <p class="muted">{p.hint ?? "Click a box to see what it does and how it connects."}</p>
            )}
          </aside>
        )}
      </div>
      {!p.details && activeFlow && <p class="caption">{activeFlow.caption}</p>}
    </div>
  );
}
