import type { BillRow } from "@/lib/data/bills";
import { END_STAGES, PIP_STAGES, stageLabel } from "@/lib/stages";
import { formatDate } from "@/lib/format";
import type { FolderDensity } from "@/lib/folderView";
import { PositionText } from "./PositionSelect";
import { BillNo } from "./BillNo";
import type { BillNews } from "@/lib/data/seen";

/**
 * The board view: one column per stage (spec section 7), each a 2 px ink rule over cards with
 * bill number, date, title, position, and owner. Vetoed and dead get a column only when a bill
 * is in them (docs/decisions/0006).
 *
 * K-98 (decision 0142): a column takes width in proportion to its cards, and its cards flow into
 * as many side-by-side runs as that width holds, so a stage with 40 bills spreads across the
 * board instead of running 40 cards down the page. Stages with no bills are named in one line
 * above the board instead of taking a column each. The compact density puts each card on two
 * short lines: number and date, then the title cut to one line and the position (the owner shows
 * only in the comfortable density). Column heads stay in view while the page scrolls.
 */
// Neon's words on the WorkspaceBoard board (K-382).
const EMPTY_STAGES = "No bills in";
export function Board({
  rows,
  slug,
  news,
  density = "comfortable",
}: {
  rows: BillRow[];
  slug: string;
  news?: Map<string, BillNews>;
  density?: FolderDensity;
}) {
  const stages = [...PIP_STAGES, ...END_STAGES.filter((s) => rows.some((r) => r.stage === s))];
  const compact = density === "compact";
  const abbr = rows[0]?.abbr;
  const empty = stages.filter((s) => !rows.some((r) => r.stage === s));
  return (
    <>
      {empty.length > 0 ? (
        <p className="note board-empty">
          {EMPTY_STAGES}: {empty.map((s) => stageLabel(s, abbr)).join(", ")}.
        </p>
      ) : null}
    <div className={`board ${density}`}>
      {stages.filter((s) => !empty.includes(s)).map((stage) => {
        const cards = rows.filter((r) => r.stage === stage);
        const name = stageLabel(stage, abbr);
        return (
          <section
            key={stage}
            className="col"
            aria-label={name}
            // The column's share of the board's width follows its share of the cards (computed from data).
            style={{ flexGrow: cards.length }}
          >
            <h3>
              <span>{name}</span>
              <span className="count">{cards.length}</span>
            </h3>
            <div className="cards">
              {cards.map((r) => (
                <article key={r.itemId} className="card">
                  <div className="t1">
                    <BillNo
                      href={`/w/${slug}/bills/${r.billId}`}
                      identifier={r.identifier}
                      isNew={(news?.get(r.billId)?.newCount ?? 0) > 0}
                      prefetch={false}
                    />
                    <span>{formatDate(r.lastActionOn)}</span>
                  </div>
                  {compact ? (
                    <>
                      {/* Two lines with the full title on hover, then the position on its own line (W10). */}
                      <div className="card-title" title={r.title}>
                        {r.title}
                      </div>
                      <div className="t1 card-pos">
                        <PositionText value={r.position} />
                      </div>
                    </>
                  ) : (
                    <div className="card-title" title={r.title}>
                      {r.title}
                    </div>
                  )}
                  {compact ? null : (
                    <div className="t1">
                      <PositionText value={r.position} />
                      <span className="card-owner" title={r.assigneeName ?? undefined}>{r.assigneeName ?? ""}</span>
                    </div>
                  )}
                </article>
              ))}
            </div>
          </section>
        );
      })}
    </div>
    </>
  );
}
