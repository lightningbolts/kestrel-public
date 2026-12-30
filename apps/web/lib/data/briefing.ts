// The rows of "Copy briefing" (K-940, decision 0841). Read only: it takes no lock and writes
// nothing. Each bill carries the stage, the next hearing on any agenda that names it (the soonest
// one not yet past and not cancelled), and the position its holder has: the item's client, or the
// workspace when the item belongs to no client. Row-level security still decides what is visible.
import type { WorkspaceTx } from "@/lib/db";
import { gradeLabel } from "@kestrel/schema/positions";
import { hearingTimeKnown } from "@/lib/data/public";
import { BILL_PATH_SQL } from "@/lib/data/public";
import { stageLabel, type Stage } from "@/lib/stages";
import type { BriefingRow } from "@/lib/briefing";
import { siteUrl } from "@/lib/site";
import { selectedIds } from "@/lib/data/bills";
import { OPEN_ITEMS } from "@/lib/data/openItems";

type Row = {
  itemId: string;
  identifier: string;
  title: string;
  stage: Stage;
  abbr: string;
  path: string;
  grade: string | null;
  hearingAt: Date | string | null;
  timeZone: string;
};

/** "Tue, Jan 12, 2027, 10:00 AM PST" in the legislature's zone; the date alone when the source gave no time. */
export function hearingWords(startsAt: Date | string, timeZone: string): string {
  const at = new Date(startsAt);
  const date = new Intl.DateTimeFormat("en-US", { timeZone, weekday: "short", month: "short", day: "numeric", year: "numeric" }).format(at);
  if (!hearingTimeKnown(at, timeZone)) return date;
  const time = new Intl.DateTimeFormat("en-US", { timeZone, hour: "numeric", minute: "2-digit", timeZoneName: "short" }).format(at);
  return `${date}, ${time}`;
}

/** In the order of `itemIds`. An id that is not on the list in this workspace is left out. */
export async function briefingRows(tx: WorkspaceTx, listId: string, itemIds: readonly unknown[]): Promise<BriefingRow[]> {
  const ids = selectedIds(itemIds);
  if (!ids || ids.length === 0 || ids.length > 200) return [];
  const { rows } = await tx.client.query<Row>(
    `select wi.id as "itemId", b.identifier, coalesce(b.short_title, b.title) as title, b.stage, j.abbr, ${BILL_PATH_SQL} as path,
            j.timezone as "timeZone", p.grade,
            (select min(h.starts_at) from core.hearing_items hi join core.hearings h on h.id = hi.hearing_id
              where hi.bill_id = b.id and h.removed_at is null and h.status <> 'cancelled' and h.starts_at >= now()) as "hearingAt"
       from ${OPEN_ITEMS}
       join core.bills b on b.id = wi.bill_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
       left join app.positions p on p.workspace_id = wi.workspace_id and p.bill_id = wi.bill_id and p.client_id is not distinct from wi.client_id
      where wi.workspace_id = $1 and wi.watchlist_id = $2 and wi.id = any($3::uuid[])`,
    [tx.ws.id, listId, ids],
  );
  const by = new Map(rows.map((r) => [r.itemId, r]));
  return ids.flatMap((id) => {
    const r = by.get(id);
    if (!r) return [];
    return [
      {
        identifier: r.identifier,
        title: r.title,
        status: stageLabel(r.stage, r.abbr),
        nextHearing: r.hearingAt ? hearingWords(r.hearingAt, r.timeZone) : null,
        position: r.grade ? gradeLabel(r.grade) : null,
        url: `${siteUrl()}${r.path}`,
      },
    ];
  });
}
