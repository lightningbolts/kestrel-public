// Undo for a list removal (K-929, decision 0829). A removal writes one app.audit_log row per item
// and per position it deletes, each carrying the removal's token (removeItems). Undo restores from
// those rows alone: the browser sends only the token, never a value to restore.
//
// Who and when: the person who removed, in the same workspace, within 10 minutes, while they can
// still edit. Once only: a `removal.undone` row marks the token used, and a second undo (a replay,
// a second tab) changes nothing. What comes back: each item on its list with the client, owner,
// priority, and added date it had, and each position deleted with it. It never overwrites: an
// item the bill gained again since is skipped, and so is a position someone set since. The Free
// plan's bill limit applies as it does to adding a bill. The log stays append-only: undo adds rows.
import type { WorkspaceTx } from "@/lib/db";
import { auditMany, type AuditEntry } from "@/lib/data/auditBatch";
import { checkBillLimit, LimitReached } from "@/lib/data/limits";

/** How long a removal can be undone. The audit_undo_read policy reads a little longer (15 minutes). */
export const UNDO_MINUTES = 10;

export type Restored =
  | { ok: true; items: { id: string; clientId: string | null }[]; skipped: number; positions: number; listId: string; again: boolean }
  | { ok: false; reason: "gone" | "expired" | "archived" | "limit" | "viewer"; message: string };

type Row = { action: string; targetId: string; before: Record<string, unknown>; fresh: boolean };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Nothing to undo: the token is not this person's, is not this workspace's, or never existed. */
const GONE = "Nothing to undo.";

export async function restoreRemoval(tx: WorkspaceTx, token: string): Promise<Restored> {
  if (!tx.ws.canEdit) return { ok: false, reason: "viewer", message: "Viewers cannot change lists." };
  if (!UUID.test(token)) return { ok: false, reason: "gone", message: GONE };
  token = token.toLowerCase();
  // One undo of a token at a time, so a replay waits and then sees the mark below.
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1 || $2))", ["kestrel.undo:", token]);
  const { rows } = await tx.client.query<Row>(
    `select action, target_id as "targetId", before,
            at > now() - make_interval(mins => $4::int) as fresh
       from app.audit_log
      where workspace_id = $1 and actor_id = $2 and before ->> 'undo' = $3
        and action in ('item.removed', 'position.removed')
      order by id`,
    [tx.ws.id, tx.ws.userId, token, UNDO_MINUTES],
  );
  if (rows.length === 0) return { ok: false, reason: "gone", message: GONE };
  const marked = await tx.client.query(
    `select 1 from app.audit_log
      where workspace_id = $1 and actor_id = $2 and action = 'removal.undone' and target_id = $3`,
    [tx.ws.id, tx.ws.userId, token],
  );
  const items = rows.filter((r) => r.action === "item.removed");
  const listId = String(items[0]?.before.watchlistId ?? "");
  if (marked.rows.length) return { ok: true, items: [], skipped: 0, positions: 0, listId, again: true };
  if (rows.some((r) => !r.fresh)) {
    return { ok: false, reason: "expired", message: `Undo is only available for ${UNDO_MINUTES} minutes after a removal.` };
  }
  if (items.length === 0) return { ok: false, reason: "gone", message: GONE };

  const lists = await tx.client.query<{ id: string }>(
    // FOR SHARE until commit: another editor archiving a list waits for this undo, so no item
    // is put on a list that is archived by the time it commits.
    `select id from app.watchlists where workspace_id = $1 and id = any($2::uuid[]) and archived_at is null
      order by id for share`,
    [tx.ws.id, [...new Set(items.map((r) => String(r.before.watchlistId)))]],
  );
  const open = new Set(lists.rows.map((r) => r.id));
  const live = items.filter((r) => open.has(String(r.before.watchlistId)));
  if (live.length === 0) {
    return { ok: false, reason: "archived", message: "That list is archived, so the bills were not restored." };
  }
  const billIds = [...new Set(live.map((r) => String(r.before.billId)))].sort();
  // The clients the items and positions point at, locked FOR KEY SHARE until commit: a client
  // deleted after this is read would otherwise fail the foreign key check. They come first, by
  // id: deleting a client then checks the items that use it, so items-then-client could deadlock
  // with a delete. Shared locks never wait on each other, so a copy or a second undo is no cycle.
  // Surviving rows only: a client deleted before this simply is not found, and comes back as none.
  const wanted = rows.filter((r) => r.action === "position.removed");
  const clientIds = [
    ...new Set([...live, ...wanted].map((r) => r.before.clientId).filter((c): c is string => typeof c === "string")),
  ].sort();
  if (clientIds.length > 0) {
    await tx.client.query(
      "select id from app.clients where workspace_id = $1 and id = any($2::uuid[]) order by id for key share",
      [tx.ws.id, clientIds],
    );
  }
  // The lock order of every bulk edit (bulk copy too): the bill's items by id, then the Free
  // plan's limit lock, then what is written. The other order could deadlock with a copy.
  await tx.client.query(
    "select id from app.watchlist_items where workspace_id = $1 and bill_id = any($2::uuid[]) order by id for update",
    [tx.ws.id, billIds],
  );
  try {
    await checkBillLimit(tx, billIds);
  } catch (error) {
    if (error instanceof LimitReached) return { ok: false, reason: "limit", message: error.message };
    throw error;
  }
  const put = await tx.client.query<{ id: string; clientId: string | null }>(
    `insert into app.watchlist_items (id, workspace_id, watchlist_id, bill_id, priority, client_id,
                                      assignee_id, added_by, added_at)
     select x.id, $1, x.watchlist_id, x.bill_id, x.priority,
            -- A client deleted since comes back as none, never a foreign key error.
            (select c.id from app.clients c where c.workspace_id = $1 and c.id = x.client_id),
            -- The owner comes back only while they are a member who can edit (decision 0817).
            (select m.user_id from app.memberships m
              where m.workspace_id = $1 and m.user_id = x.assignee_id and m.role in ('owner', 'admin', 'editor')),
            x.added_by, x.added_at
       from jsonb_to_recordset($2::jsonb)
            as x(id uuid, watchlist_id uuid, bill_id uuid, priority smallint, client_id uuid,
                 assignee_id uuid, added_by uuid, added_at timestamptz)
      order by x.bill_id
     on conflict do nothing
     returning id, client_id as "clientId"`,
    [
      tx.ws.id,
      JSON.stringify(
        live.map((r) => ({
          id: r.targetId,
          watchlist_id: r.before.watchlistId,
          bill_id: r.before.billId,
          priority: r.before.priority,
          client_id: r.before.clientId ?? null,
          assignee_id: r.before.assigneeId ?? null,
          added_by: r.before.addedBy,
          added_at: r.before.addedAt,
        })),
      ),
    ],
  );
  // Positions deleted with the items, each only where none is held now and the bill is tracked.
  let positions: { id: string; billId: string; clientId: string | null }[] = [];
  if (wanted.length > 0) {
    positions = (
      await tx.client.query<{ id: string; billId: string; clientId: string | null }>(
        `insert into app.positions (id, workspace_id, bill_id, client_id, grade, reason, condition, draft_id,
                                    tags, notes, bill_version_id, set_by, set_at)
         select x.id, $1, x.bill_id, x.client_id, x.grade, x.reason, x.condition,
                -- A draft link comes back only while that draft still exists for the bill.
                (select d.id from app.amendment_drafts d join core.bill_versions v on v.id = d.bill_version_id
                  where d.workspace_id = $1 and d.id = x.draft_id and v.bill_id = x.bill_id),
                coalesce(array(select jsonb_array_elements_text(x.tags)), '{}'), x.notes,
                (select v.id from core.bill_versions v where v.id = x.bill_version_id),
                x.set_by, x.set_at
           from jsonb_to_recordset($2::jsonb)
                as x(id uuid, bill_id uuid, client_id uuid, grade text, reason text, condition text,
                     draft_id uuid, tags jsonb, notes text, bill_version_id uuid, set_by uuid, set_at timestamptz)
          where exists (select 1 from app.watchlist_items wi where wi.workspace_id = $1 and wi.bill_id = x.bill_id)
            and (x.client_id is null
                 or exists (select 1 from app.clients c where c.workspace_id = $1 and c.id = x.client_id))
          order by x.bill_id
         on conflict do nothing
         returning id, bill_id as "billId", client_id as "clientId"`,
        [
          tx.ws.id,
          JSON.stringify(
            wanted.map((r) => ({
              id: r.targetId,
              bill_id: r.before.billId,
              client_id: r.before.clientId ?? null,
              grade: r.before.grade,
              reason: r.before.reason ?? null,
              condition: r.before.condition ?? null,
              draft_id: r.before.draftId ?? null,
              tags: r.before.tags ?? [],
              notes: r.before.notes ?? null,
              bill_version_id: r.before.billVersionId ?? null,
              set_by: r.before.setBy,
              set_at: r.before.setAt,
            })),
          ),
        ],
      )
    ).rows;
  }
  const byItem = new Map(live.map((r) => [r.targetId, r]));
  const entries: AuditEntry[] = [
    ...put.rows.map((r) => ({
      action: "item.restored",
      targetType: "watchlist_item",
      targetId: r.id,
      after: { billId: byItem.get(r.id)?.before.billId, watchlistId: byItem.get(r.id)?.before.watchlistId, undo: token },
    })),
    ...positions.map((p) => ({
      action: "position.restored",
      targetType: "position",
      targetId: p.id,
      after: { billId: p.billId, clientId: p.clientId, undo: token },
    })),
    {
      // The mark that makes a second undo of this token do nothing.
      action: "removal.undone",
      targetType: "removal",
      targetId: token,
      after: { items: put.rows.length, skipped: live.length - put.rows.length, positions: positions.length },
    },
  ];
  await auditMany(tx, entries);
  return {
    ok: true,
    items: put.rows,
    skipped: live.length - put.rows.length,
    positions: positions.length,
    listId,
    again: false,
  };
}
