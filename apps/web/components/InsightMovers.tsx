// The workspace dashboard's Movers table (K-16, design spec section 11): each bill's position in
// its color (navy support, amber oppose, AGENTS.md section 8), its odds, and the 7-day change in
// whole points. A bill whose change rounds to 0 points is left out by `topMovers`.
import Link from "next/link";
import { moverPoints, type MoverRow } from "@/lib/data/insights";
import { formatShare } from "@/lib/format";
import { PositionFor } from "@/components/InsightPanel";
import { PhoneRows } from "@/components/PhoneRows";
import { DASHBOARD_ROWS, later } from "@/lib/phoneRows";

export function MoversTable({ movers, base }: { movers: MoverRow[]; base: string }) {
  return (
    <PhoneRows show={DASHBOARD_ROWS} total={movers.length} noun="bills">
      <div className="box scroll-x">
        <table className="t stack" data-movers="">
          <thead>
            <tr>
              <th scope="col">Bill</th>
              <th scope="col">Position</th>
              <th scope="col" className="num">
                Odds
              </th>
              <th scope="col" className="num">
                Change
              </th>
            </tr>
          </thead>
          <tbody>
            {movers.map((m, i) => {
              const points = moverPoints(m.change);
              return (
                <tr key={m.bill_id} {...later(i, DASHBOARD_ROWS)}>
                  <td data-label="">
                    <Link className="bill-no" href={`${base}/bills/${m.bill_id}`}>
                      {m.identifier}
                    </Link>{" "}
                    {m.title}
                  </td>
                  <td data-label="Position">
                    <PositionFor value={m.position} clientName={m.clientName} />
                  </td>
                  <td className="num" data-label="Odds">{formatShare(m.value)}</td>
                  <td className="num" data-label="Change">
                    {points > 0 ? "Up" : "Down"} {Math.abs(points)} points
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </PhoneRows>
  );
}
