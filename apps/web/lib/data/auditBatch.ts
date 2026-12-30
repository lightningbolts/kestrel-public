// Many audit rows in one statement (K-929). A bulk action writes one row per changed item, the
// same rows tx.audit writes one at a time, but a selection of 50 bills must not be 50 statements
// inside a transaction that holds row locks. The workspace and the actor come from the
// transaction, as they do for tx.audit; audit_insert (row-level security) still checks the actor.
import type { WorkspaceTx } from "@/lib/db";

export type AuditEntry = {
  action: string;
  targetType: string;
  targetId: string;
  before?: unknown;
  after?: unknown;
};

/**
 * Appends `entries` to app.audit_log in order, in one statement. A missing `before` or `after`
 * is SQL null, as in tx.audit. Does nothing for an empty list.
 */
export async function auditMany(tx: WorkspaceTx, entries: readonly AuditEntry[]): Promise<void> {
  if (entries.length === 0) return;
  await tx.client.query(
    `insert into app.audit_log (workspace_id, actor_id, action, target_type, target_id, before, after)
     select $1, $2, x.action, x.target_type, x.target_id, x.before, x.after
       from jsonb_array_elements($3::jsonb) with ordinality as e(v, n)
      cross join lateral jsonb_to_record(e.v) as x(action text, target_type text, target_id text, before jsonb, after jsonb)
      order by e.n`,
    [
      tx.ws.id,
      tx.ws.userId,
      JSON.stringify(
        entries.map((e) => ({
          action: e.action,
          target_type: e.targetType,
          target_id: e.targetId,
          // undefined and null are both left out, so the column is SQL null and not jsonb 'null'.
          before: e.before ?? undefined,
          after: e.after ?? undefined,
        })),
      ),
    ],
  );
}
