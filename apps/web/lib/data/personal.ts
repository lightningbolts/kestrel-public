// The first Track or Follow (K-38, decision 0046). A signed-in user with no workspace who clicks
// Track this bill or Follow gets, in one transaction: a personal workspace with them as owner, one
// list named Watchlist (for Track), the bill or the follow, and the audit rows. A user whose
// workspace has no list gets the Watchlist there, if their role can edit.
import { randomBytes } from "node:crypto";
import type { ClientBase } from "pg";
import { asUser, bindWorkspace, type TxOptions, type WorkspaceTx } from "@/lib/db";
import { createList } from "@/lib/data/lists";
import { checkListLimit, lockLists } from "@/lib/data/limits";
import { createWorkspace, slugify, SlugTaken } from "@/lib/data/newWorkspace";
import { trackBill } from "@/lib/data/track";

export const WATCHLIST_NAME = "Watchlist";

/** Thrown when the click no longer has one place to go (the page was stale): the menu decides. */
export class ChooseFirst extends Error {}

/** "Jane's workspace" from the account name "Jane Doe", or "Personal" when there is no name. */
export function personalName(accountName: string | null | undefined): { name: string; slugBase: string } {
  const first = (accountName ?? "").trim().split(/\s+/)[0] ?? "";
  const base = slugify(first).slice(0, 40).replace(/-$/, "");
  return base ? { name: `${first}'s workspace`, slugBase: base } : { name: "Personal", slugBase: "personal" };
}

/** Make the personal workspace: the first free slug of base, base-2 ... base-5, then a random tail. */
async function makePersonal(client: ClientBase, userId: string): Promise<string> {
  const me = await client.query<{ name: string | null }>("select name from app.users where id = $1", [userId]);
  const { name, slugBase } = personalName(me.rows[0]?.name);
  const tries = [slugBase, ...[2, 3, 4, 5].map((n) => `${slugBase}-${n}`), `${slugBase}-${randomBytes(3).toString("hex")}`];
  for (const slug of tries) {
    try {
      await createWorkspace(client, slug, name);
      return slug;
    } catch (error) {
      if (!(error instanceof SlugTaken)) throw error;
    }
  }
  throw new Error("Could not find a free web address for the workspace. Try again.");
}

/**
 * Run `fn` in the user's only workspace, making a personal one first when they have none. A
 * transaction-scoped advisory lock on the user id orders two first clicks, so the second sees
 * the workspace the first made instead of making another. A user with several workspaces must
 * choose from the menu (ChooseFirst).
 */
export async function inPersonalWorkspace<T>(
  userId: string,
  fn: (tx: WorkspaceTx) => Promise<T>,
  options: TxOptions = {},
): Promise<T> {
  return asUser(
    userId,
    async (db, client) => {
      await client.query("select pg_advisory_xact_lock(hashtext($1 || $2))", ["kestrel.personal:", userId]);
      const { rows } = await client.query<{ slug: string }>(
        `select w.slug from app.memberships m join app.workspaces w on w.id = m.workspace_id
          where m.user_id = $1 and w.deleted_at is null`,
        [userId],
      );
      if (rows.length > 1) throw new ChooseFirst("Choose a workspace from the menu.");
      const made = rows.length === 0;
      const slug = made ? await makePersonal(client, userId) : rows[0]!.slug;
      const tx = await bindWorkspace(db, client, userId, slug);
      if (made) {
        await tx.audit({
          action: "workspace.created",
          targetType: "workspace",
          targetId: tx.ws.id,
          after: { name: tx.ws.name, slug, personal: true },
        });
      }
      return fn(tx);
    },
    options,
  );
}

/**
 * The list a one-click Track uses: the workspace's only open list, or a new Watchlist when it
 * has none. Only a role that can edit may make one; a viewer gets the plain refusal. Several
 * lists mean the user must choose (ChooseFirst). The list lock orders two clicks.
 */
export async function ensureList(tx: WorkspaceTx): Promise<string> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow adding bills.");
  await lockLists(tx);
  const { rows } = await tx.client.query<{ id: string }>(
    "select id from app.watchlists where workspace_id = $1 and archived_at is null order by created_at, id",
    [tx.ws.id],
  );
  if (rows.length === 1) return rows[0]!.id;
  if (rows.length > 1) throw new ChooseFirst("Choose a list from the menu.");
  await checkListLimit(tx);
  return createList(tx, WATCHLIST_NAME, null);
}

/**
 * The list browser-saved bills move into (K-919, decision 0820): the workspace-wide list named
 * Watchlist, else the only workspace-wide list, else a new workspace-wide Watchlist. Never a
 * client's list, even when it is the only one: its items carry the client's id, so that client's
 * guests would read bills the reader saved for themselves. Several lists and none named Watchlist
 * mean the reader must choose (ChooseFirst). The list lock orders two clicks.
 */
export async function ensureWorkspaceWatchlist(tx: WorkspaceTx): Promise<string> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow adding bills.");
  await lockLists(tx);
  const { rows } = await tx.client.query<{ id: string; name: string }>(
    `select id, name from app.watchlists
      where workspace_id = $1 and archived_at is null and client_id is null order by created_at, id`,
    [tx.ws.id],
  );
  const list = rows.find((r) => r.name === WATCHLIST_NAME) ?? (rows.length === 1 ? rows[0] : undefined);
  if (list) return list.id;
  if (rows.length > 1) throw new ChooseFirst("Choose a list from the menu.");
  await checkListLimit(tx);
  return createList(tx, WATCHLIST_NAME, null);
}

/** Put a bill on the workspace's only list, making the Watchlist first when there is none. */
export async function trackOnOnlyList(
  tx: WorkspaceTx,
  billId: string,
): Promise<{ identifier: string; slug: string; listId: string }> {
  const listId = await ensureList(tx);
  return { identifier: await trackBill(tx, listId, billId), slug: tx.ws.slug, listId };
}
