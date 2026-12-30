import { amendmentDrafts, clients, watchlists } from "@kestrel/schema/app";
import { ilike, isNull } from "drizzle-orm";
import { inWorkspace, NotFound } from "@/lib/db";
import { likePattern, type SearchItem } from "@/lib/search";

export async function workspaceItems(userId: string | null, slug: string | null, q: string): Promise<SearchItem[]> {
  if (!userId || !slug) return [];
  try {
    return await inWorkspace(userId, slug, async ({ db, ws, where }) => {
      const pattern = likePattern(q);
      const items: SearchItem[] = [];
      for (const [table, path, label] of [
        [watchlists, "lists", "List"], [clients, "clients", "Client"], [amendmentDrafts, "drafts", "Draft"],
      ] as const) {
        const title = "title" in table ? table.title : table.name;
        const active = "archivedAt" in table ? isNull(table.archivedAt) : undefined;
        const rows = await db.select({ id: table.id, title }).from(table)
          .where(where(table, active, ilike(title, pattern))).orderBy(title).limit(4);
        for (const row of rows) items.push({
          ...row, kind: "workspace", href: `/w/${ws.slug}/${path}/${row.id}`, context: `${ws.name}, ${label}`,
        });
      }
      return items;
    }, { readOnly: true });
  } catch (error) {
    if (error instanceof NotFound) return [];
    throw error;
  }
}
