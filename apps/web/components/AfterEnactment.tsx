// The after-enactment panel (spec section 18, B7; K-68, decision 0256): when the session law and
// its sections take effect and expire, and the sections the governor vetoed, struck through. A date
// that did not parse says "Not available" with a link to the official text (rules for part B).
import { More } from "@/components/More";
import { SourceLine } from "@/components/SourceLine";
import { coverage, KIND_LABEL, type Enactment } from "@/lib/data/enactment";
import { formatDate } from "@/lib/format";

export function AfterEnactment({ enactment, timeZone }: { enactment: Enactment; timeZone?: string }) {
  const e = enactment;
  const official = (
    <a href={e.url} rel="noopener">
      Official text
    </a>
  );
  return (
    <div className="box pad box-stack">
      <p className="m-0">
        {e.sessionLaw ? `${e.sessionLaw}. ` : ""}
        {e.approvedOn ? `Signed ${formatDate(e.approvedOn)}` : "Signing date not available"}
        {e.partialVeto ? ", with a partial veto." : "."} {official}
      </p>
      {e.dates.length === 0 ? (
        <p className="m-0">Effective date: Not available. {official}</p>
      ) : (
        <div className="scroll-x">
          <table className="t">
            <thead>
              <tr>
                <th>Date</th>
                <th>What happens</th>
                <th>Stated in</th>
              </tr>
            </thead>
            <tbody>
              {e.dates.map((d, i) => (
                <tr key={i}>
                  <td className="nowrap">
                    {d.onDate ? (
                      formatDate(d.onDate)
                    ) : (
                      <>
                        Not available <span className="note">({official})</span>
                      </>
                    )}
                  </td>
                  <td>
                    {KIND_LABEL[d.kind]}: {coverage(d)}
                    {d.kind === "contingent" && d.quote ? <div className="note">{d.quote}</div> : null}
                  </td>
                  <td>{d.cite}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {e.vetoed.length > 0 ? (
        <div>
          <h3>Vetoed sections</h3>
          <ul className="m-0">
            {e.vetoed.map((v) => (
              <li key={v.section}>
                <strong>{v.heading}</strong>
                {v.partial ? <span className="note"> Part of this section was vetoed.</span> : null}
                {v.excerpt && !v.partial ? (
                  <div>
                    <del>{v.excerpt}</del>
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
          {e.vetoMessage ? (
            <More label="The governor's veto message">
              <p className="m-0">{e.vetoMessage}</p>
            </More>
          ) : null}
        </div>
      ) : null}
      <SourceLine sources={[{ adapter: "bill-text", asOf: e.asOf }]} timeZone={timeZone} />
    </div>
  );
}
