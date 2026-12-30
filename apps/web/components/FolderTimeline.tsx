// The Timeline view of a workspace folder (design spec section 7): a Gantt of the session with
// committee, floor, and second-chamber bars in the --s2 to --s4 scale, a diamond per hearing, a
// thin ink tick per recorded vote, a 2 px ink Today line, and dashed cutoff lines. With fewer than
// 20 bills it is a table instead (AGENTS.md section 8). Each mark has a text title, each row says
// its phases in words for screen readers, and the cutoffs are also listed in words under the chart.
//
// K-98 (decision 0142): the chart is HTML laid out on the server, not a scaled SVG, so its labels
// keep their real size at any width. It scrolls inside its box, capped to the window's height,
// with the month axis pinned to the top and the bill labels pinned to the left. Rows take the
// folder's density.
//
// K-467 (decision 0520): the chart pans and zooms (components/GanttView.tsx). The server lays each
// mark out as a percentage of one world from the first mark to the last; the client only moves
// and stretches that world, and draws the axis ticks for the zoom.
import type { BillRow } from "@/lib/data/bills";
import type { Mark, Phase, TimelineData } from "@/lib/data/timeline";
import { formatDate } from "@/lib/format";
import type { BillNews } from "@/lib/data/seen";
import { cutoffsForLegislature, groupCutoffs, type FolderDensity } from "@/lib/folderView";
import { BillNo } from "./BillNo";
import { GanttView } from "./GanttView";

/** Bills at or above this count draw the chart; fewer show the table (AGENTS.md section 8). */
export const CHART_MIN_BILLS = 20;

// Copy from Gemini Neon (K-87).
const NOT_YET = "Not yet";
const TABLE_NOTE = "Shown as a table because there are fewer than 20 bills.";
const CUTOFFS_HEADING = "Session cutoffs";
const NO_CUTOFFS = "No cutoff dates on file for these sessions.";
export const TIMELINE_EMPTY = "No recorded actions for these bills yet.";

const ENDED = new Set(["passed_both", "to_executive", "enacted", "vetoed", "dead"]);

function range(p: Phase | null, open: boolean): string {
  if (!p) return NOT_YET;
  if (p.to) return `${formatDate(p.from)} – ${formatDate(p.to)}`;
  return open ? `${formatDate(p.from)} – present` : formatDate(p.from);
}

function day(d: string): number {
  const [y, m, dd] = d.split("-").map(Number);
  return Date.UTC(y!, m! - 1, dd!) / 86_400_000;
}

export function FolderTimeline({
  rows,
  data,
  slug,
  news,
  density = "comfortable",
}: {
  rows: BillRow[];
  data: TimelineData;
  slug: string;
  news?: Map<string, BillNews>;
  density?: FolderDensity;
}) {
  const shown = rows.filter((r) => {
    const t = data.bills.get(r.billId);
    return t && (t.committee || t.floor || t.second || t.hearings.length || t.votes.length);
  });
  // The cutoffs belong to one legislature each; the list names whose they are (W4).
  const groups = groupCutoffs(data.cutoffs);
  const cutoffs = (
    <section className="section cutoffs">
      <div className="section-head">
        <h2>{CUTOFFS_HEADING}</h2>
      </div>
      {data.cutoffs.length === 0 ? (
        <p className="empty box">{NO_CUTOFFS}</p>
      ) : (
        groups.map((g) => (
          <div key={g.legislature} className="cutoff-group">
            <h3>{g.name}</h3>
            <ul className="plain-list cutoff-list">
              {g.cutoffs.map((c) => (
                <li key={`${c.on}-${c.label}-${c.chamberName ?? ""}`}>
                  <span className="num">{formatDate(c.on)}</span> {c.label}
                  {c.chamberName ? <span className="note"> ({c.chamberName})</span> : null}
                </li>
              ))}
            </ul>
          </div>
        ))
      )}
    </section>
  );
  if (shown.length === 0) {
    return (
      <>
        <p className="empty box">{TIMELINE_EMPTY}</p>
        {cutoffs}
      </>
    );
  }
  // The chart needs 20 plotted bills; a bill with no timeline data would vanish from it.
  if (shown.length < CHART_MIN_BILLS) {
    return (
      <>
        <div className="box scroll-x">
          <table className="t">
            <thead>
              <tr>
                <th>Bill</th>
                <th>Committee</th>
                <th>Floor</th>
                <th>Second chamber</th>
                <th>Hearings</th>
                <th>Votes</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const t = data.bills.get(r.billId);
                const open = !ENDED.has(r.stage);
                return (
                  <tr key={r.itemId}>
                    <td className="col-bill">
                      <BillNo
                        href={`/w/${slug}/bills/${r.billId}`}
                        identifier={r.identifier}
                        isNew={(news?.get(r.billId)?.newCount ?? 0) > 0}
                        prefetch={false}
                      />
                      <div className="note">{r.title}</div>
                    </td>
                    <td>{range(t?.committee ?? null, open)}</td>
                    <td>{range(t?.floor ?? null, open)}</td>
                    <td>{range(t?.second ?? null, open)}</td>
                    <td>{t?.hearings.length ? t.hearings.map((m) => formatDate(m.on)).join(", ") : NOT_YET}</td>
                    <td>{t?.votes.length ? t.votes.map((m) => formatDate(m.on)).join(", ") : NOT_YET}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="note">{TABLE_NOTE}</p>
        {cutoffs}
      </>
    );
  }
  return (
    <>
      <Gantt rows={shown} data={data} slug={slug} news={news} density={density} />
      {cutoffs}
    </>
  );
}

type PhaseKey = "committee" | "floor" | "second";

/** Marks on one day sit side by side, `step` px apart, instead of on top of each other. */
function nudge(marks: Mark[], step = 3): { m: Mark; dx: number }[] {
  const seen = new Map<string, number>();
  return marks.map((m) => {
    const n = seen.get(m.on) ?? 0;
    seen.set(m.on, n + 1);
    return { m, dx: n * step };
  });
}

const BARS: [PhaseKey, string, string][] = [
  ["committee", "gs2", "Committee"],
  ["floor", "gs3", "Floor"],
  ["second", "gs4", "Second chamber"],
];

/** A left offset in the track: a percentage of its width, plus a pixel nudge. */
function at(pct: number, dx = 0): string {
  const p = `${pct.toFixed(3)}%`;
  return dx ? `calc(${p} + ${dx}px)` : p;
}

function Gantt({
  rows,
  data,
  slug,
  news,
  density,
}: {
  rows: BillRow[];
  data: TimelineData;
  slug: string;
  news?: Map<string, BillNews>;
  density: FolderDensity;
}) {
  // Each open phase runs to today while the bill is live, else to its last action.
  const endOf = (r: BillRow, p: Phase) => p.to ?? (ENDED.has(r.stage) ? (r.lastActionOn ?? p.from) : data.today);
  const days: number[] = [day(data.today)];
  for (const r of rows) {
    const t = data.bills.get(r.billId)!;
    for (const p of [t.committee, t.floor, t.second]) if (p) days.push(day(p.from), day(endOf(r, p)));
    for (const m of [...t.hearings, ...t.votes]) days.push(day(m.on));
  }
  // K-467: the world runs from the first mark to the last, cutoffs ahead included; the reader
  // can pan and zoom past both ends, so earlier cutoffs are drawn too, out at the left.
  const lo = Math.min(...days);
  const hi = Math.max(...days, ...data.cutoffs.filter((c) => day(c.on) >= lo).map((c) => day(c.on)), lo + 1);
  const pct = (d: string) => ((day(d) - lo) / (hi - lo)) * 100;
  const iso = (n: number) => new Date(n * 86_400_000).toISOString().slice(0, 10);
  const open = (r: BillRow) => !ENDED.has(r.stage);
  // A cutoff draws across every row only when every shown bill is from one legislature; otherwise
  // each bill gets a tick for its own legislature's cutoffs (W4).
  const single = new Set(rows.map((r) => r.abbr)).size <= 1;
  const labels = rows.map((r) => {
    const t = data.bills.get(r.billId)!;
    const said = [
      ...BARS.flatMap(([key, , label]) => (t[key] ? [`${label} ${range(t[key], open(r))}`] : [])),
      t.hearings.length ? `Hearings ${t.hearings.map((m) => formatDate(m.on)).join(", ")}` : null,
      t.votes.length ? `Recorded votes ${t.votes.map((m) => formatDate(m.on)).join(", ")}` : null,
    ].filter(Boolean);
    return (
      <div key={r.itemId} className="gantt-label">
        <BillNo href={`/w/${slug}/bills/${r.billId}`} identifier={r.identifier} isNew={(news?.get(r.billId)?.newCount ?? 0) > 0} prefetch={false} />
        <span className="gantt-title" title={r.title}>
          {r.title}
        </span>
        <span className="sr-only">. {said.join(". ")}.</span>
      </div>
    );
  });
  const lanes = rows.map((r, i) => {
    const t = data.bills.get(r.billId)!;
    // The hover tip's second line: the bill's latest action, in the source's words.
    const act = r.lastAction ? `Latest action${r.lastActionOn ? `, ${formatDate(r.lastActionOn)}` : ""}: ${r.lastAction}` : undefined;
    return (
      <div key={r.itemId} className="gantt-lane" data-row={i} data-act={act} aria-hidden="true">
        {BARS.map(([key, scale, label]) => {
          const p = t[key];
          if (!p) return null;
          const x1 = pct(p.from);
          const x2 = pct(endOf(r, p));
          return (
            <span
              key={key}
              className={`gantt-bar ${scale}`}
              style={{ left: at(x1), width: `max(3px, ${(x2 - x1).toFixed(3)}%)` }}
              title={`${r.identifier}, ${label}: ${range(p, open(r))}`}
            />
          );
        })}
        {nudge(t.votes).map(({ m, dx }) => (
          <span key={`v${m.id}`} className="gantt-vote" style={{ left: at(pct(m.on), dx) }} title={`${r.identifier}, recorded vote: ${formatDate(m.on)}`} />
        ))}
        {nudge(t.hearings, 10).map(({ m, dx }) => (
          <span key={`h${m.id}`} className="gantt-hearing" style={{ left: at(pct(m.on), dx) }} title={`${r.identifier}, hearing: ${formatDate(m.on)}`} />
        ))}
        {single
          ? null
          : cutoffsForLegislature(data.cutoffs, r.abbr)
              .filter((c) => pct(c.on) >= 0 && pct(c.on) <= 100)
              .map((c) => (
                <span
                  key={`c${c.on}${c.label}`}
                  className="gantt-cut-row"
                  style={{ left: at(pct(c.on)) }}
                  title={`${r.identifier}, session cutoff: ${formatDate(c.on)}, ${c.label}${c.chamberName ? ` (${c.chamberName})` : ""}`}
                />
              ))}
      </div>
    );
  });
  return (
    <figure className={`m-0 box gantt-box ${density}`}>
      <GanttView
        label={`Session timeline for ${rows.length} bills`}
        lo={iso(lo)}
        hi={iso(hi)}
        today={data.today}
        todayTitle={`Today: ${formatDate(data.today)}`}
        cuts={
          single
            ? data.cutoffs.map((c) => ({
                on: c.on,
                label: c.label,
                title: `${formatDate(c.on)}: ${c.label}${c.chamberName ? ` (${c.chamberName})` : ""}`,
              }))
            : []
        }
        labels={labels}
        lanes={lanes}
      />
      <figcaption className="timeline-legend note">
        {BARS.map(([key, scale, label]) => (
          <span key={key}>
            <span className={`legend-bar ${scale}`} aria-hidden="true" /> {label}
          </span>
        ))}
        <span>
          <span className="legend-hearing" aria-hidden="true" /> Hearing
        </span>
        <span>
          <span className="legend-line vote" aria-hidden="true" /> Recorded vote
        </span>
        <span>
          <span className="legend-line today" aria-hidden="true" /> Today
        </span>
        <span>
          <span className="legend-line cut" aria-hidden="true" /> Session cutoff
        </span>
      </figcaption>
    </figure>
  );
}
