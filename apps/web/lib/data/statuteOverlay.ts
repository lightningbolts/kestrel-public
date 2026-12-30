// The workspace overlay on the law explorer (K-562): "My bills" shades a node by the bills the
// reader's workspace tracks in the current session, coloured by the workspace's own position on
// each bill. Every read runs through the shared workspace helpers in lib/db (AGENTS.md rules 15
// and 16), never a raw query around them, and never through the shared cache: it is per reader.
import { sideOf, type Grade } from "@kestrel/schema/positions";
import type { ClientBase } from "pg";
import { asUser, inWorkspace, type TxOptions } from "@/lib/db";
import type { Code } from "@/lib/data/statutes";
import { overlaySide, type OverlaySide } from "@/lib/statutes/views";

export type LawWorkspace = { slug: string; name: string };

/** The reader's workspace: the one from the cookie when they belong to it, else their first by name. */
export async function lawWorkspace(userId: string | null, slug: string | null, options: TxOptions = {}): Promise<LawWorkspace | null> {
  if (!userId) return null;
  return asUser(userId, (_db, client) => lawWorkspaceOn(client, userId, slug), { ...options, readOnly: true });
}

/** Run inside the caller's read-only asUser transaction for this user. */
export async function lawWorkspaceOn(client: ClientBase, userId: string, slug: string | null): Promise<LawWorkspace | null> {
  const { rows } = await client.query<LawWorkspace>(
    `select w.slug, w.name
       from app.workspaces w
       join app.memberships m on m.workspace_id = w.id and m.user_id = $1
      where w.deleted_at is null
      order by case when w.slug = $2 then 0 else 1 end, w.name
      limit 1`,
    [userId, slug],
  );
  return rows[0] ?? null;
}

export type OverlayNode = {
  /** Distinct tracked bills whose sections change this node or a section under it. */
  bills: number;
  support: number;
  oppose: number;
  none: number;
  /** The colour: the side most of those bills take, or none for a tie or no positions. */
  side: OverlaySide;
};

export type LawOverlay = {
  workspace: LawWorkspace;
  /** When these numbers were read. */
  readAt: Date;
  /** Distinct tracked bills that change any node in this read. */
  totalBills: number;
  nodes: Record<string, OverlayNode>;
};

type Pair = { cite: string; billId: string; grade: Grade };

/**
 * The workspace's tracked bills under each of `cites` in the current session, with the workspace's
 * own position (a client's position is not the workspace's). `cites` are the nodes the open view
 * draws, so the read never walks the whole code.
 */
export async function lawOverlay(
  userId: string,
  slug: string,
  code: Code,
  cites: string[],
  sessionId: string | null,
  now: Date = new Date(),
): Promise<LawOverlay> {
  const unique = [...new Set(cites.filter(Boolean))];
  const empty: LawOverlay = { workspace: { slug, name: slug }, readAt: now, totalBills: 0, nodes: {} };
  if (unique.length === 0 || !sessionId) return empty;
  return inWorkspace(
    userId,
    slug,
    async (tx) => {
      const { rows } = await tx.client.query<Pair>(
        `with tracked as (
           select distinct i.bill_id
             from app.watchlist_items i
             join app.watchlists l on l.id = i.watchlist_id and l.archived_at is null
             join core.bills b on b.id = i.bill_id
            where i.workspace_id = $1 and b.jurisdiction_id = $2 and b.session_id = $3
              and b.removed_at is null),
         grades as (
           select t.bill_id, coalesce(p.grade, 'monitor') as grade
             from tracked t
             left join app.positions p
               on p.workspace_id = $1 and p.bill_id = t.bill_id and p.client_id is null)
         select distinct n.cite, g.bill_id as "billId", g.grade
           from core.statute_nodes n
           join core.statute_bill_links l
             on l.jurisdiction_id = n.jurisdiction_id
            and (l.cite = n.cite or l.cite like n.cite || '.%' or l.cite like n.cite || ' %')
           join grades g on g.bill_id = l.bill_id
          where n.jurisdiction_id = $2 and n.cite = any($4::text[])`,
        [tx.ws.id, code.jurisdictionId, sessionId, unique],
      );
      const nodes: Record<string, OverlayNode> = {};
      for (const cite of unique) nodes[cite] = { bills: 0, support: 0, oppose: 0, none: 0, side: "none" };
      const seen = new Set<string>();
      const bills = new Set<string>();
      for (const row of rows) {
        const key = `${row.cite}\u0000${row.billId}`;
        if (seen.has(key)) continue;
        seen.add(key);
        bills.add(row.billId);
        const node = nodes[row.cite]!;
        node.bills += 1;
        const side = sideOf(row.grade);
        if (side === "support") node.support += 1;
        else if (side === "oppose") node.oppose += 1;
        else node.none += 1;
      }
      for (const node of Object.values(nodes)) node.side = overlaySide(node.support, node.oppose);
      return { workspace: { slug: tx.ws.slug, name: tx.ws.name }, readAt: now, totalBills: bills.size, nodes };
    },
    { readOnly: true },
  );
}
