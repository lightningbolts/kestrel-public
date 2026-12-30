"use server";
// Track this bill, follow a legislator, and Mark all as seen (decision 0040). The first two are
// posted from public pages, where middleware.ts applies only the IP rate limit, so each action
// checks the session itself (requireUserId sends a signed-out user to sign-in and back) and does
// its work in inWorkspace, which writes the audit log.
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { menuNames, trackBill, untrackBill, LimitReached, type MenuNames } from "@/lib/data/track";
import { removalDetail, RemovalHeldError } from "@/lib/data/lists";
import { alertSummary, isFollowChannel, isFollowEvent, saveFollowAlert } from "@/lib/data/followAlerts";
import { inPersonalWorkspace, trackOnOnlyList } from "@/lib/data/personal";
import { markSeen } from "@/lib/data/seen";
import { SEEN_KINDS, type SeenKind } from "@kestrel/schema/app";
import { folderReturn, RETURN_KEYS } from "@/lib/paging";
import { isInPlace, settled, type Settled } from "@/lib/inPlace";
import { setFollowAction } from "./follow";
import { failure, safeBack } from "./refusal";
import { settle } from "./settle";
import { live } from "@/lib/live/notify";
import { freeLimitPlan } from "@/lib/billing/plans";
import { billingFor } from "@/lib/data/billing";
import type { UpgradeViewer } from "@/components/UpgradePrompt";

export type TrackResult = {
  ok: boolean;
  message: string;
  /** The menu key the item has now, when the click made the workspace or the list (decision 0046). */
  key?: string;
  /** After a follow: where the follower's alert lives, and what it covers. */
  alert?: { slug: string; summary: string };
  /**
   * An untrack held back because it would delete positions the reader was not told of (K-912):
   * the count to confirm, and the words that say so. Sending the count again removes the bill.
   */
  held?: { positions: number; detail: string };
  /** After a refusal at a Free-plan list or bill limit: whose offer to show (K-913, decision 0814). */
  upgrade?: { slug: string; viewer: UpgradeViewer };
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * A track refusal, with the Advocate offer when it names a Free-plan limit. The refused work rolled
 * back, so the reader's role, and for an owner the billing row (one row), is read afresh; an
 * unreadable one leaves the offer's plain link to Plan and billing.
 */
async function trackFailure(userId: string, slug: string, error: unknown): Promise<TrackResult> {
  const result = failure(error);
  if (!(error instanceof LimitReached) || !freeLimitPlan(error.message)) return result;
  const viewer = await inWorkspace(userId, slug, async (tx) => ({
    owner: tx.ws.role === "owner",
    billing: tx.ws.role === "owner" ? await billingFor(tx) : null,
  })).catch(() => null);
  return { ...result, upgrade: { slug, viewer } };
}

/**
 * The names for a public page's Track or Follow menu, asked for when its reader opens it (K-919,
 * decision 0820): the signed-in user's own workspaces and lists, and nothing from the request.
 */
export async function menuNamesAction(back: string): Promise<MenuNames> {
  return menuNames(await requireUserId(safeBack(back)));
}

export async function trackBillAction(
  slug: string,
  listId: string,
  billId: string,
  back: string,
): Promise<TrackResult> {
  const userId = await requireUserId(safeBack(back));
  if (!UUID.test(listId) || !UUID.test(billId)) return { ok: false, message: "Choose a list." };
  try {
    const changes = live();
    const identifier = await inWorkspace(userId, slug, changes.bind((tx) => trackBill(tx, listId, billId)));
    await changes.send("track", [listId, billId]);
    revalidatePath(`/w/${slug}`, "layout");
    return { ok: true, message: `Tracking ${identifier}` };
  } catch (error) {
    return trackFailure(userId, slug, error);
  }
}

/**
 * Take a bill off a list from Track this bill or the assistant's Undo. Like the table's Remove
 * (K-912, decision 0813), it always checks what the removal deletes: `dropPositions` is the count
 * the reader confirmed, none at first. When the list is the bill's last and the bill has positions,
 * nothing is removed until the reader confirms that exact count, which comes back in `held`.
 */
export async function untrackBillAction(
  slug: string,
  listId: string,
  billId: string,
  back: string,
  dropPositions = "",
): Promise<TrackResult> {
  const userId = await requireUserId(safeBack(back));
  if (!UUID.test(listId) || !UUID.test(billId)) return { ok: false, message: "Choose a list." };
  const told = typeof dropPositions === "string" && /^\d{1,9}$/.test(dropPositions) ? dropPositions : "";
  try {
    const changes = live();
    const identifier = await inWorkspace(
      userId,
      slug,
      changes.bind((tx) => untrackBill(tx, listId, billId, { dropPositions: told })),
    );
    await changes.send("track", [listId, billId]);
    revalidatePath(`/w/${slug}`, "layout");
    return { ok: true, message: `Stopped tracking ${identifier}` };
  } catch (error) {
    if (error instanceof RemovalHeldError) {
      const detail = removalDetail(error.held) ?? "";
      return {
        ok: false,
        message: `Nothing was removed. ${detail}`.trim(),
        held: { positions: error.held.positions, detail },
      };
    }
    return failure(error);
  }
}

/**
 * Track with no list to pick (decision 0046): `slug` null makes the user's personal workspace
 * when they have none; either way the bill goes on the workspace's only list, or on a new
 * Watchlist when it has none.
 */
export async function trackFirstAction(slug: string | null, billId: string, back: string): Promise<TrackResult> {
  const userId = await requireUserId(safeBack(back));
  if (!UUID.test(billId)) return { ok: false, message: "That bill is not in Kestrel." };
  const changes = live();
  const work = changes.bind((tx: WorkspaceTx) => trackOnOnlyList(tx, billId));
  try {
    const done = slug === null ? await inPersonalWorkspace(userId, work) : await inWorkspace(userId, slug, work);
    await changes.send("track", [done.listId, billId]);
    revalidatePath(`/w/${done.slug}`, "layout");
    return { ok: true, message: `Tracking ${done.identifier}`, key: `${done.slug}/${done.listId}` };
  } catch (error) {
    // With no workspace yet (slug null) the new one is empty, so no limit can refuse.
    return slug === null ? failure(error) : trackFailure(userId, slug, error);
  }
}

/** Save one user's alert on a followed legislator, from the person page or settings. */
export async function saveFollowAlertAction(slug: string, personId: string, form: FormData): Promise<TrackResult> {
  const back = String(form.get("back") ?? "");
  const userId = await requireUserId(safeBack(back));
  if (!UUID.test(personId)) return { ok: false, message: "That legislator is not in Kestrel." };
  const setting = {
    on: form.get("on") === "on",
    events: form.getAll("event").filter(isFollowEvent),
    channels: form.getAll("channel").filter(isFollowChannel),
  };
  try {
    const changes = live();
    const saved = await inWorkspace(userId, slug, changes.bind((tx) => saveFollowAlert(tx, personId, setting)));
    // A follow alert is the user's own: only their other tabs hear of it.
    await changes.send("follow", [personId], "self");
    revalidatePath(`/w/${slug}`, "layout");
    const summary = alertSummary(saved);
    return {
      ok: true,
      message: summary === "off" ? "Alert turned off" : `Alert saved: ${summary}`,
      alert: { slug, summary },
    };
  } catch (error) {
    return failure(error);
  }
}

/** Unfollow from the Followed legislators folder: in place, or back to it with a toast (decision 0493). */
export async function unfollowFormAction(slug: string, form: FormData): Promise<Settled> {
  const result = await setFollowAction(slug, "person", String(form.get("personId") ?? ""), false, `/w/${slug}/people`);
  revalidatePath(`/w/${slug}`, "layout");
  // The folder has always shown a refusal in the toast too, so the no-script landing keeps ?done=.
  const outcome = result.ok ? { done: result.message } : { error: result.message };
  return settle(form, `/w/${slug}/people`, outcome, { landing: { done: result.message } });
}

/** Mark all as seen for a folder: All tracked bills, a list, a client, or Followed legislators. */
export async function markSeenAction(slug: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId(`/w/${slug}`);
  const kind = String(form.get("kind") ?? "") as SeenKind;
  const targetId = String(form.get("targetId") ?? "");
  const back = String(form.get("back") ?? "");
  const home = `/w/${slug}`;
  let done = "Marked all as seen";
  let failed = false;
  if (!(SEEN_KINDS as readonly string[]).includes(kind) || kind === "bill" || !UUID.test(targetId)) {
    done = "Nothing to mark.";
  } else {
    try {
      const changes = live();
      await inWorkspace(
        userId,
        slug,
        changes.bind(async (tx) => {
          // A workspace or people mark names the workspace itself.
          const target = kind === "workspace" || kind === "people" ? tx.ws.id : targetId;
          await markSeen(tx, kind, target);
        }),
      );
      // Seen marks are the user's own.
      await changes.send("seen", [targetId], "self");
    } catch (error) {
      done = failure(error).message;
      failed = true;
    }
  }
  revalidatePath(home, "layout");
  // Back to the same folder, in the same view and on the same page (validated in folderReturn).
  const fields = Object.fromEntries(RETURN_KEYS.map((k) => [k, form.get(k)?.toString()]));
  // In place, the refusal shows under the button; without scripts it lands in the toast, as before.
  if (isInPlace(form)) return settled(failed ? { error: done } : { done });
  redirect(folderReturn(slug, back, fields, { done }));
}
