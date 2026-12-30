// Undo for a bulk change of owner, position, or list (K-940, decision 0841; decision 0829 did the
// same for removals, in undo.ts). A bulk change writes one app.audit_log row per bill, each carrying
// the change's token (`after.undo`), the value before, and the value written. Undo reads those rows
// and nothing the browser sends but the token.
//
// Who and when: the person who made the change, in the same workspace, within 10 minutes, while they
// can still edit; once only (a `bulk.undone` row marks the token). What comes back: exactly the
// value each bill had before. "Exactly" has one limit: a bill someone else changed since is left
// as it is, and counted, so the toast can say so. A change is "since" when the bill's current value
// is no longer the one this change wrote (an owner, a position's fields and its set time, or an
// item that was assigned or moved). The log stays append-only: undo adds rows.
import type { WorkspaceTx } from "@/lib/db";
import { auditMany, type AuditEntry } from "@/lib/data/auditBatch";
import { OWNER_ROLES } from "@/lib/data/bills";
import { UNDO_MINUTES } from "@/lib/data/undo";

export type BulkKind = "assign" | "position" | "copy";
export type BulkRestored =
  | {
      ok: true;
      kind: BulkKind;
      /** Bills put back. */
      undone: number;
      /** Bills left alone because someone changed them since, or the earlier value cannot come back. */
      skipped: number;
      /** For live notices: the items (assign, copy) or the bills and holders (position) that changed. */
      itemIds: string[];
      positions: { billId: string; clientId: string | null }[];
      again: boolean;
    }
  | { ok: false; reason: "gone" | "expired" | "viewer"; message: string };

type Row = { action: string; targetId: string; before: Record<string, unknown> | null; after: Record<string, unknown>; fresh: boolean };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const GONE = "Nothing to undo.";
const KINDS: Record<string, BulkKind> = { "item.assigned": "assign", "position.changed": "position", "item.added": "copy" };

export async function restoreBulkChange(tx: WorkspaceTx, token: string): Promise<BulkRestored> {
  if (!tx.ws.canEdit) return { ok: false, reason: "viewer", message: "Viewers cannot change lists." };
  if (!UUID.test(token)) return { ok: false, reason: "gone", message: GONE };
  token = token.toLowerCase();
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1 || $2))", ["kestrel.undo:", token]);
  const { rows } = await tx.client.query<Row>(
    `select action, target_id as "targetId", before, after,
            at > now() - make_interval(mins => $4::int) as fresh
       from app.audit_log
      where workspace_id = $1 and actor_id = $2 and after ->> 'undo' = $3
        and action in ('item.assigned', 'position.changed', 'item.added')
      order by id`,
    [tx.ws.id, tx.ws.userId, token, UNDO_MINUTES],
  );
  if (rows.length === 0) return { ok: false, reason: "gone", message: GONE };
  const kind = KINDS[rows[0]!.action]!;
  const marked = await tx.client.query(
    `select 1 from app.audit_log where workspace_id = $1 and actor_id = $2 and action = 'bulk.undone' and target_id = $3`,
    [tx.ws.id, tx.ws.userId, token],
  );
  if (marked.rows.length) return { ok: true, kind, undone: 0, skipped: 0, itemIds: [], positions: [], again: true };
  if (rows.some((r) => !r.fresh)) {
    return { ok: false, reason: "expired", message: `Undo is only available for ${UNDO_MINUTES} minutes after a change.` };
  }
  const done =
    kind === "assign" ? await undoAssign(tx, rows) : kind === "position" ? await undoPosition(tx, rows) : await undoCopy(tx, rows);
  const skipped = rows.length - done.ids.length;
  await auditMany(tx, [
    ...done.entries,
    { action: "bulk.undone", targetType: "bulk_change", targetId: token, after: { kind, undone: done.ids.length, skipped } },
  ]);
  return { ok: true, kind, undone: done.ids.length, skipped, itemIds: kind === "position" ? [] : done.ids, positions: done.positions ?? [], again: false };
}

type Done = { ids: string[]; entries: AuditEntry[]; positions?: { billId: string; clientId: string | null }[] };

/** Owners: back to the one each item had, where the item still has the owner this change gave it. */
async function undoAssign(tx: WorkspaceTx, rows: Row[]): Promise<Done> {
  const ids = rows.map((r) => r.targetId);
  // The lock order of every bulk edit: the items, by id.
  await tx.client.query(
    "select id from app.watchlist_items where workspace_id = $1 and id = any($2::uuid[]) order by id for update",
    [tx.ws.id, ids],
  );
  const { rows: back } = await tx.client.query<{ id: string; was: string | null; now: string | null }>(
    `with x as (select * from jsonb_to_recordset($2::jsonb) as x(id uuid, old uuid, new uuid))
     update app.watchlist_items wi set assignee_id = x.old
       from x
      where wi.workspace_id = $1 and wi.id = x.id
        and wi.assignee_id is not distinct from x.new
        -- The earlier owner comes back only while they are a member who can edit (decision 0817).
        and (x.old is null or exists (select 1 from app.memberships m
                                       where m.workspace_id = $1 and m.user_id = x.old and m.role = any($3::text[])))
     returning wi.id, x.new as "now", x.old as was`,
    [
      tx.ws.id,
      JSON.stringify(rows.map((r) => ({ id: r.targetId, old: r.before?.assigneeId ?? null, new: r.after.assigneeId ?? null }))),
      OWNER_ROLES,
    ],
  );
  return {
    ids: back.map((r) => r.id),
    entries: back.map((r) => ({
      action: "item.assigned",
      targetType: "watchlist_item",
      targetId: r.id,
      before: { assigneeId: r.now },
      after: { assigneeId: r.was, undoOf: true },
    })),
  };
}

/** Positions: each back to its earlier fields (or deleted, when the bulk change made it), where it is still the one this change wrote. */
async function undoPosition(tx: WorkspaceTx, rows: Row[]): Promise<Done> {
  const bills = [...new Set(rows.map((r) => String(r.after.billId)))].sort();
  // The bills' items first, by id (the lock order of every bulk edit), then the positions.
  await tx.client.query(
    "select id from app.watchlist_items where workspace_id = $1 and bill_id = any($2::uuid[]) order by id for update",
    [tx.ws.id, bills],
  );
  await tx.client.query("select id from app.positions where workspace_id = $1 and id = any($2::uuid[]) order by id for update", [
    tx.ws.id,
    rows.map((r) => r.targetId),
  ]);
  const input = rows.map((r) => ({
    id: r.targetId,
    existed: r.before?.existed === true,
    set_at: r.after.setAt,
    new_version_id: r.after.billVersionId ?? null,
    grade: r.before?.grade,
    reason: r.before?.reason ?? null,
    condition: r.before?.condition ?? null,
    draft_id: r.before?.draftId ?? null,
    tags: r.before?.tags ?? [],
    notes: r.before?.notes ?? null,
    bill_version_id: r.before?.billVersionId ?? null,
    set_by: r.before?.setBy ?? null,
    old_set_at: r.before?.setAt ?? null,
  }));
  const restored = await tx.client.query<{ id: string; billId: string; clientId: string | null }>(
    `with x as (select * from jsonb_to_recordset($2::jsonb)
                  as x(id uuid, existed boolean, set_at text, new_version_id uuid, grade text, reason text, condition text,
                       draft_id uuid, tags jsonb, notes text, bill_version_id uuid, set_by uuid, old_set_at timestamptz)),
          back as (
            update app.positions p
               set grade = x.grade, reason = x.reason, condition = x.condition,
                   draft_id = (select d.id from app.amendment_drafts d join core.bill_versions v on v.id = d.bill_version_id
                                where d.workspace_id = $1 and d.id = x.draft_id and v.bill_id = p.bill_id),
                   tags = coalesce(array(select jsonb_array_elements_text(x.tags)), '{}'), notes = x.notes,
                   -- Restore the exact earlier version, null included; a version that no longer exists is null,
                   -- so the position stays due for review rather than looking reviewed.
                   bill_version_id = (select v.id from core.bill_versions v
                                       where v.id = x.bill_version_id and v.bill_id = p.bill_id),
                   set_by = coalesce(x.set_by, p.set_by), set_at = coalesce(x.old_set_at, p.set_at)
              from x
             where x.existed and p.workspace_id = $1 and p.id = x.id and p.set_at::text = x.set_at
               and p.bill_version_id is not distinct from x.new_version_id
            returning p.id, p.bill_id as "billId", p.client_id as "clientId"),
          gone as (
            delete from app.positions p using x
             where not x.existed and p.workspace_id = $1 and p.id = x.id and p.set_at::text = x.set_at
               and p.bill_version_id is not distinct from x.new_version_id
            returning p.id, p.bill_id as "billId", p.client_id as "clientId")
     select * from back union all select * from gone`,
    [tx.ws.id, JSON.stringify(input)],
  );
  const by = new Map(rows.map((r) => [r.targetId, r]));
  return {
    ids: restored.rows.map((r) => r.id),
    positions: restored.rows.map((r) => ({ billId: r.billId, clientId: r.clientId })),
    entries: restored.rows.map((r) => ({
      action: by.get(r.id)?.before?.existed ? "position.changed" : "position.removed",
      targetType: "position",
      targetId: r.id,
      before: { billId: r.billId, clientId: r.clientId },
      after: { undoOf: true },
    })),
  };
}

/** Add to list: the added items are taken off again, where nobody has used them since and the bill is still on another list. */
async function undoCopy(tx: WorkspaceTx, rows: Row[]): Promise<Done> {
  const ids = rows.map((r) => r.targetId);
  const billIds = [...new Set(rows.map((r) => String(r.after.billId)))].sort();
  // All items of these bills, by id: the same order the removal and the copy take them in.
  await tx.client.query(
    "select id from app.watchlist_items where workspace_id = $1 and bill_id = any($2::uuid[]) order by id for update",
    [tx.ws.id, billIds],
  );
  const gone = await tx.client.query<{ id: string; billId: string; watchlistId: string }>(
    `delete from app.watchlist_items wi
      where wi.workspace_id = $1 and wi.id = any($2::uuid[])
        -- Unchanged since it was added: no owner, the default priority.
        and wi.assignee_id is null and wi.priority = 2
        -- Never the bill's last item: that would delete its positions (decision 0143).
        and exists (select 1 from app.watchlist_items o where o.workspace_id = $1 and o.bill_id = wi.bill_id and o.id <> wi.id)
      returning wi.id, wi.bill_id as "billId", wi.watchlist_id as "watchlistId"`,
    [tx.ws.id, ids],
  );
  return {
    ids: gone.rows.map((r) => r.id),
    entries: gone.rows.map((r) => ({
      action: "item.removed",
      targetType: "watchlist_item",
      targetId: r.id,
      before: { billId: r.billId, watchlistId: r.watchlistId },
      after: { undoOf: true },
    })),
  };
}
