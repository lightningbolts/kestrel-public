import Link from "next/link";
import { ConfirmButton } from "./ConfirmButton";
import { ActionForm, type FormAction } from "./ActionForm";
import type { BillRow } from "@/lib/data/bills";
import type { Workspace } from "@/lib/db";
import { formatCount, formatDate } from "@/lib/format";
import { partyKey, partySuffix } from "@/lib/party";
import { setPositionAction } from "@/lib/actions/workspace";
import { slicePage } from "@/lib/paging";
import { NOTHING_LOST, removalLine } from "@/lib/removal";
import { Pager } from "./Pager";
import { StageBar } from "./StageBar";
import { PositionSelect, PositionText, ReviewFlag } from "./PositionSelect";
import { BillNo } from "./BillNo";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { SelectAll } from "./BulkBar";
import { RowGlide } from "./RowGlide";
import { reviewHref } from "@/lib/data/triage";
import type { BillNews } from "@/lib/data/seen";

/**
 * A sponsor's name and party suffix as one link (W3): clicking any part of "Jack Daniels R-32"
 * opens the person's panel, never the row's bill, and Cmd-click opens the person's page. The
 * suffix never breaks from the letter of the party (W9).
 */
function SponsorName({ row }: { row: BillRow }) {
  if (!row.sponsor) return <span className="note">None listed</span>;
  const suffix = partySuffix(row.sponsorParty, row.sponsorDistrict);
  const mark = suffix ? <span className={`${partyKey(row.sponsorParty)} party-suffix`}> {suffix}</span> : null;
  return row.sponsorId ? (
    <Link className="person-link" href={`/people/${row.sponsorId}`} prefetch={false}>
      {row.sponsor}
      {mark}
    </Link>
  ) : (
    <span>
      {row.sponsor}
      {mark}
    </span>
  );
}

/**
 * The no-script part of a removal's confirm (K-912, decision 0813): without scripts the confirm
 * cannot read the count as it opens, so the row brings the exact count the page read. The reader
 * sees it beside the required box, and the form sends it; the server counts again under its locks
 * and refuses a removal whose count changed, so the reader is never asked to agree to an unseen
 * number.
 */
export function DropPositionsCount({ positions }: { positions: number }) {
  const line = removalLine(positions);
  return (
    <>
      <input type="hidden" name="dropPositions" value={String(Math.max(positions, 0))} />
      {line ? (
        <span className="note confirm-detail" data-removal-count="">
          {line}
        </span>
      ) : null}
    </>
  );
}

/** The page of rows a caller already read in SQL (K-916): the rows and where they sit. */
export type TablePage = { page: number; pages: number; first: number; last: number; total: number };

/**
 * The table view (design spec section 7): bill, title, stage, sponsor, last action, position,
 * owner, client. With `pageHref`, it shows 100 rows at a time and a pager under the table (design
 * spec section 4); every row stays reachable. With `paged`, the rows are already that page, read
 * in SQL (K-916), and the pager uses its numbers.
 *
 * With `select` (a list, for an editor; K-916), each row starts with a 16 px checkbox for the bulk
 * bar's form of that id. With scripts the head gets one that ticks every row on the page (BulkBar
 * wires it, and Shift-click ticks a range).
 */
export function BillTable({
  rows: all,
  ws,
  removeAction,
  page = 1,
  pageHref,
  paged,
  select,
  news,
}: {
  rows: BillRow[];
  /** Each bill's new events since the user's last look; a bill with any gets the highlight. */
  news?: Map<string, BillNews>;
  ws: Workspace;
  /** Settles in place: the row hides at once and comes back on a refusal (decision 0493). */
  removeAction?: FormAction;
  page?: number;
  /** The address of page `n` of this table, keeping the page's other filters. */
  pageHref?: (n: number) => string;
  /** The rows are this page already (SQL paging); left out, the table pages `rows` itself. */
  paged?: TablePage;
  /** The id of the bulk bar's form the row checkboxes belong to. */
  select?: string;
}) {
  const base = `/w/${ws.slug}`;
  const p = paged
    ? { rows: all, ...paged }
    : pageHref
      ? { ...slicePage(all, page), total: all.length }
      : { rows: all, page: 1, pages: 1, first: 1, last: all.length, total: all.length };
  const rows = p.rows;
  // An empty Client column takes room the title and last action need (W9); so does an empty Owner.
  const hasClient = rows.some((r) => Boolean(r.clientName));
  const hasOwner = rows.some((r) => Boolean(r.assigneeId || r.assigneeName));
  // SB 113 of Ohio and A 5205 of New Jersey sit in one table: with bills of more than one
  // legislature, each number says whose it is (K-1063).
  const many = new Set(rows.map((r) => r.jurisdictionId)).size > 1;
  const picking = Boolean(select && ws.canEdit);
  return (
    <>
    <RowGlide className="box scroll-x">
      <table className="t bill-table" data-bulk-table={picking ? select : undefined}>
        <thead>
          <tr>
            {picking && select ? (
              <th className="col-pick" aria-label="Select">
                <SelectAll form={select} />
              </th>
            ) : null}
            <th className="col-bill">Bill</th>
            <th className="col-title">Title</th>
            <th className="col-stage">Stage</th>
            <th className="col-action">Last action</th>
            <th className="col-position">Position</th>
            {/* K-1046: with a Client column too, the client is a second line here from 901 to
                1,519 px (workspace.css), so the list fits the view without scrolling. */}
            {hasOwner ? (
              <th className="col-owner" data-stack={hasClient ? "Client" : undefined}>
                Owner
              </th>
            ) : null}
            {hasClient ? <th className="col-client">Client</th> : null}
            {removeAction ? <th className="col-remove" aria-label="Remove" /> : null}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            // A click anywhere on the row outside its controls opens the bill in the side panel.
            <tr key={r.itemId} data-panel-row="" data-row-href={`${base}/bills/${r.billId}`}>
              {picking ? (
                // The label fills the cell, so a click beside the box ticks it and never opens the panel.
                <td className="col-pick">
                  <label className="bulk-pick">
                    <input type="checkbox" name="itemId" value={r.itemId} form={select} data-bulk-row="" aria-label={`Select ${r.identifier}`} />
                  </label>
                </td>
              ) : null}
              <td className="col-bill">
                <BillNo
                  href={`${base}/bills/${r.billId}`}
                  identifier={r.identifier}
                  isNew={(news?.get(r.billId)?.newCount ?? 0) > 0}
                  prefetch={false}
                  title={r.title}
                />
                {many ? <div className="note bill-place">{TOPIC_PLACES[r.abbr] ?? r.abbr.toUpperCase()}</div> : null}
              </td>
              {/* K-1044: three lines at most, as the topic table does. The whole title is in the
                  page for screen readers; the tooltip shows it to a pointer here and to the keyboard
                  on the bill number, and a tap opens the bill. */}
              <td className="col-title">
                <span className="clamp-3" title={r.title}>
                  {r.title}
                </span>
                {/* K-1044 review: the sponsor sits under the title, so the list with every column
                    fits the workspace from 1280 px with no sideways scroll. */}
                {r.sponsor ? (
                  <div className="note bill-sponsor">
                    <span className="sr-only">Sponsor: </span>
                    <SponsorName row={r} />
                  </div>
                ) : null}
              </td>
              <td className="col-stage">
                <StageBar stage={r.stage} lastLive={r.lastLive} abbr={r.abbr} />
              </td>
              <td className="col-action">
                {r.lastActionOn ? <div className="note">{formatDate(r.lastActionOn)}</div> : null}
                {/* Three lines at most, as the title has: a long referral made each row twice as tall (K-1063). */}
                {r.lastAction ? (
                  <span className="clamp-3" title={r.lastAction}>
                    {r.lastAction}
                  </span>
                ) : null}
              </td>
              <td className="col-position">
                {ws.canEdit ? (
                  <>
                    <PositionSelect
                      value={r.position}
                      stamp={r.positionSetAt}
                      label={`Position on ${r.identifier}`}
                      onChange={setPositionAction.bind(null, ws.slug, r.itemId)}
                    />
                    {/* K-949: the printed page shows the position as text, not the menu. */}
                    <span className="print-only print-position">
                      <PositionText value={r.position} />
                    </span>
                  </>
                ) : (
                  <PositionText value={r.position} />
                )}
                <ReviewFlag
                  due={r.reviewDue}
                  href={
                    r.reviewDue && r.newestVersionId
                      ? reviewHref(ws.slug, {
                          billId: r.billId,
                          clientId: r.clientId ?? null,
                          fromId: r.positionVersionId ?? null,
                          toId: r.newestVersionId,
                        })
                      : null
                  }
                />
              </td>
              {hasOwner ? (
                <td className="col-owner">
                  {/* One line: a long name ends in an ellipsis, with the whole name in its tooltip. */}
                  {r.assigneeName || r.assigneeId ? (
                    <span className="owner-name" title={r.assigneeName ?? "Assigned"}>
                      {r.assigneeName ?? "Assigned"}
                    </span>
                  ) : null}
                  {hasClient && r.clientName ? (
                    <span className="owner-name stack-client" title={r.clientName}>
                      {r.clientName}
                    </span>
                  ) : null}
                </td>
              ) : null}
              {hasClient ? (
                <td className="col-client">
                  {/* K-1046: two lines at most; a longer name ends in an ellipsis, with the whole
                      name in its tooltip (shown only when the name is cut). */}
                  {r.clientName ? (
                    <span className="client-name" title={r.clientName}>
                      {r.clientName}
                    </span>
                  ) : null}
                </td>
              ) : null}
              {removeAction ? (
                <td className="col-remove">
                  <ActionForm remove action={removeAction}>
                    <input type="hidden" name="itemId" value={r.itemId} />
                    {/* The last list of a bill takes its positions with it (decision 0143), so the
                        question names the count the row brought, and the server checks it and
                        refuses a stale one (K-912, K-1076). */}
                    <ConfirmButton
                      action="Remove"
                      thing={`${r.identifier} from this list`}
                      label={`Remove ${r.identifier} from this list`}
                      detail={removalLine(r.removalPositions) ?? NOTHING_LOST}
                      fields={{ dropPositions: String(Math.max(r.removalPositions, 0)) }}
                      fallback={<DropPositionsCount positions={r.removalPositions} />}
                    />
                  </ActionForm>
                </td>
              ) : null}
            </tr>
          ))}
        </tbody>
      </table>
    </RowGlide>
    {pageHref && p.pages > 1 ? (
      <Pager
        summary={`Bills ${formatCount(p.first)} to ${formatCount(p.last)} of ${formatCount(p.total)}.`}
        pages={{ current: p.page, total: p.pages, href: pageHref }}
      />
    ) : null}
    </>
  );
}
