// An organization's lobbying spend by period in one jurisdiction (K-939). With fewer than 20 bills
// behind it, a table (AGENTS.md section 8); otherwise one row per period with a bar, the figure in
// text beside it, and the same facts as a table for screen readers. One series in one hue from the
// site's ordered scale (--s3), so no new color meanings.
//
// What explains a figure stands beside its bar as it does in the table: reports that gave no amount,
// pay counted in a firm's own reports, or the one report behind most of it. A period with no figure
// has no bar. The bars are hidden from screen readers, which read the table; the link to a report is
// not, because the table is not on screen to hold it.
//
// K-978 (decision 0875): a place of ranges is always a table, because a bar can show only one figure,
// and a place of registrations (`registrations`) leaves out the amounts it never gives.
import { money } from "@/components/lobbying/LobbySource";
import { OneReport } from "@/components/lobbying/OneReport";
import { BILLS_NOT_COUNTED, HALF_YEAR_NOTE, amountNote, amountWords, basisWords, billCountWords, noSpendingCell, periodLabel, reportNouns, type LobbyPlace, type OrgPeriod } from "@/lib/data/lobbyingPublic";
import { formatCount } from "@/lib/format";
import { capitalizeFirst } from "@/lib/sources";

export function SpendOverTime({
  place,
  periods,
  bills,
  registrations = false,
  amounts = !registrations,
  half,
}: {
  place: LobbyPlace;
  periods: OrgPeriod[];
  bills: number;
  registrations?: boolean;
  /** False where no report gives an amount: the columns that would be empty are left out. */
  amounts?: boolean;
  /** The years, by first day, whose amounts cover only half of it so far (Maryland, K-1005). */
  half?: ReadonlySet<string>;
}) {
  const rows = [...periods].sort((a, b) => b.start.localeCompare(a.start));
  const showL3 = place === "wa" && rows.some((r) => r.employerTotal !== null);
  const asTable = bills < 20 || !amounts || rows.some((r) => r.spendLow !== null);
  const showBills = place === "wa" || place === "us" || bills > 0;
  const noteOf = (r: OrgPeriod) => (half?.has(r.start) ? HALF_YEAR_NOTE : amountNote({ exact: r.spend, low: r.spendLow }, r.noAmount, place));
  const countHead = registrations ? "Registrations" : capitalizeFirst(reportNouns(place).many);
  const table = (
    <table className={asTable ? "t lobby-table stack" : undefined}>
      <thead>
        <tr>
          <th scope="col">{place === "us" ? "Quarter" : "Year"}</th>
          {!amounts ? null : (
            <>
              <th scope="col" className="num">
                Spending
              </th>
              <th scope="col">Counted from</th>
            </>
          )}
          {showL3 ? (
            <th scope="col" className="num">
              Employer&apos;s own L-3 total
            </th>
          ) : null}
          <th scope="col" className="num">
            {countHead}
          </th>
          {showBills ? (
            <th scope="col" className="num">
              Bills
            </th>
          ) : null}
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.start}>
            <td>{periodLabel(place, r.start)}</td>
            {!amounts ? null : (
              <>
                <td className="num" data-label="Spending">
                  {amountWords({ exact: r.spend, low: r.spendLow, high: r.spendHigh }, noSpendingCell(place))}
                  {noteOf(r) ? <span className="note block">{noteOf(r)}</span> : null}
                  {asTable ? <OneReport place={place} report={r.one} /> : null}
                </td>
                <td data-label="Counted from">{r.spend === null && noSpendingCell(place) ? "Registrations" : basisWords(r.basis, place)}</td>
              </>
            )}
            {showL3 ? (
              <td className="num" data-label="Employer's own L-3 total">
                {money(r.employerTotal, "None filed")}
              </td>
            ) : null}
            <td className="num" data-label={countHead}>
              {formatCount(r.reports)}
            </td>
            {showBills ? (
              <td className="num" data-label="Bills">
                {billCountWords(r.bills)}
              </td>
            ) : null}
          </tr>
        ))}
      </tbody>
    </table>
  );
  const uncounted = showBills && rows.some((r) => r.bills === null) ? <p className="note">{BILLS_NOT_COUNTED}.</p> : null;
  if (asTable) {
    return (
      <>
        <div className="scroll-x">{table}</div>
        {uncounted}
      </>
    );
  }
  const max = Math.max(1, ...rows.map((r) => r.spend ?? 0));
  return (
    <div>
      <ol className="lobby-bars" role="presentation">
        {rows.map((r) => (
          <li key={r.start} role="presentation">
            <span className="lobby-bar-label" aria-hidden="true">
              {periodLabel(place, r.start)}
            </span>
            <span className="lobby-bar-track" aria-hidden="true">
              {r.spend === null ? null : <span className="lobby-bar" style={{ width: `${Math.max(0.5, (r.spend / max) * 100)}%` }} />}
            </span>
            <span className="lobby-bar-value" aria-hidden="true">
              {money(r.spend)}
            </span>
            {noteOf(r) ? (
              <span className="note lobby-bar-note" aria-hidden="true">
                {noteOf(r)}
              </span>
            ) : null}
            {r.one ? (
              <span className="lobby-bar-note">
                <span className="sr-only">{periodLabel(place, r.start)}, </span>
                <OneReport place={place} report={r.one} />
              </span>
            ) : null}
          </li>
        ))}
      </ol>
      {/* The box is hidden, not the table: a table ignores a width of 1 px and would widen a phone's page. */}
      <div className="sr-only">
        {table}
        {uncounted}
      </div>
      {showL3 ? (
        <p className="note">
          The employer&apos;s own L-3 annual totals, which are not added to the spending above:{" "}
          {rows
            .filter((r) => r.employerTotal !== null)
            .map((r) => `${periodLabel(place, r.start)} ${money(r.employerTotal)}`)
            .join(", ")}
          .
        </p>
      ) : null}
    </div>
  );
}
