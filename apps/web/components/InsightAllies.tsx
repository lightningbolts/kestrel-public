// Allies and opponents on the workspace dashboard (K-244, decision 0321): the organizations that
// signed in on the bills the viewer supports or opposes, and on how many they took the same side
// and the other side. Organizations only, never a person (AGENTS.md rule 11). Agreement shows as a
// percentage only with 20 or more bills behind the row; below that the row lists its bills
// (design spec, coalition map). Every count links to its bills, and the panel ends with its
// sources and as-of time. No party or position colors: same and other side are plain text.
// Labels are Neon's (Gemini), applied verbatim (K-456).
import { ALLY_MIN_BILLS, ALLY_ROWS, type AllyRow, type FigureQuery, type Insights } from "@/lib/data/insights";
import { InsightCount, InsightPanelSection } from "./InsightPanel";
import { FoldedCount, PhoneRows } from "./PhoneRows";
import { DASHBOARD_ROWS, later } from "@/lib/phoneRows";

type Ctx = { slug: string; client: string | null; j: string | null };

function q(ctx: Ctx): Pick<FigureQuery, "client" | "j"> {
  return { client: ctx.client, j: ctx.j };
}

function billList(row: AllyRow, ids: string[]): string {
  return ids.map((id) => row.identifier_by_bill[id] ?? "").filter(Boolean).join(", ");
}

/** The agreement cell: a percentage at 20 or more bills, else the bills on each side. */
export function Agreement({ row }: { row: AllyRow }) {
  const total = row.same_bill_ids.length + row.other_bill_ids.length;
  if (total >= ALLY_MIN_BILLS) {
    return <span data-agreement="">{Math.round((100 * row.same_bill_ids.length) / total)}% same side</span>;
  }
  return (
    <span className="note" data-agreement-bills="">
      {row.same_bill_ids.length ? `Same side: ${billList(row, row.same_bill_ids)}` : null}
      {row.same_bill_ids.length && row.other_bill_ids.length ? <br /> : null}
      {row.other_bill_ids.length ? `Opposite side: ${billList(row, row.other_bill_ids)}` : null}
    </span>
  );
}

export function AlliesPanel({ view, ctx }: { view: Insights; ctx: Ctx }) {
  const rows = view.allies.slice(0, ALLY_ROWS);
  return (
    <InsightPanelSection
      name="allies"
      meta={view.meta.allies}
      hideSource={rows.length === 0}
      note="Organizations that signed in at committee hearings on bills you support or oppose"
    >
      {rows.length === 0 ? (
        <p className="empty box">No organizations have signed in at committee hearings on these bills yet.</p>
      ) : (
        <PhoneRows
          show={DASHBOARD_ROWS}
          total={rows.length}
          noun="organizations"
          more={view.allies.length > rows.length ? `Show ${rows.length - DASHBOARD_ROWS} more organizations` : undefined}
        >
          <div className="box scroll-x">
            <table className="t" data-allies="">
              <caption className="sr-only">Organizations by bills on the same side and on the other side</caption>
              <thead>
                <tr>
                  <th scope="col">Organization</th>
                  <th scope="col" className="num">
                    Same side
                  </th>
                  <th scope="col" className="num">
                    Other side
                  </th>
                  <th scope="col">Agreement</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={r.org_id} data-org={r.org_id} {...later(i, DASHBOARD_ROWS)}>
                    <td data-label="">{r.name}</td>
                    <td className="num">
                      <InsightCount
                        slug={ctx.slug}
                        n={r.same_bill_ids.length}
                        q={{ panel: "allies", org: r.org_id, agree: "same", ...q(ctx) }}
                      />
                    </td>
                    <td className="num">
                      <InsightCount
                        slug={ctx.slug}
                        n={r.other_bill_ids.length}
                        q={{ panel: "allies", org: r.org_id, agree: "other", ...q(ctx) }}
                      />
                    </td>
                    <td>
                      <Agreement row={r} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {view.allies.length > rows.length ? (
            <p className="note">
              The <FoldedCount folded={DASHBOARD_ROWS} full={rows.length} /> organizations with the most bills in common,
              of {view.allies.length}.
            </p>
          ) : null}
        </PhoneRows>
      )}
    </InsightPanelSection>
  );
}
