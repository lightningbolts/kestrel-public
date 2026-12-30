// Folder tree, lists, and list items. Writes record a row in app.audit_log (spec section 6).
import type { WorkspaceTx } from "@/lib/db";
import { parseIdentifier, splitIdentifiers } from "@/lib/identifiers";
import { checkBillLimit, checkListLimit, lockLists } from "@/lib/data/limits";
import { dropUntrackedPositionsFor } from "@/lib/data/positions";
import { auditMany } from "@/lib/data/auditBatch";
import { DEFAULT_GRADE } from "@kestrel/schema/positions";
import { removalLine } from "@/lib/removal";
import { OPEN_ITEMS } from "@/lib/data/openItems";
import { sharedInRequest } from "@/lib/requestCache";

export type Folder = { id: string; name: string; count: number; clientId: string | null };
export type ArchivedList = { id: string; name: string; clientId: string | null };
/** List names trim and hold at most this many characters, as the New list field does (K-949). */
export const LIST_NAME_MAX = 120;
export class ListRefused extends Error {}

/** The same checks the New list form applies: a name, trimmed, up to 120 characters. */
export function cleanListName(input: string): string {
  const name = input.trim();
  if (!name) throw new ListRefused("Enter a name for the list");
  if (name.length > LIST_NAME_MAX) throw new ListRefused("List names can be up to 120 characters.");
  return name;
}

/** The sidebar's folders, read once for the workspace frame and a page that lists them (K-1078). */
export const folderTree = (tx: WorkspaceTx) => sharedInRequest(tx, "folders", () => readFolders(tx));

async function readFolders(tx: WorkspaceTx) {
  const id = tx.ws.id;
  // A client guest counts only the drafts shared with their client (the policy says so too).
  const guest = tx.ws.role === "guest";
  // Four independent reads, sent together on a pipelined connection (decision 0824).
  const [all, lists, clients, drafts, archived] = await Promise.all([
    tx.client.query<{ count: number }>(
      `select count(distinct wi.bill_id)::int as count from ${OPEN_ITEMS} where wi.workspace_id = $1`,
      [id],
    ),
    tx.client.query<Folder>(
      `select l.id, l.name, l.client_id as "clientId",
              (select count(*)::int from ${OPEN_ITEMS}
                where wi.watchlist_id = l.id and wi.workspace_id = $1) as count
         from app.watchlists l
        where l.workspace_id = $1 and l.archived_at is null
        order by l.name`,
      [id],
    ),
    // A client's bills are the bills on its lists, plus the bills it holds a position on and the
    // bills an amendment draft belongs to (K-600, decision 0628). Without the union, work done for
    // a client that is not on one of its lists would not count anywhere.
    tx.client.query<Folder>(
      `select c.id, c.name, c.id as "clientId",
              (select count(distinct bill_id)::int from (
                 select wi.bill_id from ${OPEN_ITEMS}
                  where wi.client_id = c.id and wi.workspace_id = $1
                 union
                 select p.bill_id from app.positions p
                  where p.client_id = c.id and p.workspace_id = $1
                 union
                 select v.bill_id from app.amendment_drafts d
                   join core.bill_versions v on v.id = d.bill_version_id
                  where d.client_id = c.id and d.workspace_id = $1
               ) bills) as count
         from app.clients c
        where c.workspace_id = $1 and c.archived_at is null
        order by c.name`,
      [id],
    ),
    tx.client.query<{ count: number }>(
      `select count(*)::int as count from app.amendment_drafts
        where workspace_id = $1${guest ? " and status = 'client' and client_id = $2" : ""}`,
      guest ? [id, tx.ws.clientId] : [id],
    ),
    tx.client.query<ArchivedList>(
      // A client guest reads no archived list: the archived group is for members, not a guest.
      `select l.id, l.name, l.client_id as "clientId"
         from app.watchlists l
        where l.workspace_id = $1 and l.archived_at is not null and not $2::boolean
        order by l.name, l.id`,
      [id, guest],
    ),
  ]);
  return {
    allCount: all.rows[0]?.count ?? 0,
    lists: lists.rows,
    clients: clients.rows,
    draftCount: drafts.rows[0]?.count ?? 0,
    archived: archived.rows,
  };
}

export async function listById(tx: WorkspaceTx, listId: string) {
  const { rows } = await tx.client.query<{
    id: string;
    name: string;
    clientId: string | null;
    clientName: string | null;
  }>(
    `select l.id, l.name, l.client_id as "clientId", c.name as "clientName"
       from app.watchlists l left join app.clients c on c.id = l.client_id
      where l.workspace_id = $1 and l.id = $2 and l.archived_at is null`,
    [tx.ws.id, listId],
  );
  return rows[0] ?? null;
}

export async function clientById(tx: WorkspaceTx, clientId: string) {
  const { rows } = await tx.client.query<{ id: string; name: string }>(
    "select id, name from app.clients where workspace_id = $1 and id = $2",
    [tx.ws.id, clientId],
  );
  return rows[0] ?? null;
}

/** One bill where a client holds a position, for the client page's "Bill positions" section. */
export type ClientPositionRow = {
  billId: string;
  identifier: string;
  title: string;
  grade: string;
  setAt: string | null;
  setByName: string | null;
};

/** The distinct bills that belong to a client: on its lists, a position, or a draft (K-600). */
export async function clientBillCount(tx: WorkspaceTx, clientId: string): Promise<number> {
  const { rows } = await tx.client.query<{ n: number }>(
    `select count(distinct bill_id)::int as n from (
       select wi.bill_id from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.client_id = $2
       union
       select p.bill_id from app.positions p where p.workspace_id = $1 and p.client_id = $2
       union
       select v.bill_id from app.amendment_drafts d join core.bill_versions v on v.id = d.bill_version_id
        where d.workspace_id = $1 and d.client_id = $2
     ) bills`,
    [tx.ws.id, clientId],
  );
  return rows[0]?.n ?? 0;
}

/** A client's positions, for its page (K-600). The workspace filter and RLS both apply. */
export async function clientPositionRows(tx: WorkspaceTx, clientId: string): Promise<ClientPositionRow[]> {
  const { rows } = await tx.client.query<ClientPositionRow>(
    `select p.bill_id as "billId", b.identifier, coalesce(b.short_title, b.title) as title,
            p.grade, p.set_at::text as "setAt", u.name as "setByName"
       from app.positions p
       join core.bills b on b.id = p.bill_id
       left join app.users u on u.id = p.set_by
      where p.workspace_id = $1 and p.client_id = $2 and b.removed_at is null
      order by b.last_action_on desc nulls last, b.identifier`,
    [tx.ws.id, clientId],
  );
  return rows;
}

/** How a menu of holders names the workspace itself: the position editor and "List for" (K-387). */
export function workspaceHolder(name: string): string {
  return `${name} (the workspace)`;
}

/**
 * The client a new list may be for: one of this workspace's current clients, or null for an id
 * that is malformed, another workspace's, archived, or made up (K-387, decision 0456). The check
 * is by workspace in code as well as by row-level security (AGENTS.md rule 16).
 */
export async function currentClientId(tx: WorkspaceTx, clientId: string): Promise<string | null> {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(clientId)) return null;
  const { rows } = await tx.client.query<{ id: string }>(
    "select id from app.clients where workspace_id = $1 and id = $2 and archived_at is null",
    [tx.ws.id, clientId],
  );
  return rows[0]?.id ?? null;
}

export async function createList(
  tx: WorkspaceTx,
  name: string,
  clientId: string | null,
): Promise<string> {
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.watchlists (workspace_id, client_id, name, created_by)
     values ($1, $2, $3, $4) returning id`,
    [tx.ws.id, clientId, name, tx.ws.userId],
  );
  const id = rows[0]!.id;
  await tx.audit({ action: "list.created", targetType: "watchlist", targetId: id, after: { name, clientId } });
  return id;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Rename an open list (K-949). Names follow the New list checks. Only an editor may rename; the
 * role is checked here as well as by row-level security. Returns the list's new name and client,
 * or null when it is gone, archived, or not in this workspace.
 */
export async function renameList(
  tx: WorkspaceTx,
  listId: string,
  input: string,
): Promise<{ id: string; name: string; clientId: string | null; changed: boolean } | null> {
  if (!tx.ws.canEdit) throw new ListRefused("Viewers cannot change lists.");
  if (!UUID.test(listId)) return null;
  const name = cleanListName(input);
  const { rows } = await tx.client.query<{ name: string; clientId: string | null }>(
    `select name, client_id as "clientId" from app.watchlists
      where workspace_id = $1 and id = $2 and archived_at is null`,
    [tx.ws.id, listId],
  );
  const old = rows[0];
  if (!old) return null;
  if (old.name === name) return { id: listId, name, clientId: old.clientId, changed: false };
  const done = await tx.client.query(
    `update app.watchlists set name = $3
      where workspace_id = $1 and id = $2 and archived_at is null returning id`,
    [tx.ws.id, listId, name],
  );
  if (done.rowCount === 0) return null;
  await tx.audit({
    action: "list.renamed",
    targetType: "watchlist",
    targetId: listId,
    before: { name: old.name, clientId: old.clientId },
    after: { name, clientId: old.clientId },
  });
  return { id: listId, name, clientId: old.clientId, changed: true };
}

/**
 * Archive an open list (K-949): archived_at is set and nothing is deleted, so its bills,
 * positions, and history stay as they were. Editors only. Returns the list's name and client,
 * or null when it is gone, already archived, or not in this workspace.
 */
export async function archiveList(
  tx: WorkspaceTx,
  listId: string,
): Promise<{ id: string; name: string; clientId: string | null } | null> {
  if (!tx.ws.canEdit) throw new ListRefused("Viewers cannot change lists.");
  if (!UUID.test(listId)) return null;
  const { rows } = await tx.client.query<{ name: string; clientId: string | null }>(
    `select name, client_id as "clientId" from app.watchlists
      where workspace_id = $1 and id = $2 and archived_at is null`,
    [tx.ws.id, listId],
  );
  const old = rows[0];
  if (!old) return null;
  const done = await tx.client.query<{ archivedAt: string }>(
    `update app.watchlists set archived_at = now()
      where workspace_id = $1 and id = $2 and archived_at is null
      returning archived_at::text as "archivedAt"`,
    [tx.ws.id, listId],
  );
  if (done.rowCount === 0) return null;
  await tx.audit({
    action: "list.archived",
    targetType: "watchlist",
    targetId: listId,
    before: { name: old.name, clientId: old.clientId },
    after: { name: old.name, clientId: old.clientId, archivedAt: done.rows[0]!.archivedAt },
  });
  return { id: listId, name: old.name, clientId: old.clientId };
}

/**
 * Put an archived list back (K-949). It takes a place in the Free plan's one-list count, checked
 * under the same lock as making a list, and is refused with LimitReached when that would go
 * past the plan's limit; nothing changes on a refusal. Editors only.
 */
export async function restoreList(
  tx: WorkspaceTx,
  listId: string,
): Promise<{ id: string; name: string; clientId: string | null } | null> {
  if (!tx.ws.canEdit) throw new ListRefused("Viewers cannot change lists.");
  if (!UUID.test(listId)) return null;
  const { rows } = await tx.client.query<{ name: string; clientId: string | null }>(
    `select name, client_id as "clientId" from app.watchlists
      where workspace_id = $1 and id = $2 and archived_at is not null`,
    [tx.ws.id, listId],
  );
  const old = rows[0];
  if (!old) return null;
  await lockLists(tx);
  const bills = await tx.client.query<{ id: string }>(
    `select wi.bill_id as id from app.watchlist_items wi
      where wi.workspace_id = $1 and wi.watchlist_id = $2`,
    [tx.ws.id, listId],
  );
  const rules = await tx.client.query<{ target: string }>(
    "select target from app.watchlist_rules where workspace_id = $1 and watchlist_id = $2",
    [tx.ws.id, listId],
  );
  await checkBillLimit(tx, bills.rows.map((r) => r.id), rules.rows.map((r) => r.target));
  await checkListLimit(tx);
  const done = await tx.client.query(
    `update app.watchlists set archived_at = null
      where workspace_id = $1 and id = $2 and archived_at is not null returning id`,
    [tx.ws.id, listId],
  );
  if (done.rowCount === 0) return null;
  await tx.audit({
    action: "list.restored",
    targetType: "watchlist",
    targetId: listId,
    before: { name: old.name, clientId: old.clientId, archived: true },
    after: { name: old.name, clientId: old.clientId, archived: false },
  });
  return { id: listId, name: old.name, clientId: old.clientId };
}

/**
 * What removing an item would take with it (K-912, decision 0813): a bill's positions belong to
 * the bill and go when no list in the workspace tracks it any more (decision 0143), so the last
 * list's Remove names how many. Locks every item on the bill, in id order as setPosition does, so a
 * removal from another list waits and then counts again (`lock` false for the confirm's read-only
 * look ahead). Null for an item that is gone.
 */
export type RemovalImpact = { identifier: string; lastList: boolean; positions: number };

export async function removalImpact(tx: WorkspaceTx, itemId: string, lock = true): Promise<RemovalImpact | null> {
  const { rows } = await tx.client.query<{ billId: string; identifier: string }>(
    `select wi.bill_id as "billId", b.identifier from app.watchlist_items wi join core.bills b on b.id = wi.bill_id
      where wi.workspace_id = $1 and wi.id = $2`,
    [tx.ws.id, itemId],
  );
  const item = rows[0];
  if (!item) return null;
  const items = await tx.client.query<{ id: string }>(
    `select id from app.watchlist_items where workspace_id = $1 and bill_id = $2 order by id${lock ? " for update" : ""}`,
    [tx.ws.id, item.billId],
  );
  const positions = await tx.client.query<{ n: number }>(
    "select count(*)::int as n from app.positions where workspace_id = $1 and bill_id = $2",
    [tx.ws.id, item.billId],
  );
  const lastList = !items.rows.some((r) => r.id !== itemId);
  return { identifier: item.identifier, lastList, positions: lastList ? positions.rows[0]!.n : 0 };
}

/** The confirm's words for a removal that would delete positions; null when it deletes none. */
export function removalDetail(impact: RemovalImpact | null): string | null {
  return impact?.lastList ? removalLine(impact.positions) : null;
}

/** The refusal of a last-list removal the reader was not told would delete positions (K-912). */
export function heldMessage(identifier: string, positions: number): string {
  const n = positions === 1 ? "its 1 position" : `its ${positions.toLocaleString("en-US")} positions`;
  return `Nothing was removed. This is ${identifier}'s last list, so removing it will delete ${n}. Remove it again and confirm to delete them.`;
}

/** A removal held back because it would delete positions the reader was not told of. */
export type RemovalHeld = { held: RemovalImpact };

/**
 * True when a removal must wait (K-912, decision 0813): it would delete positions and the reader
 * was told a different number, or none. Only the exact count goes ahead, with scripts or without,
 * so a position added after the reader looked is never covered by their yes.
 */
export function removalHeld(impact: RemovalImpact, dropPositions: string): boolean {
  return impact.lastList && impact.positions > 0 && dropPositions !== String(impact.positions);
}

/** A held removal from a caller that answers by throwing (Track this bill, the assistant's Undo). */
export class RemovalHeldError extends Error {
  constructor(readonly held: RemovalImpact) {
    super(heldMessage(held.identifier, held.positions));
    this.name = "RemovalHeldError";
  }
}

/**
 * Removes an item. `dropPositions` is the count the confirm told the reader (K-912): the number
 * of positions the removal deletes, from the confirm's look ahead or, without scripts, from the
 * row as the page rendered it. When it is given and the removal would delete a different number,
 * nothing is removed and the impact comes back, so a reader never loses positions they were not
 * told about. Left out, the removal goes ahead as before (the data layer's own callers).
 */
export async function removeItem(
  tx: WorkspaceTx,
  itemId: string,
  opts: { dropPositions?: string; undo?: string } = {},
): Promise<boolean | RemovalHeld> {
  let confirmed: number | undefined;
  if (opts.dropPositions !== undefined) {
    const impact = await removalImpact(tx, itemId);
    if (!impact) return false;
    if (removalHeld(impact, opts.dropPositions)) return { held: impact };
    confirmed = impact.positions;
  }
  return (await removeItems(tx, [itemId], opts.undo, confirmed)) > 0;
}

/**
 * A removal whose delete found a different number of positions than the reader confirmed (a
 * position was added after the count). Thrown inside the transaction, so nothing is removed.
 */
export class PositionsChangedError extends Error {
  constructor(readonly deleted: number) {
    super("Nothing was removed. A position changed while the removal ran. Remove it again to see the new count.");
    this.name = "PositionsChangedError";
  }
}

/**
 * Removes several items in a fixed number of statements (K-929): one delete, one audit insert for
 * the items, one delete and one audit insert for the positions no list tracks any more. The
 * caller holds the locks (listItemsFor) and has confirmed any positions that go
 * (bulkRemovalImpact), whose count is `confirmed`: when the delete takes a different number of
 * positions, the removal throws PositionsChangedError. Returns how many items were removed.
 *
 * Positions are per bill and client (K-88, decision 0143): each item's audit row names the grade
 * the item showed, and a bill's positions go only when no list in the workspace tracks it.
 *
 * Undo (K-929, decision 0829): the rows also hold what is needed to put the removal back (the
 * item's client, owner, priority, and added date; each deleted position in full). With `undo`,
 * a token the caller made, every row of this removal carries it, and `restoreRemoval`
 * (lib/data/undo.ts) restores from those rows alone.
 */
export async function removeItems(
  tx: WorkspaceTx,
  itemIds: readonly string[],
  undo?: string,
  confirmed?: number,
): Promise<number> {
  if (itemIds.length === 0) return 0;
  const { rows } = await tx.client.query<{
    id: string;
    billId: string;
    watchlistId: string;
    clientId: string | null;
    assigneeId: string | null;
    priority: number;
    addedAt: string;
    addedBy: string;
    position: string;
  }>(
    `with gone as (
       delete from app.watchlist_items where workspace_id = $1 and id = any($2::uuid[])
       returning id, bill_id, watchlist_id, client_id, assignee_id, priority, added_at, added_by)
     select g.id, g.bill_id as "billId", g.watchlist_id as "watchlistId", g.client_id as "clientId",
            g.assignee_id as "assigneeId", g.priority, g.added_at::text as "addedAt", g.added_by as "addedBy",
            coalesce(p.grade, '${DEFAULT_GRADE}') as position
       from gone g
       left join app.positions p on p.workspace_id = $1 and p.bill_id = g.bill_id
                                and p.client_id is not distinct from g.client_id`,
    [tx.ws.id, itemIds],
  );
  // Someone else already removed every item: nothing was deleted, so there is nothing to compare
  // the confirmed count with, and the reader hears "already off the list", not a changed count.
  if (rows.length === 0) return 0;
  const order = new Map(itemIds.map((id, i) => [id, i]));
  rows.sort((a, b) => order.get(a.id)! - order.get(b.id)!);
  await auditMany(
    tx,
    rows.map((r) => ({
      action: "item.removed",
      targetType: "watchlist_item",
      targetId: r.id,
      before: {
        billId: r.billId,
        watchlistId: r.watchlistId,
        position: r.position,
        clientId: r.clientId,
        assigneeId: r.assigneeId,
        priority: r.priority,
        addedAt: r.addedAt,
        addedBy: r.addedBy,
        ...(undo ? { undo } : {}),
      },
    })),
  );
  const dropped = await dropUntrackedPositionsFor(tx, [...new Set(rows.map((r) => r.billId))], undo);
  // The count the reader confirmed is checked against what this delete took, so a position added
  // after the count is never deleted unconfirmed: the throw rolls the whole removal back.
  if (confirmed !== undefined && dropped !== confirmed) throw new PositionsChangedError(dropped);
  return rows.length;
}

/** `overLimit` holds the bills a Free-plan workspace had no room for (decision 0040). */
type PasteDetails = { duplicate: string[]; ambiguous: string[]; truncated: string[] };
export type BulkResult = Partial<PasteDetails> & {
  added: string[];
  already: string[];
  unresolved: string[];
  overLimit: string[];
  error?: string;
  jurisdiction?: string;
};

/**
 * One pasted identifier to the most recent bill it names. The key match comes first, so
 * Washington's version prefixes still resolve (rule 6). A state form the key parser does not
 * read, such as Florida's `HB 1D`, Nebraska's `LB 1001A`, or Michigan's `HJR A` (decision 0144),
 * falls back to the bill's own display identifier, compared without spaces or periods.
 */
export async function findBill(
  tx: WorkspaceTx,
  jurisdictionId: string,
  abbr: string,
  input: string,
): Promise<{ id: string; identifier: string } | undefined> {
  const ref = parseIdentifier(input, abbr);
  if (ref) {
    const bill = await tx.client.query<{ id: string; identifier: string }>(
      `select b.id, b.identifier from core.bills b join core.sessions s on s.id = b.session_id
        where b.jurisdiction_id = $1 and b.bill_type = $2 and b.base_number = $3
          and b.removed_at is null
        order by s.start_date desc nulls last limit 1`,
      [jurisdictionId, ref.billType, ref.baseNumber],
    );
    if (bill.rows[0]) return bill.rows[0];
  }
  const compact = input.toUpperCase().replace(/[\s.]/g, "");
  if (!compact) return undefined;
  const bill = await tx.client.query<{ id: string; identifier: string }>(
    `select b.id, b.identifier from core.bills b join core.sessions s on s.id = b.session_id
      where b.jurisdiction_id = $1 and b.removed_at is null
        and upper(regexp_replace(b.identifier, '[[:space:].]', '', 'g')) = $2
      order by s.start_date desc nulls last limit 1`,
    [jurisdictionId, compact],
  );
  return bill.rows[0];
}

type Match = { id: string; identifier: string };

// Look up keys through bills_list_number, then scan display forms once for the misses.
// Keep all ties in the latest session date so a paste never silently picks between bills.
async function resolvePaste(tx: WorkspaceTx, jurisdictionId: string, abbr: string, inputs: string[]) {
  const refs = inputs.map(input => parseIdentifier(input, abbr));
  const keyed = await tx.client.query<Match & { idx: number }>(
    `select (k.ord - 1)::int as idx, found.*
       from unnest($2::text[], $3::int[]) with ordinality as k(kind, num, ord)
       cross join lateral (
         select b.id, b.identifier from core.bills b join core.sessions s on s.id = b.session_id
          where b.jurisdiction_id = $1 and b.removed_at is null
            and b.bill_type = k.kind and b.base_number = k.num
          order by s.start_date desc nulls last fetch first 1 row with ties
       ) found`,
    [jurisdictionId, refs.map(r => r?.billType), refs.map(r => r?.baseNumber)],
  );
  const matches = inputs.map((): Match[] => []);
  for (const bill of keyed.rows) matches[bill.idx ?? 0]!.push(bill);
  const missing = new Map<string, number[]>();
  inputs.forEach((input, idx) => {
    if (matches[idx]!.length) return;
    const compact = input.toUpperCase().replace(/[\s.]/g, "");
    if (compact) missing.set(compact, [...(missing.get(compact) ?? []), idx]);
  });
  if (missing.size) {
    const display = await tx.client.query<Match & { compact: string }>(
      `select id, identifier, compact from (
         select b.id, b.identifier, k.compact,
                dense_rank() over (partition by k.compact order by s.start_date desc nulls last) as recency
           from unnest($2::text[]) as k(compact)
           join core.bills b on upper(regexp_replace(b.identifier, '[[:space:].]', '', 'g')) = k.compact
           join core.sessions s on s.id = b.session_id
          where b.jurisdiction_id = $1 and b.removed_at is null
       ) ranked where recency = 1`,
      [jurisdictionId, [...missing.keys()]],
    );
    for (const bill of display.rows) {
      for (const idx of missing.get(bill.compact)!) matches[idx]!.push(bill);
    }
  }
  return matches;
}

export async function addBills(
  tx: WorkspaceTx,
  listId: string,
  jurisdictionId: string,
  text: string,
  undo?: string,
) {
  const list = await listById(tx, listId);
  if (!list) throw new Error("list not found");
  const j = await tx.client.query<{ abbr: string }>(
    "select abbr from core.jurisdictions where id = $1",
    [jurisdictionId],
  );
  const abbr = j.rows[0]?.abbr;
  if (!abbr) throw new Error("unknown jurisdiction");
  const all = splitIdentifiers(text);
  const inputs = all.slice(0, 200);
  const result: BulkResult & PasteDetails & { clientId: string | null } = {
    clientId: list.clientId, jurisdiction: jurisdictionId,
    added: [], already: [], unresolved: [], overLimit: [], duplicate: [], ambiguous: [], truncated: all.slice(200),
  };
  const matches = await resolvePaste(tx, jurisdictionId, abbr, inputs);
  const unique = new Map<string, Match>();
  matches.forEach((bills, i) => {
    const input = inputs[i]!;
    const bill = bills[0];
    if (!bill) result.unresolved.push(input);
    else if (bills.length > 1) result.ambiguous.push(input);
    else if (unique.has(bill.id)) result.duplicate.push(input);
    else unique.set(bill.id, bill);
  });
  // Existing AddBills forms also render this field, including without scripts.
  const issues = [];
  if (result.ambiguous.length) {
    issues.push(`Multiple bills matched ${result.ambiguous.join(", ")}. Open each bill to track it individually.`);
  }
  if (result.truncated.length) {
    issues.push(`Only the first 200 entries were checked. Still in the box: ${result.truncated.join(", ")}.`);
  }
  if (issues.length) result.error = issues.join(" ");
  if (!unique.size) return result;
  await insertBills(tx, listId, list.clientId, [...unique.values()], result, undo);
  return result;
}

/**
 * Adds bills chosen by id, not by number (K-951): the topic comparison lists every session, where one
 * number names a different bill each session. Same plan limit, audit, and Undo as a paste.
 */
export async function addBillsById(tx: WorkspaceTx, listId: string, billIds: readonly string[], undo?: string) {
  const list = await listById(tx, listId);
  if (!list) throw new Error("list not found");
  const { rows } = await tx.client.query<Match>(
    "select id, identifier from core.bills where id = any($1::uuid[]) and removed_at is null order by identifier, id",
    [billIds],
  );
  const result: BulkOutcome & { clientId: string | null } = { clientId: list.clientId, added: [], already: [], overLimit: [] };
  if (rows.length) await insertBills(tx, listId, list.clientId, rows, result, undo);
  return result;
}

type BulkOutcome = Pick<BulkResult, "added" | "already" | "overLimit">;

/** The writing half of addBills and addBillsById; fills `result` with what happened to each bill. */
async function insertBills(
  tx: WorkspaceTx,
  listId: string,
  clientId: string | null,
  bills: readonly Match[],
  result: BulkOutcome,
  undo?: string,
): Promise<void> {
  // Take the same transaction lock as a single Track. Existing workspace bills cost no slots.
  let room = await checkBillLimit(tx, []);
  const present = new Set<string>();
  if (Number.isFinite(room)) {
    const tracked = await tx.client.query<{ id: string }>(
      `select distinct wi.bill_id as id from ${OPEN_ITEMS}
        where wi.workspace_id = $1 and wi.bill_id = any($2::uuid[])`,
      [tx.ws.id, bills.map((b) => b.id)],
    );
    for (const row of tracked.rows) present.add(row.id);
  }
  const accepted: Match[] = [];
  for (const bill of bills) {
    if (!present.has(bill.id)) {
      if (room <= 0) {
        result.overLimit.push(bill.identifier);
        continue;
      }
      room--;
    }
    accepted.push(bill);
  }
  if (!accepted.length) return;
  // Audit exactly the rows inserted, even when a concurrent paste wins the unique constraint.
  // With `undo`, each audit row carries the change's token for the toast's Undo (K-940).
  const inserted = await tx.client.query<{ id: string }>(
    `with added as (
       insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, client_id, added_by)
       select $1::uuid, $2::uuid, bill_id, $4::uuid, $5::uuid from unnest($3::uuid[]) as input(bill_id)
       on conflict (watchlist_id, bill_id) do nothing
       returning id, workspace_id, added_by, bill_id, watchlist_id
     ), logged as (
       insert into app.audit_log (workspace_id, actor_id, action, target_type, target_id, after)
       select workspace_id, added_by, 'item.added', 'watchlist_item', id::text,
              jsonb_build_object('billId', bill_id, 'watchlistId', watchlist_id${
                undo ? ", 'undo', $6::text" : ""
              }) from added
     ) select bill_id as id from added`,
    undo
      ? [tx.ws.id, listId, accepted.map(b => b.id), clientId, tx.ws.userId, undo]
      : [tx.ws.id, listId, accepted.map(b => b.id), clientId, tx.ws.userId],
  );
  const added = new Set(inserted.rows.map(row => row.id));
  for (const bill of accepted) (added.has(bill.id) ? result.added : result.already).push(bill.identifier);
}

/** What the first paste offers: the workspace's open lists, each with its holder, and the
 * legislatures a number can belong to. */
export async function pasteChoices(tx: WorkspaceTx) {
  const lists = await tx.client.query<{ id: string; name: string; holder: string }>(
    `select l.id, l.name, coalesce(c.name, $2) as holder
       from app.watchlists l left join app.clients c on c.workspace_id = l.workspace_id and c.id = l.client_id
      where l.workspace_id = $1 and l.archived_at is null order by l.name, holder, l.id`,
    [tx.ws.id, tx.ws.name],
  );
  return { lists: lists.rows, jurisdictions: await jurisdictions(tx) };
}

export async function jurisdictions(tx: WorkspaceTx) {
  return (
    await tx.client.query<{ id: string; name: string; abbr: string }>(
      `select id, name, abbr from core.jurisdictions
        where kind in ('federal', 'state', 'territory', 'district')
        order by (kind = 'federal'), name`,
    )
  ).rows;
}

/**
 * The legislature the add-bills menu starts on (UI test 2026-11-25, F-37): the one most of the
 * list's bills are from, else the home state, else the first in the menu. The box's example bill
 * numbers are Washington's, so an empty list starts on Washington, not Alabama.
 */
export function defaultJurisdiction(
  rows: { jurisdictionId: string }[],
  all: { id: string; abbr: string }[],
  homeAbbr: string,
): string | null {
  const counts = new Map<string, number>();
  for (const r of rows) counts.set(r.jurisdictionId, (counts.get(r.jurisdictionId) ?? 0) + 1);
  const listed = new Set(all.map((j) => j.id));
  const most = [...counts].filter(([id]) => listed.has(id)).sort((a, b) => b[1] - a[1])[0]?.[0];
  return most ?? all.find((j) => j.abbr === homeAbbr)?.id ?? all[0]?.id ?? null;
}
