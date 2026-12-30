"use server";
// Server actions for the lobbying activity log (K-63, spec section 18 B2). Each one runs behind
// middleware.ts (a session and a rate limit), looks up the user again, and does its work in
// inWorkspace (lib/db), where row-level security and the workspace filter both apply.
import { revalidatePath } from "next/cache";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { addEntry, carryForward, LobbyError, parseAmount, removeEntry } from "@/lib/data/lobbying";
import { markFiled, unmarkFiled } from "@/lib/data/lobbyFirm";
import { isExpenseKind, periodOf, shiftPeriod } from "@/lib/lobbying/l2";
import { todayHere } from "@/lib/lobbying/page";
import { live } from "@/lib/live/notify";

const UUID = /^[0-9a-f-]{36}$/i;

function text(form: FormData, key: string): string {
  const v = form.get(key);
  return typeof v === "string" ? v.trim() : "";
}

function message(error: unknown): string {
  if (error instanceof NotFound) return "That item is gone or you do not have access.";
  if (error instanceof LobbyError) return error.message;
  if (error instanceof Error && /row-level security|permission denied/i.test(error.message)) {
    return "Your role does not allow this change.";
  }
  return "Something went wrong. Try again.";
}

export type EntryState = { ok?: boolean; error?: string; at?: number } | undefined;

export async function addEntryAction(slug: string, _prev: EntryState, form: FormData): Promise<EntryState> {
  const userId = await requireUserId();
  try {
    const lobbyistId = text(form, "lobbyistId");
    const client = text(form, "clientId");
    const kind = text(form, "expenseKind");
    if (!UUID.test(lobbyistId)) throw new LobbyError("Pick a lobbyist from the list.");
    if (client && client !== "own" && !UUID.test(client)) throw new LobbyError("Pick a client from the list.");
    if (kind && !isExpenseKind(kind)) throw new LobbyError("Pick an expense type from the list.");
    const amount = parseAmount(text(form, "amount"));
    if (Number.isNaN(amount)) throw new LobbyError("Enter the amount in dollars, such as 184.50.");
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) =>
      addEntry(tx, {
        activityOn: text(form, "activityOn"),
        lobbyistId,
        clientId: client && client !== "own" ? client : null,
        contact: text(form, "contact"),
        bill: text(form, "bill"),
        jurisdictionId: text(form, "jurisdiction"),
        subject: text(form, "subject"),
        expenseKind: kind && isExpenseKind(kind) ? kind : null,
        amountCents: amount,
        description: text(form, "description"),
        place: text(form, "place"),
        attendees: text(form, "attendees"),
      })),
    );
    await changes.send("lobbying", [lobbyistId]);
  } catch (error) {
    return { error: message(error) };
  }
  revalidatePath(`/w/${slug}/lobbying`);
  return { ok: true, at: Date.now() };
}

export async function removeEntryAction(slug: string, id: string): Promise<void> {
  const userId = await requireUserId();
  if (!UUID.test(id)) return;
  try {
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) => removeEntry(tx, id)));
    await changes.send("lobbying", [id]);
  } catch (error) {
    if (!(error instanceof LobbyError) && !(error instanceof NotFound)) throw error;
  }
  revalidatePath(`/w/${slug}/lobbying`);
}

export type CarryState = { added?: number; error?: string; at?: number } | undefined;

/** Copy last month's compensation and personal expenses into this month (K-241). */
export async function carryForwardAction(
  slug: string,
  periodKey: string,
  lobbyistId: string,
  _prev: CarryState,
): Promise<CarryState> {
  const userId = await requireUserId();
  const period = periodOf(periodKey);
  if (!period || !UUID.test(lobbyistId)) return { error: "Pick a month and a lobbyist." };
  let added = 0;
  try {
    const changes = live();
    added = await inWorkspace(userId, slug, changes.bind((tx) => carryForward(tx, period, shiftPeriod(period, -1), lobbyistId)));
    await changes.send("lobbying", [lobbyistId]);
  } catch (error) {
    return { error: message(error) };
  }
  revalidatePath(`/w/${slug}/lobbying`);
  return { added, at: Date.now() };
}

export type FiledState = { ok?: boolean; error?: string; at?: number } | undefined;

/** Record that a lobbyist's L-2 for a month was filed, and on which day (K-243). */
export async function markFiledAction(
  slug: string,
  periodKey: string,
  lobbyistId: string,
  _prev: FiledState,
  form: FormData,
): Promise<FiledState> {
  const userId = await requireUserId();
  const period = periodOf(periodKey);
  if (!period || !UUID.test(lobbyistId)) return { error: "Pick a month and a lobbyist." };
  try {
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) => markFiled(tx, period, lobbyistId, text(form, "filedOn"), todayHere())));
    await changes.send("lobbying", [lobbyistId]);
  } catch (error) {
    return { error: message(error) };
  }
  revalidatePath(`/w/${slug}/lobbying`);
  revalidatePath(`/w/${slug}/lobbying/firm`);
  return { ok: true, at: Date.now() };
}

/** Clear a "filed" mark (K-243). */
export async function unmarkFiledAction(slug: string, periodKey: string, lobbyistId: string): Promise<void> {
  const userId = await requireUserId();
  const period = periodOf(periodKey);
  if (!period || !UUID.test(lobbyistId)) return;
  try {
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) => unmarkFiled(tx, period, lobbyistId)));
    await changes.send("lobbying", [lobbyistId]);
  } catch (error) {
    if (!(error instanceof LobbyError) && !(error instanceof NotFound)) throw error;
  }
  revalidatePath(`/w/${slug}/lobbying`);
  revalidatePath(`/w/${slug}/lobbying/firm`);
}
