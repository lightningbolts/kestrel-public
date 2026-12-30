// The seat chart: one dot per seat in a semicircle, drawn on the server as SVG (spec section 15,
// design spec sections 5 and 6). Every seat is focusable and labeled; SeatKeys adds the hover
// bubble, arrow-key movement, and the link to the member's page. On a chamber's makeup, `count`
// sets the total from the chamber's stated voting seats: vacant seats are drawn as empty dots,
// and delegates without a floor vote are listed apart, outside the total (decision 0263).
import {
  groupOf,
  legend,
  legendText,
  orderSeats,
  seatCaption,
  seatSummary,
  seatData,
  seatHref,
  seatViewBox,
  semicircle,
  type ColorMode,
  type Seat,
  type SeatCount,
} from "@/lib/seats";
import { SeatKeys } from "./SeatKeys";
import { PersonName } from "./PersonName";

/** A length in the chart's SVG units to 0.01, a tenth of a pixel or less at any drawn size; never "-0". */
export function svgUnits(v: number): number {
  return Math.round(v * 100) / 100 || 0;
}

export function SeatChart({
  seats,
  mode,
  label,
  center,
  ring = "party_break",
  count,
  delegates = [],
}: {
  seats: Seat[];
  mode: ColorMode;
  label: string;
  /** The line under the total, such as "50 for a majority". With `count`, it defaults to the
   * chamber's majority, or "seats filled" when the total is not recorded. */
  center?: string | null;
  /** What the dark ring marks: a party break in vote views, the chair in committee views. */
  ring?: "party_break" | "chair";
  /** A chamber's seats, vacancies, and delegates (seatCount); vote views leave it out. */
  count?: SeatCount;
  /** Members without a floor vote, listed under the chart and never drawn as seats. */
  delegates?: Seat[];
}) {
  const ordered = orderSeats(seats, mode);
  const vacant = count?.vacant ?? 0;
  // Each seat's place in SVG units, rounded once to 0.01 (K-325): the raw trigonometry printed
  // 17-digit numbers and float drift ("6.123233995736766e-15") into every circle.
  const points = semicircle(ordered.length + vacant).map((p) => ({
    cx: svgUnits(p.x * 100),
    cy: svgUnits(-p.y * 100),
    r: svgUnits(p.r * 100),
    stroke: svgUnits(p.r * 25),
    ringStroke: svgUnits(p.r * 45),
    dash: `${svgUnits(p.r * 40)} ${svgUnits(p.r * 30)}`,
  }));
  const caption = count ? seatCaption(count) : null;
  const line = center === undefined ? (caption?.center ?? null) : center;
  return (
    <div className="seat-chart">
      <SeatKeys label={label}>
        <svg viewBox={seatViewBox(points)} role="presentation" className="seat-svg">
          {ordered.map((s, i) => {
            const p = points[i]!;
            const g = groupOf(s, mode);
            const ringed = ring === "chair" ? s.chair : s.brokeWithParty && s.position !== null;
            const data = seatData(s);
            return (
              <circle
                key={s.key}
                {...data}
                tabIndex={0}
                role={seatHref(s) ? "link" : "img"}
                cx={p.cx}
                cy={p.cy}
                r={p.r}
                fill={g.fill}
                stroke={ringed ? "var(--ink)" : (g.stroke ?? "none")}
                strokeWidth={ringed ? p.ringStroke : p.stroke}
                opacity={s.onCommittee === false ? 0.18 : 1}
              >
                <title>{data["aria-label"]}</title>
              </circle>
            );
          })}
          {Array.from({ length: vacant }, (_, j) => {
            const p = points[ordered.length + j]!;
            return (
              <circle
                key={`vacant-${j}`}
                data-vacant=""
                aria-hidden="true"
                cx={p.cx}
                cy={p.cy}
                r={p.r}
                fill="var(--surface)"
                stroke="var(--line-strong)"
                strokeWidth={p.stroke}
                strokeDasharray={p.dash}
              />
            );
          })}
          <text x={0} y={-16} textAnchor="middle" className="seat-total">
            {caption?.total ?? ordered.length}
          </text>
        </svg>
      </SeatKeys>
      {/* The majority line is HTML, not SVG text: scaled SVG text rendered at 7.5 px (finding #14). */}
      {line ? <p className="seat-center-html">{line}</p> : null}
      <Legend seats={seats} mode={mode} vacant={vacant} />
      {count ? <p className="note seat-summary">{seatSummary(count)}</p> : null}
      {delegates.length > 0 ? <Delegates delegates={delegates} /> : null}
    </div>
  );
}

export function Legend({ seats, mode, vacant = 0 }: { seats: Seat[]; mode: ColorMode; vacant?: number }) {
  const rows = legend(seats, mode);
  return (
    <ul className="legend">
      {rows.map((r) => {
        const t = legendText(r);
        return (
          <li key={r.key}>
            <i style={{ background: r.fill, borderColor: r.stroke ?? r.fill }} />
            {r.highlighted === null ? (
              <>
                {t.label} <span className="num">{t.count}</span>
              </>
            ) : (
              <span>
                <span className="num-inline">{t.count}</span> {t.label}
              </span>
            )}
          </li>
        );
      })}
      {vacant > 0 ? (
        <li key="vacant">
          <i className="legend-vacant" />
          Vacant <span className="num">{vacant}</span>
        </li>
      ) : null}
    </ul>
  );
}

/** "Delegates (non-voting)": the chamber's members without a floor vote, by name and party. */
export function Delegates({ delegates }: { delegates: Seat[] }) {
  const sorted = [...delegates].sort((a, b) => (a.district ?? "").localeCompare(b.district ?? "") || a.name.localeCompare(b.name));
  return (
    <div className="seat-delegates">
      <h3 className="seat-delegates-h">
        Delegates (non-voting) <span className="num-inline">{delegates.length}</span>
      </h3>
      <ul>
        {sorted.map((s) => {
          const who = `${s.title ? `${s.title} ` : ""}${s.name}`;
          // The name link and party suffix every name uses, with no dot before it (K-321).
          return (
            <li key={s.key}>
              <PersonName id={seatHref(s) ? s.personId : null} name={who} party={s.party} district={s.district} />
            </li>
          );
        })}
      </ul>
    </div>
  );
}
