// "Track this bill" from public pages (decision 0040). A bill is tracked when it sits on a list in
// a workspace the user belongs to. Reads here are per user, so they run through asUser and never
// through the shared cache (lib/cache.ts).
import type { ClientBase } from "pg";
import { asUser, type TxOptions, type WorkspaceTx } from "@/lib/db";
import type { Plan, Role } from "@kestrel/schema/app";
import { listById, removalHeld, removalImpact, RemovalHeldError } from "@/lib/data/lists";
import { checkBillLimit } from "@/lib/data/limits";
import { dropUntrackedPositions, gradeFor } from "@/lib/data/positions";

export { LimitReached, PUBLIC_BILL_LIMIT } from "@/lib/data/limits";

/** `name` is left out on a public page (withoutNames). */
export type TrackList = { id: string; name?: string; tracked: boolean };
export type TrackWorkspace = {
  slug: string;
  name?: string;
  plan: Plan;
  role: Role;
  canEdit: boolean;
  lists: TrackList[];
};

type RawTargets = { workspaces: (Omit<TrackWorkspace, "lists" | "name"> & { name: string; lists: { id: string; name: string; billIds: string[] }[] })[] };

/** Every workspace the user belongs to, its open lists, and which of these bills each list holds. */
export async function trackTargets(userId: string, billIds: string[], options: TxOptions = {}): Promise<RawTargets> {
  return asUser(userId, (_db, client) => trackTargetsOn(client, userId, billIds), { ...options, readOnly: true });
}

/** Run inside the caller's read-only asUser transaction for this user. */
export async function trackTargetsOn(client: ClientBase, userId: string, billIds: string[]): Promise<RawTargets> {
  // Started together (K-945): neither needs the other's rows, and a pipelined client sends both in
  // one round trip. On any other client pg runs them in turn, as before.
  const wsRows = client.query<{ id: string; slug: string; name: string; plan: Plan; role: Role }>(
    `select w.id, w.slug, w.name, w.plan, m.role
       from app.workspaces w
       join app.memberships m on m.workspace_id = w.id and m.user_id = $1
      where w.deleted_at is null
      order by w.name`,
    [userId],
  );
  const listRows = client.query<{ id: string; workspaceId: string; name: string; billIds: string[] }>(
    `select l.id, l.workspace_id as "workspaceId", l.name,
            coalesce(array_agg(i.bill_id) filter (where i.bill_id = any($2::uuid[])), '{}') as "billIds"
       from app.watchlists l
       join app.memberships m on m.workspace_id = l.workspace_id and m.user_id = $1
       left join app.watchlist_items i on i.watchlist_id = l.id
      where l.archived_at is null
      group by l.id
      order by l.name`,
    [userId, billIds],
  );
  const [ws, lists] = await Promise.all([wsRows, listRows]);
  return {
    workspaces: ws.rows.map((w) => ({
      slug: w.slug,
      name: w.name,
      plan: w.plan,
      role: w.role,
      canEdit: ["owner", "admin", "editor"].includes(w.role),
      lists: lists.rows
        .filter((l) => l.workspaceId === w.id)
        .map((l) => ({ id: l.id, name: l.name, billIds: l.billIds })),
    })),
  };
}

/** The menu for one bill: each list checked when it holds the bill. */
export function targetsForBill(raw: RawTargets, billId: string): TrackWorkspace[] {
  return raw.workspaces.map((w) => ({
    ...w,
    lists: w.lists.map((l) => ({ id: l.id, name: l.name, tracked: l.billIds.includes(billId) })),
  }));
}

/**
 * The same menu with no workspace or list name in it, for a public page: what a page passes to a
 * button is printed in its HTML (K-919, decision 0820). The button asks for the names when its
 * reader opens the menu (menuNamesAction).
 */
export function withoutNames(workspaces: TrackWorkspace[]): TrackWorkspace[] {
  return workspaces.map((w) => ({
    slug: w.slug,
    plan: w.plan,
    role: w.role,
    canEdit: w.canEdit,
    lists: w.lists.map((l) => ({ id: l.id, tracked: l.tracked })),
  }));
}

/** The names a public Track or Follow menu shows once opened: workspaces by slug, lists by id. */
export type MenuNames = { workspaces: Record<string, string>; lists: Record<string, string> };

/** Every workspace and open list the user can read, by name. */
export async function menuNames(userId: string): Promise<MenuNames> {
  const { workspaces } = await trackTargets(userId, []);
  return {
    workspaces: Object.fromEntries(workspaces.map((w) => [w.slug, w.name])),
    lists: Object.fromEntries(workspaces.flatMap((w) => w.lists.map((l) => [l.id, l.name]))),
  };
}

async function billLabel(tx: WorkspaceTx, billId: string): Promise<string> {
  const { rows } = await tx.client.query<{ identifier: string }>(
    "select identifier from core.bills where id = $1 and removed_at is null",
    [billId],
  );
  const id = rows[0]?.identifier;
  if (!id) throw new Error("That bill is not in Kestrel.");
  return id;
}

/** Put a bill on a list. Returns the bill number, for the toast. */
export async function trackBill(tx: WorkspaceTx, listId: string, billId: string): Promise<string> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow adding bills.");
  const identifier = await billLabel(tx, billId);
  const list = await listById(tx, listId);
  if (!list) throw new Error("That list is gone.");
  await checkBillLimit(tx, [billId]);
  const ins = await tx.client.query<{ id: string }>(
    `insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, client_id, added_by)
     values ($1, $2, $3, $4, $5)
     on conflict (watchlist_id, bill_id) do nothing returning id`,
    [tx.ws.id, listId, billId, list.clientId, tx.ws.userId],
  );
  const itemId = ins.rows[0]?.id;
  if (itemId) {
    await tx.audit({
      action: "item.added",
      targetType: "watchlist_item",
      targetId: itemId,
      after: { billId, watchlistId: listId },
    });
  }
  return identifier;
}

/**
 * Take a bill off a list. Returns the bill number, for the toast. `dropPositions` is the count of
 * positions the reader was told the removal deletes (K-912, decision 0813), as the table's Remove
 * sends: when it is given and the list is the bill's last with a different number of positions,
 * nothing is removed and a RemovalHeldError carries the count, under the same locks as
 * removeItem. Left out, the removal goes ahead as before (the data layer's own callers).
 */
export async function untrackBill(
  tx: WorkspaceTx,
  listId: string,
  billId: string,
  opts: { dropPositions?: string } = {},
): Promise<string> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow removing bills.");
  const identifier = await billLabel(tx, billId);
  // With a count to check, only the item it was checked against goes (K-932): one tracked again
  // meanwhile has its own positions, which the reader was not told of.
  let checked: string | null = null;
  if (opts.dropPositions !== undefined) {
    const item = await tx.client.query<{ id: string }>(
      "select id from app.watchlist_items where workspace_id = $1 and watchlist_id = $2 and bill_id = $3",
      [tx.ws.id, listId, billId],
    );
    if (!item.rows[0]) return identifier;
    checked = item.rows[0].id;
    const impact = await removalImpact(tx, checked);
    if (impact && removalHeld(impact, opts.dropPositions)) throw new RemovalHeldError(impact);
  }
  const { rows } = await tx.client.query<{ id: string; clientId: string | null }>(
    `delete from app.watchlist_items where workspace_id = $1 and watchlist_id = $2 and bill_id = $3
       and ($4::uuid is null or id = $4)
     returning id, client_id as "clientId"`,
    [tx.ws.id, listId, billId, checked],
  );
  // Positions are per bill and client (K-88, decision 0143): the audit row records the one the
  // item showed, and the bill's positions go only when no list in the workspace tracks it.
  for (const row of rows) {
    await tx.audit({
      action: "item.removed",
      targetType: "watchlist_item",
      targetId: row.id,
      before: { billId, watchlistId: listId, position: await gradeFor(tx, billId, row.clientId) },
    });
  }
  if (rows.length) await dropUntrackedPositions(tx, billId);
  return identifier;
}
