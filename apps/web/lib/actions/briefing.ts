"use server";
// The read behind "Copy briefing" in a list's bulk bar (K-940, decision 0841). It only reads, as the
// signed-in member, inside inWorkspace; it never writes and takes no lock. The browser formats and
// copies the rows (lib/briefing.ts), because a clipboard write needs the reader's own click.
import { requireUserId } from "@/lib/auth";
import { inWorkspace } from "@/lib/db";
import { briefingRows } from "@/lib/data/briefing";
import type { BriefingAnswer } from "@/lib/briefingCopy";

export async function briefingAction(slug: string, listId: string, itemIds: string[]): Promise<BriefingAnswer> {
  const userId = await requireUserId();
  if (!Array.isArray(itemIds) || !/^[0-9a-f-]{36}$/i.test(String(listId))) return { error: "Select bills in the table first." };
  try {
    return await inWorkspace(
      userId,
      slug,
      async (tx) => {
        const rows = await briefingRows(tx, listId, itemIds);
        if (rows.length === 0) return { error: "Those bills are no longer on this list. Reload the page and select again." };
        const list = await tx.client.query<{ name: string }>(
          "select name from app.watchlists where workspace_id = $1 and id = $2 and archived_at is null",
          [tx.ws.id, listId],
        );
        return { rows, list: list.rows[0]?.name ?? "this list", asOf: new Date().toISOString() };
      },
      { readOnly: true },
    );
  } catch {
    return { error: "Could not read the bills. Try again." };
  }
}
