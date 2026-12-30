"use server";
// Server actions for the alert bell (decision 0132). Each runs behind middleware.ts (a session
// and a rate limit) and looks up the user again; the data functions name the user, and
// row-level security keeps each user to their own deliveries.
import { currentUserId } from "@/lib/auth";
import { inboxWithUnread, markAllReadWithWorkspaces, markReadAndCount, markUnreadAndCount, type InboxItem } from "@/lib/data/inbox";
import { sendToSelf } from "@/lib/live/notify";

/** The panel's rows and the fresh unread count, read only when the panel opens. */
export async function loadInboxAction(): Promise<{ items: InboxItem[]; unread: number } | null> {
  const userId = await currentUserId();
  if (!userId) return null;
  return inboxWithUnread(userId);
}

export async function markReadAction(id: string): Promise<number | null> {
  const userId = await currentUserId();
  if (!userId) return null;
  const { unread, workspaceIds } = await markReadAndCount(userId, String(id));
  // The bell is the user's own, in every workspace: their other tabs drop the count too.
  await sendToSelf(userId, "inbox", workspaceIds);
  return unread;
}

export async function markUnreadAction(id: string): Promise<number | null> {
  const userId = await currentUserId();
  if (!userId) return null;
  const { unread, workspaceIds } = await markUnreadAndCount(userId, String(id));
  await sendToSelf(userId, "inbox", workspaceIds);
  return unread;
}

export async function markAllReadAction(): Promise<number | null> {
  const userId = await currentUserId();
  if (!userId) return null;
  const { unread, workspaceIds } = await markAllReadWithWorkspaces(userId);
  await sendToSelf(userId, "inbox", workspaceIds);
  return unread;
}
