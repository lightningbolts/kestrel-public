// Everything the bill page shows, or null when this reader may not see the bill.
import type { WorkspaceTx } from "@/lib/db";
import { billActions, billDetail, billItems, billVoteCounts, chambersFor, stageChanges } from "@/lib/data/bills";
import { billSummaries, billVersions, pickPair, versionDiff } from "@/lib/data/versions";
import { canDraft, draftableVersions, draftClients, listDrafts } from "@/lib/data/drafts";
import { billPositions } from "@/lib/data/positions";
import { enactmentForBill } from "@/lib/data/enactment";
import { workspaceHolder } from "@/lib/workspace-slots/server";

export async function billPage(
  tx: WorkspaceTx,
  billId: string,
  compare: { from?: string | null; to?: string | null } = {},
) {
  const items = await billItems(tx, billId);
  // A client guest reads only their client's bills (spec section 6).
  if (tx.ws.role === "guest" && items.length === 0) return null;
  const bill = await billDetail(tx, billId);
  if (!bill) return null;
  // One connection runs one query at a time, so these run in turn.
  const actions = await billActions(tx, billId);
  const stages = await stageChanges(tx, billId);
  const chambers = await chambersFor(tx, bill.jurisdictionId);
  // Counts only: each roll call links to the vote page's member list (K-411, decision 0469).
  const votes = await billVoteCounts(tx, billId);
  const versions = await billVersions(tx, billId);
  const pair = pickPair(versions, compare.from, compare.to);
  const diff = pair ? await versionDiff(tx, billId, pair[0].id, pair[1].id) : null;
  const summaries = await billSummaries(tx, billId);
  const drafts = await listDrafts(tx, billId);
  // Every holder's full position on the bill, for the editor (K-88, decision 0143). Row-level
  // security hides a position held for another client from a guest. A draft link reaches the
  // browser only when this reader can read that draft (listDrafts), so a guest never gets the id
  // of a draft that was not shared with them.
  const readable = new Set(drafts.map((d) => d.id));
  const positions = (await billPositions(tx, billId)).map((p) =>
    p.draftId && !readable.has(p.draftId) ? { ...p, draftId: null } : p,
  );
  // Who an editor can add a position for: the workspace itself or any current client, less the
  // holders that already have one on this bill. Only on a tracked bill.
  const clients = canDraft(tx.ws) || tx.ws.canEdit ? await draftClients(tx) : [];
  const held = new Set(positions.filter((p) => p.setAt).map((p) => p.clientId ?? ""));
  const newHolders =
    tx.ws.canEdit && items.length
      ? [{ id: "", name: workspaceHolder(tx.ws.name) }, ...clients.map((c) => ({ id: c.id, name: c.name }))].filter((h) => !held.has(h.id))
      : [];
  const drafting = canDraft(tx.ws) ? { versions: await draftableVersions(tx, billId), clients } : null;
  // After enactment (B7) is an Advocate feature: the Free plan reads only whether there is one.
  const enactment = await enactmentForBill(tx, billId);
  return {
    ws: tx.ws,
    bill,
    items,
    actions,
    stages,
    chambers,
    votes,
    versions,
    pair,
    diff,
    summaries,
    drafts,
    drafting,
    positions,
    newHolders,
    enactment: enactment && tx.ws.plan !== "public" ? enactment : null,
    enactmentLocked: enactment !== null && tx.ws.plan === "public",
  };
}
