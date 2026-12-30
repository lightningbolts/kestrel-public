// Saved views (K-940, decision 0841). The `app.saved_views` policies decide who sees and changes
// what (a view is its maker's until shared; only an editor or above shares; the maker or an owner
// or admin renames and deletes), and every query also names the workspace (AGENTS.md rule 16).
// Client guests are refused here and by the policies.
import type { SavedViewScope } from "@kestrel/schema/app";
import type { WorkspaceTx } from "@/lib/db";
import { cleanViewName, cleanViewQuery, MAX_VIEWS_PER_SCOPE } from "@/lib/savedViews";

export class ViewRefused extends Error {}

export type SavedView = {
  id: string;
  name: string;
  query: string;
  shared: boolean;
  /** Made by the reader: only the maker (or an owner or admin) renames, shares, or deletes. */
  mine: boolean;
  /** The maker's name, shown on a view someone else shared. */
  maker: string | null;
  updatedAt: string;
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Turns a database refusal into words for the reader. A clash on the name is the reader's own (names are unique per maker). */
function refuse(error: unknown): never {
  const e = error as { code?: string; message?: string };
  if (e.code === "23505") throw new ViewRefused("You already have a saved view with that name here.");
  if (e.code === "42501" || /row-level security/i.test(e.message ?? "")) {
    throw new ViewRefused("Your role does not allow this change.");
  }
  throw error;
}

async function checked<T>(tx: WorkspaceTx, run: () => Promise<T>): Promise<T> {
  // A savepoint, so a refused statement does not abort the whole transaction.
  await tx.client.query("savepoint saved_view");
  try {
    const r = await run();
    await tx.client.query("release savepoint saved_view");
    return r;
  } catch (error) {
    await tx.client.query("rollback to savepoint saved_view");
    return refuse(error);
  }
}

/** The views the reader can open on a list (or on the bills index): their own, then shared ones. */
export async function listViews(tx: WorkspaceTx, scope: SavedViewScope, listId: string | null): Promise<SavedView[]> {
  const { rows } = await tx.client.query<SavedView>(
    `select v.id, v.name, v.query, v.shared, (v.created_by = $4) as mine,
            coalesce(u.name, u.email::text) as maker, v.updated_at::text as "updatedAt"
       from app.saved_views v
       left join app.users u on u.id = v.created_by
      where v.workspace_id = $1 and v.scope = $2 and v.list_id is not distinct from $3::uuid
      order by (v.created_by = $4) desc, lower(v.name), v.id`,
    [tx.ws.id, scope, listId, tx.ws.userId],
  );
  return rows;
}

export async function saveView(
  tx: WorkspaceTx,
  input: { scope: SavedViewScope; listId: string | null; name: string; fields: Record<string, string | undefined>; shared: boolean },
): Promise<SavedView> {
  const name = cleanViewName(input.name);
  if (!name) throw new ViewRefused("Give the view a name.");
  if (input.scope === "list" ? !input.listId || !UUID.test(input.listId) : input.listId !== null) {
    throw new ViewRefused("That list is gone or you do not have access.");
  }
  if (input.shared && !tx.ws.canEdit) throw new ViewRefused("Only editors can share a view with the workspace.");
  const query = cleanViewQuery(input.scope, input.fields);
  if (!query) throw new ViewRefused("Set a filter first, then save the view.");
  if (input.scope === "list") {
    const list = await tx.client.query(
      "select 1 from app.watchlists where workspace_id = $1 and id = $2 and archived_at is null",
      [tx.ws.id, input.listId],
    );
    if (list.rows.length === 0) throw new ViewRefused("That list is gone or you do not have access.");
  }
  const mine = await tx.client.query<{ n: number }>(
    "select count(*)::int as n from app.saved_views where workspace_id = $1 and created_by = $2 and scope = $3 and list_id is not distinct from $4::uuid",
    [tx.ws.id, tx.ws.userId, input.scope, input.listId],
  );
  if ((mine.rows[0]?.n ?? 0) >= MAX_VIEWS_PER_SCOPE) {
    throw new ViewRefused(`You can keep ${MAX_VIEWS_PER_SCOPE} saved views here. Delete one first.`);
  }
  const row = await checked(tx, async () =>
    (
      await tx.client.query<{ id: string }>(
        `insert into app.saved_views (workspace_id, created_by, name, scope, list_id, query, shared)
         values ($1, $2, $3, $4, $5, $6, $7) returning id`,
        [tx.ws.id, tx.ws.userId, name, input.scope, input.listId, query, input.shared],
      )
    ).rows[0]!,
  );
  await tx.audit({ action: "view.saved", targetType: "saved_view", targetId: row.id, after: { name, scope: input.scope, shared: input.shared } });
  return { id: row.id, name, query, shared: input.shared, mine: true, maker: null, updatedAt: new Date().toISOString() };
}

/** Renames and/or shares a view. Returns false when the reader may not see or change it. */
export async function changeView(
  tx: WorkspaceTx,
  id: string,
  change: { name?: string; shared?: boolean },
): Promise<boolean> {
  if (!UUID.test(id)) return false;
  const name = change.name === undefined ? null : cleanViewName(change.name);
  if (change.name !== undefined && !name) throw new ViewRefused("Give the view a name.");
  if (change.shared && !tx.ws.canEdit) throw new ViewRefused("Only editors can share a view with the workspace.");
  const done = await checked(tx, () =>
    tx.client.query<{ id: string }>(
      `update app.saved_views
          set name = coalesce($3, name), shared = coalesce($4, shared), updated_at = now()
        where workspace_id = $1 and id = $2 returning id`,
      [tx.ws.id, id, name, change.shared ?? null],
    ),
  );
  if (done.rows.length === 0) return false;
  await tx.audit({ action: "view.changed", targetType: "saved_view", targetId: id, after: { name, shared: change.shared } });
  return true;
}

export async function deleteView(tx: WorkspaceTx, id: string): Promise<boolean> {
  if (!UUID.test(id)) return false;
  const done = await tx.client.query(
    "delete from app.saved_views where workspace_id = $1 and id = $2 returning id",
    [tx.ws.id, id],
  );
  if (done.rows.length === 0) return false;
  await tx.audit({ action: "view.deleted", targetType: "saved_view", targetId: id });
  return true;
}
