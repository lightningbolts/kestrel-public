"use server";
// The Acknowledge button on /w/[ws]/conflicts (K-62; spec section 18, B1). Runs behind
// middleware.ts (a session and a rate limit); owners and admins only, checked again in the data
// layer, and each acknowledgment appends one app.audit_log row.
import { revalidatePath } from "next/cache";
import { requireUserId } from "@/lib/auth";
import { inWorkspace } from "@/lib/db";
import { acknowledgeConflict, type AckResult } from "@/lib/data/conflicts";
import type { Settled } from "@/lib/inPlace";
import { settle } from "./settle";
import { live } from "@/lib/live/notify";

const DONE: Record<AckResult, string> = {
  acknowledged: "Conflict acknowledged",
  already: "That conflict was already acknowledged",
  gone: "That conflict no longer stands: a position changed",
  not_admin: "Only owners and admins can acknowledge a conflict",
};

export async function acknowledgeConflictAction(slug: string, page: number, form: FormData): Promise<Settled> {
  const userId = await requireUserId();
  const key = form.get("key");
  const changes = live();
  const result =
    typeof key === "string" && key ? await inWorkspace(userId, slug, changes.bind((tx) => acknowledgeConflict(tx, key))) : "gone";
  if (result === "acknowledged") await changes.send("conflict");
  revalidatePath(`/w/${slug}`, "layout");
  const onPage = Number.isInteger(page) && page > 1 ? `?page=${page}` : "";
  // In place, only "acknowledged" is a success; the no-script landing shows every answer in the toast.
  const words = { done: DONE[result] };
  return settle(form, `/w/${slug}/conflicts${onPage}`, result === "acknowledged" ? words : { error: DONE[result] }, { landing: words });
}
