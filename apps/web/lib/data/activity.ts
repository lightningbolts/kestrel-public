// The activity view: events on the workspace's tracked bills, newest first (spec section 6).
import type { WorkspaceTx } from "@/lib/db";
import { floorsCte } from "@/lib/data/seenFloors";
import type { Grade } from "@kestrel/schema/positions";
import { POSITION_GRADE, POSITION_JOIN } from "@/lib/data/positions";
import { FILTER_FROM, hasBillFilter, scopeWhere, type BillFilter } from "@/lib/data/bills";
import { OPEN_ITEMS } from "@/lib/data/openItems";
import { casedOrgs } from "@/lib/nameCase";

export { condenseActivity, eventSource, eventText, sourceField } from "@/lib/eventText";

export type Activity = {
  eventId: string;
  type: string;
  dedupeKey: string;
  occurredOn: string | null;
  detectedAt: Date;
  payload: Record<string, unknown>;
  billId: string;
  identifier: string;
  abbr: string;
  /** The legislature's zone, so a hearing's time names it (decision 0038). */
  timeZone?: string | null;
  title: string;
  position: Grade;
  clientName: string | null;
  /** For a vote.recorded event, the vote it names now (following replaced copies), or null. */
  voteId: string | null;
  /** True when this user got an in-app alert for the event (the bell, decision 0132). */
  alerted: boolean;
  /** How many consecutive identical events this row stands for (K-599). */
  count?: number;
  /** Every sponsor a grouped sponsor row stands for (K-1063). */
  sponsorNames?: string[];
};

export type ActivityFilter = {
  /** Only bills on this list (a list's Activity view). */
  watchlistId?: string | null;
  /** Only bills on this client's items (a client's Activity view). */
  clientId?: string | null;
  /** Only bills whose origin chamber is of this kind (the folder's chamber menu). */
  chamberKind?: string | null;
  /** The folder's filters (K-927): only bills with an item they keep, as in the Table view. */
  where?: BillFilter;
  /** Only events new since the reader last looked, by the same rule as the count (K-1068). */
  onlyNew?: boolean;
};

/**
 * Events newest first. With `before` (an event id), only events older than that one, so the feed
 * pages by keyset (design spec section 4). A `before` naming no event gives no rows.
 */
export async function activity(
  tx: WorkspaceTx,
  limit = 100,
  before: string | null = null,
  filter: ActivityFilter = {},
): Promise<Activity[]> {
  const params: unknown[] = [
    tx.ws.id,
    limit,
    before,
    filter.watchlistId ?? null,
    filter.clientId ?? null,
    filter.chamberKind ?? null,
    tx.ws.userId,
  ];
  // The same clauses the Table view filters by, applied to the items before the limit.
  const kept = hasBillFilter(filter.where)
    ? `and wi.id in (select wi.id ${FILTER_FROM} ${scopeWhere(tx, params, {}, filter.where)})`
    : "";
  const { rows } = await tx.client.query<Activity>(
      `with ${filter.onlyNew ? `${floorsCte("$1", "$7")},` : ""} tracked as (
         select distinct on (wi.bill_id) wi.bill_id, ${POSITION_GRADE} as position, c.name as client_name
           from ${OPEN_ITEMS} left join app.clients c on c.id = wi.client_id
           ${POSITION_JOIN}
          where wi.workspace_id = $1
            and ($4::uuid is null or wi.watchlist_id = $4::uuid)
            and ($5::uuid is null or wi.client_id = $5::uuid)
            ${kept}
          order by wi.bill_id, wi.added_at)
       select e.event_id::text as "eventId", e.type, k.dedupe_key as "dedupeKey",
              e.occurred_on as "occurredOn", e.detected_at as "detectedAt", e.payload,
              b.id as "billId", b.identifier, j.abbr, j.timezone as "timeZone", coalesce(b.short_title, b.title) as title,
              t.position, t.client_name as "clientName", vv.id::text as "voteId",
              exists (select 1 from app.deliveries d
                       where d.user_id = $7 and d.event_id = e.event_id and d.channel = 'in_app'
                         and d.status = 'sent' and d.workspace_id = $1) as alerted
         from tracked t
         ${filter.onlyNew ? "join floors f on f.bill_id = t.bill_id" : ""}
         join core.bill_events e on e.bill_id = t.bill_id ${filter.onlyNew ? "and e.detected_at > f.floor" : ""}
         join core.event_keys k on k.id = e.event_id
         join core.bills b on b.id = t.bill_id
         join core.jurisdictions j on j.id = b.jurisdiction_id
         -- The event may name a copy the vote replaced (core.votes.replaced_by, decision 0095), as in
         -- lib/data/follows.ts. A vote that no longer resolves leaves the event as plain text.
         left join lateral (
           select v.id from core.votes v
            where e.type = 'vote.recorded' and v.bill_id = e.bill_id
              and v.removed_at is null and v.replaced_by is null
              and (v.source_key = k.dedupe_key
                   or exists (select 1 from core.votes r where r.replaced_by = v.id and r.source_key = k.dedupe_key))
            limit 1) vv on true
        where ($6::text is null
               or (select ch.kind from core.chambers ch where ch.id = b.origin_chamber_id) = $6::text)
          and ($3::bigint is null
           or (e.detected_at, e.event_id) < (select x.detected_at, x.event_id from core.bill_events x
                                               where x.event_id = $3::bigint limit 1))
        order by e.detected_at desc, e.event_id desc
        limit $2`,
    params,
  );
  return rows.map((r) => ({ ...r, payload: casedOrgs(r.payload) }));
}

