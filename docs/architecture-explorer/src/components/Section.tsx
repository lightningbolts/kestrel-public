import type { ComponentChildren } from "preact";

export function Section(p: { id: string; n?: number; title: string; lead?: ComponentChildren; children: ComponentChildren }) {
  return (
    <section id={p.id}>
      <h2>
        {p.n !== undefined && <span class="num-badge">{p.n}</span>}
        {p.title}
      </h2>
      {p.lead && <p class="lead">{p.lead}</p>}
      {p.children}
    </section>
  );
}

/** Talking points for the interview. Hidden when speaker notes are off. */
export function Notes({ children }: { children: ComponentChildren }) {
  return (
    <aside class="notes">
      <div class="notes-h">Speaker notes</div>
      {children}
    </aside>
  );
}

export interface BarSeg {
  value: number;
  color: string;
  label: string;
}

/** Horizontal stacked bars; each row's length is relative to the largest total. */
export function StackedBars({ rows, unit }: { rows: { label: string; segs: BarSeg[]; note?: string }[]; unit: string }) {
  const max = Math.max(...rows.map((r) => r.segs.reduce((s, x) => s + x.value, 0)));
  const legend = new Map<string, string>();
  rows.forEach((r) => r.segs.forEach((s) => legend.set(s.label, s.color)));
  return (
    <div class="bars">
      {rows.map((r) => {
        const total = r.segs.reduce((s, x) => s + x.value, 0);
        return (
          <div class="bar-row" key={r.label}>
            <div class="bar-label">{r.label}</div>
            <div class="bar-track">
              <div class="bar-fill" style={{ width: `${(total / max) * 100}%` }}>
                {r.segs
                  .filter((s) => s.value > 0)
                  .map((s) => (
                    <div
                      key={s.label}
                      class="bar-seg"
                      style={{ flex: s.value, background: s.color }}
                      title={`${s.label}: ${s.value} ${unit}`}
                    >
                      {s.value / max > 0.035 ? s.value : ""}
                    </div>
                  ))}
              </div>
            </div>
            <div class="bar-total">
              {total}
              {r.note && <span class="muted"> {r.note}</span>}
            </div>
          </div>
        );
      })}
      {legend.size > 1 && (
        <div class="legend">
          {[...legend].map(([label, color]) => (
            <span key={label}>
              <i style={{ background: color }} />
              {label}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
