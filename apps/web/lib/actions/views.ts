"use server";
// Bill view history (K-159, decision 0155): clear it, take one bill out of it, and the recent bills
// the search dialog shows before the reader types. Each checks the session itself and works inside
// inWorkspace, so a user only ever touches their own views (bill_views policies).
import { revalidatePath } from "next/cache";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { clearViews, recentBills } from "@/lib/data/views";
import { stageLabel } from "@/lib/stages";
import { plural } from "@/lib/format";
import { withReader } from "@/lib/data/searchReader";
import type { SearchItem } from "@/lib/search";
import type { Settled } from "@/lib/inPlace";
import { settle } from "./settle";
import { live } from "@/lib/live/notify";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Clear the reader's whole history in this workspace, or one bill of it with a billId field. */
export async function clearViewsAction(slug: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId(`/w/${slug}/history`);
  const raw = String(form.get("billId") ?? "");
  const billId = UUID.test(raw) ? raw : null;
  const identifier = String(form.get("identifier") ?? "").slice(0, 40);
  let done: string;
  let failed = false;
  try {
    const changes = live();
    const removed = await inWorkspace(userId, slug, changes.bind((tx) => clearViews(tx, billId)));
    await changes.send("history", [billId]);
    done = billId
      ? `Removed ${identifier || "the bill"} from your history`
      : removed > 0
        ? `Cleared your history (${plural(removed, "visit")})`
        : "Your history was already empty.";
  } catch (error) {
    done = error instanceof NotFound ? "That workspace is gone or you do not have access." : "Your history was not changed. Try again.";
    failed = true;
  }
  revalidatePath(`/w/${slug}`, "layout");
  const back = new URLSearchParams();
  for (const k of ["view", "show", "q"]) {
    const v = form.get(k)?.toString();
    if (v) back.set(k, v);
  }
  return settle(form, `/w/${slug}/history?${back.toString()}`, failed ? { error: done } : { done }, { landing: { done } });
}

/** The reader's recent bills in this workspace, shaped as search results. Empty on any failure. */
export async function recentBillsAction(slug: string): Promise<SearchItem[]> {
  try {
    const userId = await requireUserId(`/w/${slug}`);
    const rows = await inWorkspace(userId, slug, (tx) => recentBills(tx), { readOnly: true });
    const items = rows.map((r): SearchItem => ({
      kind: "bills",
      id: r.billId,
      href: `/w/${slug}/bills/${r.billId}`,
      number: r.identifier,
      title: r.title,
      context: [r.abbr.toUpperCase(), stageLabel(r.stage, r.abbr), r.newSince > 0 ? `${plural(r.newSince, "new action")} since you looked` : null]
        .filter(Boolean)
        .join(" · "),
    }));
    await withReader(userId, items);
    return items;
  } catch {
    return [];
  }
}
