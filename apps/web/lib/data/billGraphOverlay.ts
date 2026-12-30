// Workspace position overlay for the bill connections graph (K-576, decision 0612): colours each
// node by the workspace's own position on that bill (navy support, amber oppose, pale blue no
// position, neutral untracked). Every read runs through inWorkspace in lib/db (AGENTS.md rules 15
// and 16), never a raw query and never through the shared cache.
import { sideOf, type Grade } from "@kestrel/schema/positions";
import { inWorkspace } from "@/lib/db";

export type BillPositionSide = "support" | "oppose" | "none" | "untracked";

export type BillGraphOverlay = {
  workspace: { slug: string; name: string };
  positions: Record<string, BillPositionSide>;
};

type PositionRow = {
  billId: string;
  tracked: boolean;
  grade: Grade | null;
};

/**
 * The workspace's own position on each bill in `billIds` (client positions are excluded).
 * Tracked bills with no sided position (or monitor/neutral/concerns) map to "none" (pale blue);
 * bills not tracked by the workspace and with no workspace position map to "untracked" (neutral).
 */
export async function billGraphOverlay(
  userId: string,
  slug: string,
  billIds: string[],
): Promise<BillGraphOverlay> {
  const unique = [...new Set(billIds.filter(Boolean))];
  if (unique.length === 0) {
    return { workspace: { slug, name: slug }, positions: {} };
  }
  return inWorkspace(
    userId,
    slug,
    async (tx) => {
      const { rows } = await tx.client.query<PositionRow>(
        `with wanted as (
           select unnest($2::uuid[]) as bill_id
         ),
         tracked as (
           select distinct i.bill_id
             from app.watchlist_items i
             join app.watchlists l on l.id = i.watchlist_id and l.archived_at is null
            where i.workspace_id = $1 and i.bill_id = any($2::uuid[])
         )
         select w.bill_id as "billId",
                (t.bill_id is not null) as tracked,
                p.grade
           from wanted w
           left join tracked t on t.bill_id = w.bill_id
           left join app.positions p
             on p.workspace_id = $1 and p.bill_id = w.bill_id and p.client_id is null`,
        [tx.ws.id, unique],
      );
      const positions: Record<string, BillPositionSide> = {};
      for (const id of unique) positions[id] = "untracked";
      for (const row of rows) {
        if (!row.tracked && !row.grade) {
          positions[row.billId] = "untracked";
          continue;
        }
        const side = row.grade ? sideOf(row.grade) : null;
        if (side === "support") positions[row.billId] = "support";
        else if (side === "oppose") positions[row.billId] = "oppose";
        else positions[row.billId] = "none";
      }
      return { workspace: { slug: tx.ws.slug, name: tx.ws.name }, positions };
    },
    { readOnly: true },
  );
}
