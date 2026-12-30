// "New since you last looked" (design spec sections 1, 4, and 7; decision 0040).
//
// app.seen_marks holds one user's last look at a bill or a folder in one workspace. A bill's
// floor is the latest of:
//   - when it joined the workspace (its first list item) or when the user joined, whichever is
//     later, so nothing from before either counts as new;
//   - the user's last look at the bill itself (opening its page);
//   - the user's last "Mark all as seen" on All tracked bills, or on any list or client folder
//     that holds the bill.
// The floor depends only on the bill, never on the folder being viewed, so a bill is new in every
// folder or in none. An event on the bill detected after the floor is new. Every read and write
// runs inside inWorkspace, under the seen_marks_own policy.
import type { WorkspaceTx } from "@/lib/db";
import type { SeenKind } from "@kestrel/schema/app";
import { eventText, sourceField } from "@/lib/data/activity";
import { sponsorOf } from "@/lib/eventText";
import { formatCount } from "@/lib/format";
import { floorsCte } from "@/lib/data/seenFloors";
import { sharedInRequest } from "@/lib/requestCache";
import { casedOrgs } from "@/lib/nameCase";

export type BillNews = { floor: Date; newCount: number; /** The floor at full precision, for reading the events behind the count. */ floorAt?: string };

/** The floor and the count of new events for each tracked bill the user can read. */
export async function billNews(tx: WorkspaceTx, billIds?: string[]): Promise<Map<string, BillNews>> {
  const { rows } = await tx.client.query<{ billId: string; floor: Date; floorAt: string; newCount: number }>(
    `with ${floorsCte("$1", "$2", "$3::uuid[] is null or i.bill_id = any($3::uuid[])")}
     select f.bill_id as "billId", f.floor, f.floor::text as "floorAt",
            (select count(*)::int from core.bill_events e
              where e.bill_id = f.bill_id and e.detected_at > f.floor) as "newCount"
       from floors f`,
    [tx.ws.id, tx.ws.userId, billIds ?? null],
  );
  return new Map(rows.map((r) => [r.billId, { floor: r.floor, floorAt: r.floorAt, newCount: r.newCount }]));
}

/** Every tracked bill's news, read once for the sidebar's dots and the page beside it (K-1078). */
export const allNews = (tx: WorkspaceTx) => sharedInRequest(tx, "news", () => billNews(tx));

/** True when an event detected at `detectedAt` is new for a bill with this floor. */
export function isNewEvent(detectedAt: Date, news: BillNews | undefined): boolean {
  return news !== undefined && detectedAt.getTime() > news.floor.getTime();
}

/** New events across these bills, and how many of the bills have any. */
export function newSummary(billIds: string[], news: Map<string, BillNews>): { bills: number; events: number } {
  let bills = 0;
  let events = 0;
  for (const id of new Set(billIds)) {
    const n = news.get(id)?.newCount ?? 0;
    if (n > 0) bills += 1;
    events += n;
  }
  return { bills, events };
}

/** The page that lists every new action of a folder (app/w/[ws]/new). */
export function newHref(slug: string, kind: "workspace" | "list" | "client", targetId: string): string {
  return `/w/${slug}/new${kind === "workspace" ? "" : `?${kind}=${targetId}`}`;
}

/** "3 new actions since you last looked", or null when nothing is new. */
export function newPhrase(events: number): string | null {
  if (events <= 0) return null;
  return `${formatCount(events)} new ${events === 1 ? "action" : "actions"} since you last looked`;
}

/**
 * The latest detection time among a bill's events, read inside the page's own transaction
 * before the page reads the bill. Marking the bill seen up to this time, not the time of the
 * later write, keeps an event committed after the page's read new on the next visit. Null when
 * the bill has no events.
 */
export async function seenCutoff(tx: WorkspaceTx, billId: string): Promise<string | null> {
  // As text: a JavaScript Date keeps only milliseconds, and a mark cut short of the event's
  // microseconds would leave that event new on every visit.
  const { rows } = await tx.client.query<{ at: string | null }>(
    "select max(detected_at)::text as at from core.bill_events where bill_id = $1",
    [billId],
  );
  return rows[0]?.at ?? null;
}

/**
 * Record that the user looked at this bill or folder: up to `upTo` when given, otherwise now.
 * A mark never moves backward, so two looks that finish out of order keep the later one.
 */
export async function markSeen(tx: WorkspaceTx, kind: SeenKind, targetId: string, upTo?: Date | string): Promise<void> {
  await tx.client.query(
    `insert into app.seen_marks (user_id, workspace_id, kind, target_id, seen_at)
     values ($1, $2, $3, $4, coalesce($5::timestamptz, now()))
     on conflict (user_id, workspace_id, kind, target_id)
     do update set seen_at = greatest(app.seen_marks.seen_at, excluded.seen_at)`,
    [tx.ws.userId, tx.ws.id, kind, targetId, upTo ?? null],
  );
}

export type FolderNews = { all: boolean; lists: Set<string>; clients: Set<string> };

/** Which folders hold a bill with new events, for the dots in the folder tree. */
export async function folderNews(tx: WorkspaceTx): Promise<FolderNews> {
  const news = await allNews(tx);
  const out: FolderNews = { all: false, lists: new Set(), clients: new Set() };
  const fresh = [...news].filter(([, n]) => n.newCount > 0).map(([id]) => id);
  if (fresh.length === 0) return out;
  out.all = true;
  const { rows } = await tx.client.query<{ watchlistId: string; clientId: string | null }>(
    `select distinct i.watchlist_id as "watchlistId", i.client_id as "clientId"
       from app.watchlist_items i
       join app.watchlists l on l.id = i.watchlist_id and l.archived_at is null
      where i.workspace_id = $1 and i.bill_id = any($2::uuid[])`,
    [tx.ws.id, fresh],
  );
  for (const r of rows) {
    out.lists.add(r.watchlistId);
    if (r.clientId) out.clients.add(r.clientId);
  }
  return out;
}

/** One user's last look at the Followed legislators folder, or null. */
export async function peopleSeenAt(tx: WorkspaceTx): Promise<Date | null> {
  const { rows } = await tx.client.query<{ seenAt: Date }>(
    `select seen_at as "seenAt" from app.seen_marks
      where workspace_id = $1 and user_id = $2 and kind = 'people' and target_id = $1`,
    [tx.ws.id, tx.ws.userId],
  );
  return rows[0]?.seenAt ?? null;
}

export type BillChange = {
  id: string;
  text: string;
  /** The source line under the action (lib/eventText.ts eventSource); absent for the official record. */
  source?: string;
  /** When Kestrel detected the change. */
  detectedAt: string;
  /** The day the legislature acted, when the event has one. */
  occurredOn: string | null;
  /** The event type, such as `hearing.changed`: a hearing's date is already in its text. */
  type?: string;
  /** The sponsor a sponsor.changed event adds or removes, so a run of them reads as one line (K-1063). */
  sponsor?: { change: "add" | "remove"; name: string };
  /** Every sponsor a grouped line stands for. */
  names?: string[];
};

/** One bill event by primary key, only when it belongs to this bill; null otherwise. */
export async function billEvent(
  tx: WorkspaceTx,
  billId: string,
  eventId: string,
  abbr: string,
  timeZone: string,
): Promise<BillChange | null> {
  const { rows } = await tx.client.query<{
    id: string;
    type: string;
    dedupeKey: string;
    payload: Record<string, unknown> | null;
    detectedAt: string;
    occurredOn: string | null;
  }>(
    `select e.event_id::text as id, k.type, k.dedupe_key as "dedupeKey", e.payload,
            e.detected_at::text as "detectedAt", e.occurred_on::text as "occurredOn"
       from core.bill_events e join core.event_keys k on k.id = e.event_id
      where e.event_id = $1::bigint and e.bill_id = $2
      order by e.detected_at desc
      limit 1`,
    [eventId, billId],
  );
  const r = rows[0];
  if (!r) return null;
  return {
    id: r.id,
    text: eventText({ type: r.type, dedupeKey: r.dedupeKey, payload: casedOrgs(r.payload ?? {}), abbr, timeZone }),
    ...sourceField({ type: r.type, payload: r.payload ?? {} }),
    detectedAt: new Date(r.detectedAt).toISOString(),
    occurredOn: r.occurredOn,
    type: r.type,
  };
}

/** The events on one bill detected after the reader's floor: exactly what is new, newest first. */
export async function changesSince(
  tx: WorkspaceTx,
  billId: string,
  floorAt: string,
  abbr: string,
  timeZone: string,
): Promise<BillChange[]> {
  const { rows } = await tx.client.query<{
    id: string;
    type: string;
    dedupeKey: string;
    payload: Record<string, unknown> | null;
    detectedAt: string;
    occurredOn: string | null;
  }>(
    `select e.event_id::text as id, k.type, k.dedupe_key as "dedupeKey", e.payload,
            e.detected_at::text as "detectedAt", e.occurred_on::text as "occurredOn"
       from core.bill_events e join core.event_keys k on k.id = e.event_id
      where e.bill_id = $1 and e.detected_at > $2::timestamptz
      order by e.detected_at desc, e.event_id desc
      limit 50`,
    [billId, floorAt],
  );
  return rows.map((r) => ({
    id: r.id,
    text: eventText({ type: r.type, dedupeKey: r.dedupeKey, payload: casedOrgs(r.payload ?? {}), abbr, timeZone }),
    ...sourceField({ type: r.type, payload: r.payload ?? {} }),
    detectedAt: new Date(r.detectedAt).toISOString(),
    occurredOn: r.occurredOn,
    type: r.type,
    sponsor: sponsorOf({ type: r.type, payload: r.payload ?? {} }) ?? undefined,
  }));
}
