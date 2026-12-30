// One chamber's seats by party as a stacked horizontal bar in party colors, with a mark at half the
// seats filled, and under it each party's count (a link to its members) and share of the seats
// (K-163, decision 0180). The bar is drawn for the eye only; the line under it, and the table
// around it where there is one, carry every number for a screen reader. Party colors mean party
// only (design spec).
import type { Figure } from "@/lib/data/dashboards";
import { formatPercent } from "@/lib/format";
import { partyKey } from "@/lib/party";
import { Fig, partyPlural } from "./Dashboard";

/** Each party's share of the seats filled, in percent, in the order given. */
export function seatShares(seats: Pick<Figure, "value">[]): number[] {
  const total = seats.reduce((n, f) => n + f.value, 0);
  return seats.map((f) => (total > 0 ? (100 * f.value) / total : 0));
}

export function SeatBar({
  seats,
  label,
  showKey = true,
}: {
  seats: Pick<Figure, "id" | "grp" | "measure" | "value">[];
  label: string;
  /** False where a table under the bar already lists each party's count and share. */
  showKey?: boolean;
}) {
  const parties = seats.filter((f) => f.grp !== "*" && f.value > 0);
  if (parties.length === 0) return null;
  const shares = seatShares(parties);
  return (
    <div className="seatbar" data-seatbar="">
      <div className="seatbar-track" aria-hidden="true" title={label}>
        {parties.map((f, i) => (
          <span
            key={f.id}
            className={`seatbar-part party-${partyKey(f.grp)}`}
            style={{ width: `${shares[i]}%` }}
            title={`${partyPlural(f.grp, f.value)}: ${f.value} (${formatPercent(shares[i]!)})`}
          />
        ))}
        <i className="seatbar-half" />
      </div>
      {showKey ? (
      <p className="seatbar-key">
        {parties.map((f, i) => (
          <span key={f.id} className="seatbar-item">
            <i className={`swatch party-${partyKey(f.grp)}`} aria-hidden="true" />
            <span className={partyKey(f.grp)}>{partyPlural(f.grp, f.value)}</span> <Fig f={f} />{" "}
            <span className="muted">
              (<Fig f={f}>{formatPercent(shares[i]!)}</Fig>)
            </span>
          </span>
        ))}
      </p>
      ) : null}
    </div>
  );
}
