"use server";
// Save one user's alert on a list or a tracked bill (K-87, decision 0128), from the alert settings
// screen or the workspace bill page. Runs behind middleware.ts (a session and a rate limit), looks
// up the user again, and does its work in inWorkspace, which writes the audit log.
import { revalidatePath } from "next/cache";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { billAlertSummary, isBillEventType, saveBillAlert, type AlertTargetKind } from "@/lib/data/billAlerts";
import { isFollowChannel } from "@/lib/followAlertKinds";
import { live } from "@/lib/live/notify";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type AlertResult = { ok: boolean; message: string };

export async function saveBillAlertAction(
  slug: string,
  kind: AlertTargetKind,
  id: string,
  form: FormData,
): Promise<AlertResult> {
  const userId = await requireUserId(`/w/${slug}/settings/alerts`);
  if ((kind !== "list" && kind !== "bill") || !UUID.test(id)) return { ok: false, message: "That is not a valid list or bill." };
  const setting = {
    on: form.get("on") === "on",
    types: form.getAll("event").filter(isBillEventType),
    channels: form.getAll("channel").filter(isFollowChannel),
  };
  try {
    const changes = live();
    const saved = await inWorkspace(userId, slug, changes.bind((tx) => saveBillAlert(tx, { kind, id }, setting)));
    await changes.send("alert", [id], "self");
    revalidatePath(`/w/${slug}`, "layout");
    const summary = billAlertSummary(saved);
    return { ok: true, message: summary === "off" ? "Alert turned off" : `Alert saved: ${summary}` };
  } catch (error) {
    if (error instanceof NotFound) return { ok: false, message: "That item is gone or you do not have access." };
    return { ok: false, message: error instanceof Error ? error.message : "Something went wrong." };
  }
}
