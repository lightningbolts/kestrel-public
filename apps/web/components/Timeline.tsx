// The bill timeline (spec section 6): origin chamber and second chamber lanes plus an executive
// lane (one chamber lane in a one-chamber legislature). Each action is a dot on its date; each stage change is a labeled marker. Laid out on the
// server; every dot carries a text label.
//
// K-98 (decision 0142): the chart is HTML, not a scaled SVG, so its text keeps its real size at
// any width (at phone width it scrolls sideways inside its box). Actions on one day in one lane
// are one dot with their count, and its label lists each action. Stage names stack into up to
// three rows so they do not overprint, and a month axis runs under the lanes.
import type { Action, Chamber, StageChange } from "@/lib/data/bills";
import { formatDate } from "@/lib/format";
import { soleChamber, stageLabel, type Stage } from "@/lib/stages";

function day(d: string): number {
  const [y, m, dd] = d.split("-").map(Number);
  return Date.UTC(y!, m! - 1, dd!) / 86_400_000;
}

/** Who a legislature sends its bills to: the President, D.C.'s Mayor, or a state's Governor. */
export function executiveName(abbr: string): string {
  return abbr === "us" ? "President" : abbr === "dc" ? "Mayor" : "Governor";
}

/** A lane's short name: "House of Representatives" and "House of Delegates" read as "House", so the
 * name fits its column on one line (K-614). */
export function laneName(name: string): string {
  return name.replace(/^House of (Representatives|Delegates)$/i, "House");
}

export function laneOf(a: Action, originChamberId: string | null): 0 | 1 | 2 {
  if (a.actor === "executive") return 2;
  if (!a.chamberId || !originChamberId || a.chamberId === originChamberId) return 0;
  return 1;
}

/** The track's narrowest width in pixels (520 px timeline minus 148 px lane label and 12 px margin), to judge when two stage names would overprint. */
const TRACK_PX = 360;
/** A small-size character's width in pixels, roughly, for the same judgment. */
const CHAR_PX = 7.2;
const STAGE_ROWS = 4;
/** Room between two stage names on one row, in pixels. */
const LABEL_GAP_PX = 6;

/** Stage names placed in rows, each in the first row where it clears the name before it. */
export function stackLabels(items: { pct: number; text: string }[]): { row: number; alignEnd: boolean }[] {
  const ends: number[] = Array(STAGE_ROWS).fill(-Infinity);
  const gap = (LABEL_GAP_PX / TRACK_PX) * 100;
  return items.map(({ pct, text }) => {
    const w = ((text.length * CHAR_PX + 12) / TRACK_PX) * 100;
    // A name near the right edge ends at its marker instead of starting there.
    const alignEnd = pct + w > 100;
    const from = alignEnd ? pct - w : pct;
    let row = ends.findIndex((e) => e + gap <= from);
    if (row < 0) row = ends.indexOf(Math.min(...ends));
    ends[row] = from + w;
    return { row, alignEnd };
  });
}

/** The gap, in percent of the track, that keeps two axis labels from touching. */
export const TICK_MIN_GAP = 2.5;

/** How wide an axis label is, in percent of the track, from its printed characters. */
export function tickWidth(label: string): number {
  return ((label.length * CHAR_PX + 12) / TRACK_PX) * 100;
}

/** The least distance between two ticks whose labels do not overlap. */
export function tickGap(label: string): number {
  return tickWidth(label) + TICK_MIN_GAP;
}

/** Axis ticks with any label that would overlap the tick before it dropped. */
export function pickTicks<T extends { pct: number; label: string }>(ticks: readonly T[]): T[] {
  const out: T[] = [];
  let last: T | null = null;
  for (const tick of ticks) {
    if (last && tick.pct - last.pct < tickGap(last.label)) continue;
    out.push(tick);
    last = tick;
  }
  return out;
}

function monthStarts(lo: number, hi: number): string[] {
  const months: string[] = [];
  const start = new Date(lo * 86_400_000);
  for (let m = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + 1, 1)); m.getTime() / 86_400_000 <= hi; m.setUTCMonth(m.getUTCMonth() + 1)) {
    months.push(m.toISOString().slice(0, 10));
  }
  return months;
}

/** An axis month's two lines: "Apr" over "2025". */
function monthParts(m: string): { name: string; year: string } {
  const d = new Date(`${m}T00:00:00Z`);
  return {
    name: d.toLocaleDateString("en-US", { month: "short", timeZone: "UTC" }),
    year: d.toLocaleDateString("en-US", { year: "numeric", timeZone: "UTC" }),
  };
}

export function Timeline({
  actions,
  stages,
  chambers,
  originChamberId,
  abbr,
}: {
  actions: Action[];
  stages: StageChange[];
  chambers: Chamber[];
  originChamberId: string | null;
  abbr: string;
}) {
  if (actions.length === 0) return <p className="empty">No actions recorded yet.</p>;
  const origin = chambers.find((c) => c.id === originChamberId);
  const second = chambers.find((c) => c.id !== originChamberId && c.kind !== "joint");
  // A one-chamber legislature (D.C.'s Council, Nebraska's Legislature) has no second-chamber lane
  // (decision 0413).
  const sole = soleChamber(chambers);
  const lanes: { name: string; lane: 0 | 1 | 2 }[] = [
    { name: laneName(origin?.name ?? sole ?? "Origin chamber"), lane: 0 },
    ...(sole ? [] : [{ name: second ? laneName(second.name) : "Second chamber", lane: 1 as const }]),
    { name: executiveName(abbr), lane: 2 },
  ];
  const markers = stages.filter((s) => s.occurredOn);
  const dates = [...actions.map((a) => day(a.actedOn)), ...markers.map((s) => day(s.occurredOn!))];
  // A little room at each end, so the first and last dots never sit on the frame's edge; a bill
  // whose actions all fall on one day gets a week each side, so its dot sits in the middle of the
  // track instead of against the left edge under an axis that runs from a day to the same day (K-614).
  const first0 = Math.min(...dates);
  const last0 = Math.max(...dates);
  const pad = last0 === first0 ? 7 : Math.max(1, Math.round((last0 - first0) * 0.04));
  const lo = first0 - pad;
  const hi = last0 + pad;
  const pct = (d: string) => ((day(d) - lo) / (hi - lo)) * 100;
  const left = (d: string) => `${pct(d).toFixed(3)}%`;

  // One dot per lane and day, carrying every action of that day in that lane.
  const groups = new Map<string, { lane: number; on: string; items: Action[] }>();
  for (const a of actions) {
    // With one chamber, an action elsewhere in the legislature (a joint committee) sits on its lane.
    const raw = laneOf(a, originChamberId);
    const lane = sole && raw === 1 ? 0 : raw;
    const key = `${lane}|${a.actedOn}`;
    const g = groups.get(key) ?? { lane, on: a.actedOn, items: [] };
    g.items.push(a);
    groups.set(key, g);
  }

  const labels = markers.map((s) => ({ pct: pct(s.occurredOn!), text: stageLabel(s.to as Stage, abbr, sole) }));
  const placed = stackLabels(labels);
  const rows = Math.max(1, ...placed.map((p) => p.row + 1));

  const months = monthStarts(lo, hi);
  const step = [1, 2, 3, 6].find((s) => months.length / s <= 8) ?? 12;
  // Candidate ticks by month, then any whose two-line label would touch its neighbour is dropped.
  const ticks = pickTicks(
    months
      .filter((m) => (Number(m.slice(5, 7)) - 1) % step === 0)
      .map((m) => {
        const parts = monthParts(m);
        return { month: m, ...parts, pct: pct(m), label: parts.year };
      }),
  );
  const maxCount = Math.max(1, ...[...groups.values()].map((g) => g.items.length));
  const first = actions[0]!.actedOn;
  const last = actions[actions.length - 1]!.actedOn;

  return (
    <figure className="m-0 btl-box">
      <div className="scroll-x">
        <div
          className={`btl rows-${rows}`}
          role="img"
          aria-label={`Timeline of ${actions.length} actions by chamber, ${formatDate(first)} to ${formatDate(last)}`}
        >
          <div className="btl-stages">
            <div className="btl-name" />
            <div className="btl-track">
              {markers.map((s, i) => (
                <span
                  key={`${s.from}>${s.to}`}
                  className={`btl-stage row-${placed[i]!.row}${placed[i]!.alignEnd ? " end" : ""}`}
                  style={{ left: left(s.occurredOn!) }}
                  title={`${formatDate(s.occurredOn!)}: ${labels[i]!.text}`}
                >
                  {labels[i]!.text}
                </span>
              ))}
            </div>
          </div>
          <div className="btl-body">
            <div className="btl-lines">
              {months.map((m) => (
                <span key={m} className="btl-mline" style={{ left: left(m) }} />
              ))}
              {markers.map((s) => (
                <span key={`${s.from}>${s.to}`} className="btl-sline" style={{ left: left(s.occurredOn!) }} />
              ))}
            </div>
            {lanes.map(({ name, lane }) => (
              <div key={name} className="btl-lane">
                <div className="btl-name">{name}</div>
                <div className="btl-track">
                  {[...groups.values()]
                    .filter((g) => g.lane === lane)
                    .map((g) => (
                      <span
                        key={g.on}
                        className={g.items.length > 1 ? "btl-dot many" : "btl-dot"}
                        style={{ left: left(g.on) }}
                        title={`${formatDate(g.on)}: ${g.items.map((a) => a.description).join("; ")}`}
                        role={g.items.length > 1 ? "img" : undefined}
                        aria-label={g.items.length > 1 ? `${g.items.length} actions on ${formatDate(g.on)}` : undefined}
                      >
                        {g.items.length > 1 ? g.items.length : null}
                      </span>
                    ))}
                </div>
              </div>
            ))}
          </div>
          <div className="btl-axis">
            <div className="btl-name" />
            <div className="btl-track">
              {ticks.length >= 2 ? (
                ticks.map((t) => (
                  <span key={t.month} className="btl-month" style={{ left: left(t.month) }}>
                    <span className="btl-month-name">{t.name}</span>
                    <span className="btl-month-year">{t.year}</span>
                  </span>
                ))
              ) : (
                first === last ? (
                  <span className="btl-month at" style={{ left: left(first) }}>
                    {formatDate(first)}
                  </span>
                ) : (
                  <>
                    <span className="btl-month" style={{ left: left(first) }}>
                      {formatDate(first)}
                    </span>
                    <span className="btl-month end" style={{ right: `${(100 - pct(last)).toFixed(3)}%` }}>
                      {formatDate(last)}
                    </span>
                  </>
                )
              )}
            </div>
          </div>
        </div>
      </div>
      {maxCount > 1 ? (
        <p className="btl-key">
          <span className="btl-dot many key" aria-hidden="true">
            {maxCount}
          </span>{" "}
          {`${maxCount} actions`}
        </p>
      ) : null}
    </figure>
  );
}
