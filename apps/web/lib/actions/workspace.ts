"use server";
// Server actions for the workspace. Each one runs behind middleware.ts (a session and a rate
// limit), looks up the user again, and does its work in inWorkspace (lib/db).
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { folderReturn } from "@/lib/paging";
import { isInPlace, settled, withNote, type Outcome, type Settled } from "@/lib/inPlace";
import { openNew, settle } from "./settle";
import { requireSyncedUserId, requireUserId, verifiedAccount } from "@/lib/auth";
import { asUser, inWorkspace, NotFound } from "@/lib/db";
import { workspaceHome } from "@/lib/data/menu";
import { createWorkspace, SLUG, slugFromName, slugify, SlugTaken } from "@/lib/data/newWorkspace";
import { checkClientsAllowed, checkInviteLimit, checkListLimit, checkResendLimit, LimitReached } from "@/lib/data/limits";
import { DOMAIN_COPY, disableDomainJoining, enableDomainJoining, fill, joinByDomain, JoinRefused } from "@/lib/data/domains";
import {
  addBills,
  addBillsById,
  archiveList,
  cleanListName,
  createList,
  currentClientId,
  heldMessage,
  removeItem,
  renameList,
  restoreList,
  type BulkResult,
} from "@/lib/data/lists";
import {
  conflictMessage,
  itemFor,
  markReviewed,
  parseFields,
  positionStamp,
  setGrade,
  setPosition,
  type FieldError,
  type SetResult,
} from "@/lib/data/positions";
import { DEFAULT_GRADE, gradeLabel, gradePhrase, isGrade, type Grade } from "@kestrel/schema/positions";
import type { ConfirmAsk } from "@/components/ConfirmButton";
import {
  addClient,
  changeRole,
  invite,
  removeMember,
  resendInvitation,
  splitAddresses,
  revokeInvitation,
  type InviteResult,
} from "@/lib/data/members";
import { live, type Live, type Scope } from "@/lib/live/notify";
import { MAX_IDS, type NoticeKind } from "@/lib/live/notice";
import {
  assignItems,
  BulkRefused,
  bulkRemovalImpact,
  bulkRemovalLine,
  byClient,
  chunks,
  copyItems,
  listItemsFor,
  markItemsSeen,
  removeBulk,
  setBulkPosition,
} from "@/lib/data/bills";
import { filterParams, parseFilters } from "@/lib/folderView";
import { removedLine, restoredLine } from "@/lib/removal";
import { restoreRemoval } from "@/lib/data/undo";
import { restoreBulkChange } from "@/lib/data/undoBulk";
import { isUuid } from "@/lib/data/lobbyingLabels";
import { COPY as TOPIC_COPY } from "@/lib/topics/copy";
import { bulkUndoneLine } from "@/lib/bulkUndo";

function text(form: FormData, key: string): string {
  const v = form.get(key);
  return typeof v === "string" ? v.trim() : "";
}

function message(error: unknown): string {
  if (error instanceof NotFound) return "That item is gone or you do not have access.";
  if (error instanceof Error && /row-level security|permission denied/i.test(error.message)) {
    return "Your role does not allow this change.";
  }
  return error instanceof Error ? error.message : "Something went wrong.";
}

export async function createWorkspaceAction(
  _prev: { error?: string } | undefined,
  form: FormData,
): Promise<{ error?: string }> {
  const userId = await requireUserId();
  const name = text(form, "name");
  const typed = text(form, "slug");
  const slug = typed ? slugify(typed) : slugFromName(name);
  if (!name) return { error: "Enter a name for the workspace." };
  if (!SLUG.test(slug)) return { error: "The web address may use letters, numbers, and dashes." };
  try {
    await asUser(userId, (_db, client) => createWorkspace(client, slug, name));
  } catch (error) {
    if (error instanceof SlugTaken) return { error: error.message };
    return { error: message(error) };
  }
  redirect(`/w/${slug}`);
}

export async function acceptFromMenuAction(form: FormData): Promise<void> {
  // The invitation is matched to the email, so refresh it from Click first.
  const userId = await requireSyncedUserId();
  const id = text(form, "id");
  const joined = await asUser(userId, async (_db, client) => {
    const ws = await client.query<{ id: string }>("select app.accept_invitation_by_id($1) as id", [id]);
    const row = await client.query<{ slug: string; plan: string }>("select slug, plan from app.workspaces where id = $1", [
      ws.rows[0]!.id,
    ]);
    return { ...row.rows[0]!, id: ws.rows[0]!.id };
  });
  // The workspace's members see the new member on their pages.
  await live().at(joined.id, userId).send("member");
  // A Team or Firm workspace opens on its dashboard (decision 0315).
  redirect(workspaceHome(joined.slug, joined.plan));
}

const SET_ERRORS: Record<Exclude<SetResult, "saved" | "unchanged" | "conflict">, string> = {
  missing: "That bill is no longer on any list.",
  bad_client: "Choose the workspace or one of its current clients.",
  bad_draft: "Link a draft on this bill, or leave the draft empty.",
};

/**
 * The answer of the table's inline menu: `grade` is the grade another member set first, and
 * `stamp` the position's stamp now ("" for none), which the menu sends with its next change.
 */
export type GradeResult = { ok: boolean; error?: string; conflict?: boolean; grade?: Grade; stamp?: string };

/**
 * The table's inline menu: the grade only (K-88, decision 0141). `expectedUpdatedAt` is the stamp
 * of the position the row showed, "" for none (K-912, decision 0813). A nonconditional grade also
 * clears the condition and draft link, so any change another member saved since, to any field,
 * refuses it and nothing is written. Left out, the grade is set as before.
 */
export async function setPositionAction(
  slug: string,
  itemId: string,
  position: string,
  expectedUpdatedAt?: string,
): Promise<GradeResult> {
  const userId = await requireUserId();
  if (!isGrade(position)) return { ok: false, error: "Choose a position." };
  if (expectedUpdatedAt !== undefined && typeof expectedUpdatedAt !== "string") {
    return { ok: false, error: "Reload the page and choose again." };
  }
  try {
    const changes = live();
    const res = await inWorkspace(userId, slug, changes.bind(async (tx) => {
      if (!tx.ws.canEdit) throw new Error("Viewers cannot change positions.");
      const r = await setGrade(tx, itemId, position, expectedUpdatedAt);
      const item = await itemFor(tx, itemId);
      return { r, stamp: item ? await positionStamp(tx, item.billId, item.clientId) : null };
    }));
    const stamp = res.stamp ?? { setAt: null, setByName: null, grade: DEFAULT_GRADE };
    if (res.r === "conflict") {
      // The row reads the other member's position again; the reader's choice was not written.
      revalidatePath(`/w/${slug}`, "layout");
      return {
        ok: false,
        conflict: true,
        grade: stamp.grade,
        stamp: stamp.setAt ?? "",
        error: conflictMessage(stamp, `choose ${gradeLabel(position)} again to replace it`),
      };
    }
    await changes.send("position", [itemId]);
    revalidatePath(`/w/${slug}`, "layout");
    return res.r === "saved" || res.r === "unchanged"
      ? { ok: true, stamp: stamp.setAt ?? "" }
      : { ok: false, error: SET_ERRORS[res.r] };
  } catch (error) {
    return { ok: false, error: message(error) };
  }
}

/**
 * What the form sent comes back on a refusal, so the editor keeps their text and can shorten it
 * (decision 0143); `field` names the field the message is about.
 */
export type PositionFormState = {
  ok: boolean;
  message: string;
  /** Another member saved first (K-912): nothing was written. */
  conflict?: boolean;
  /**
   * The position's stamp after this answer ("" for none): the new one after a save, or the other
   * member's after a conflict, which the open form sends with its next save (K-912).
   */
  stamp?: string;
  field?: FieldError["field"];
  values?: Record<string, string>;
} | null;

const FORM_FIELDS = ["clientId", "grade", "reason", "condition", "draftId", "tags", "notes"] as const;

/**
 * The bill page's position form: who the position is for (the workspace, or a client, in the
 * form's clientId), grade, reason, condition, draft, tags, and notes.
 */
export async function savePositionAction(
  slug: string,
  billId: string,
  _prev: PositionFormState,
  form: FormData,
): Promise<PositionFormState> {
  const userId = await requireUserId();
  const values = Object.fromEntries(FORM_FIELDS.map((k) => [k, String(form.get(k) ?? "")]));
  const clientId = values.clientId || null;
  if (clientId && !/^[0-9a-f-]{36}$/i.test(clientId)) return { ok: false, message: SET_ERRORS.bad_client, values };
  const parsed = parseFields({ ...values, grade: values.grade });
  if ("error" in parsed) return { ok: false, message: parsed.error.message, field: parsed.error.field, values };
  const fields = parsed.fields;
  // The stamp of the position the form was opened on (K-912); "" when there was none. A form
  // without the field (the assistant's, which reads and writes in one step) skips the check.
  const sent = form.get("expectedUpdatedAt");
  const expected = typeof sent === "string" ? sent : undefined;
  try {
    const changes = live();
    const res = await inWorkspace(userId, slug, changes.bind(async (tx) => {
      if (!tx.ws.canEdit) throw new Error("Viewers cannot change positions.");
      const r = await setPosition(tx, billId, clientId, fields, expected);
      return { r, stamp: await positionStamp(tx, billId, clientId) };
    }));
    revalidatePath(`/w/${slug}`, "layout");
    // The open form keeps the stamp it was opened on until a save or a refusal answers with the
    // current one (K-912): saving again after a refusal replaces the change the reader was told of.
    const stamp = res.stamp.setAt ?? "";
    if (res.r === "conflict") {
      return { ok: false, conflict: true, message: conflictMessage(res.stamp, "save again to replace it"), values, stamp };
    }
    await changes.send("position", [billId], { client: clientId });
    if (res.r === "saved") return { ok: true, message: `Position set to ${gradePhrase(fields.grade)}`, stamp };
    if (res.r === "unchanged") return { ok: true, message: "No change to the position", stamp };
    return { ok: false, message: SET_ERRORS[res.r], values };
  } catch (error) {
    return { ok: false, message: message(error), values };
  }
}

/**
 * Clears the review flag after a new version: the grade stays as it was (decision 0141). The form
 * sends the stamp of the position it showed (K-912): a position another member changed since is
 * left flagged, with their name, so nobody signs off on a change they have not read. Without a
 * form (a direct call), it marks the position as before and a refusal throws.
 */
export async function markReviewedAction(
  slug: string,
  billId: string,
  clientId: string | null,
  form?: FormData,
): Promise<Settled | void> {
  const userId = await requireUserId();
  const sent = form?.get("expectedUpdatedAt");
  const expected = typeof sent === "string" ? sent : undefined;
  const version = form?.get("seenVersionId");
  const seen = typeof version === "string" ? version : undefined;
  let outcome: Outcome = { done: "Position marked reviewed" };
  let changed = false;
  const changes = live();
  try {
    const res = await inWorkspace(userId, slug, changes.bind(async (tx) => {
      if (!tx.ws.canEdit) throw new Error("Viewers cannot change positions.");
      // A form that names no version shows nothing to sign off (K-932): a page from before a deploy.
      const r = form && seen === undefined ? "new_version" : await markReviewed(tx, billId, clientId, expected, seen);
      return { r, stamp: r === "conflict" ? await positionStamp(tx, billId, clientId) : null };
    }));
    if (res.r === "conflict") {
      // K-949: the message stays on screen until dismissed, so a scripted form is not revalidated
      // away; it offers only Reload, since the other member's save already moved the position on.
      outcome = { error: conflictMessage(res.stamp!) };
    } else if (res.r === "new_version") {
      outcome = { error: "A newer version of this bill arrived. Reload to read it, then mark it reviewed." };
    } else if (res.r === false) outcome = { error: "This position was removed. Reload to see the change." };
    else {
      changed = true;
      await changes.send("position", [billId], { client: clientId });
    }
  } catch (error) {
    if (!form) throw error;
    outcome = { error: message(error) };
  }
  // A refusal left the position as it was; the form keeps its message until dismissed (K-949).
  if (changed || !form) revalidatePath(`/w/${slug}`, "layout");
  if (!form) return;
  return settle(form, `/w/${slug}/bills/${billId}`, outcome);
}

/**
 * `view` is the list view the editor was on (its table page, view, chamber, sort, density, and
 * zoom), so the redirect returns to the same view rather than the list's default (K-198).
 */
export async function removeItemAction(
  slug: string,
  listId: string,
  view: Record<string, string | undefined>,
  form: FormData,
): Promise<Settled> {
  const userId = await requireUserId();
  const itemId = text(form, "itemId");
  // What the confirm told the reader the removal deletes (K-912): the count it read as it opened,
  // or without scripts the count the row showed. Only that exact count goes ahead.
  const dropPositions = text(form, "dropPositions");
  // The removal's rows carry this token, and the toast's Undo sends it back (K-929, decision 0829).
  const token = crypto.randomUUID();
  let note: Outcome = { done: removedLine(1), undo: { slug, token } };
  try {
    const changes = live();
    const removed = await inWorkspace(userId, slug, changes.bind(async (tx) => {
      if (!tx.ws.canEdit) throw new Error("Viewers cannot change lists.");
      const r = await removeItem(tx, itemId, { dropPositions, undo: token });
      if (r === false) note = { done: "That bill was already off the list" };
      else if (r !== true) note = { error: heldMessage(r.held.identifier, r.held.positions) };
      return r === true;
    }));
    if (removed) await changes.send("track", [listId, itemId]);
  } catch (error) {
    // A refusal stays on the page until the next submit (K-324).
    note = { error: message(error) };
  }
  revalidatePath(`/w/${slug}`, "layout");
  // The same allowlist as the folder's Mark all seen (lib/paging.ts), so no field but the view's.
  if (isInPlace(form)) return settled(note);
  // The list's filters come back with the note (K-916), each checked again (lib/folderView.ts).
  // No script, so no Undo: the note's words alone.
  const words: Record<string, string> = "error" in note ? { error: note.error } : { done: note.done };
  redirect(folderReturn(slug, `/w/${slug}/lists/${listId}`, view, { ...filterParams(parseFilters(view)), ...words }));
}

/**
 * The list's address after a no-script form: its view, page, and menus (folderReturn's allowlist)
 * and its filters (K-916), each checked again here, then the note.
 */
function listReturn(
  slug: string,
  listId: string,
  view: Record<string, string | undefined>,
  note: Outcome,
  extra: Record<string, string> = {},
): string {
  const n: Record<string, string> = "error" in note ? { error: note.error } : { done: note.done };
  return folderReturn(slug, `/w/${slug}/lists/${listId}`, view, { ...filterParams(parseFilters(view)), ...extra, ...n });
}

/** A notice per run of at most MAX_IDS ids, each run led by `lead` (the list) when given. */
async function sendChunked(changes: Live, kind: NoticeKind, ids: readonly string[], scope: Scope, lead?: string): Promise<void> {
  const size = lead ? MAX_IDS - 1 : MAX_IDS;
  for (const run of chunks(ids, size)) await changes.send(kind, lead ? [lead, ...run] : run, scope);
}

/** A notice to each audience that can read the items: members, or members and one client's guests. */
type Notice = { kind: NoticeKind; ids: string[]; scope: Scope; lead?: string };

const BULK_OPS = ["assign", "position", "copy", "seen", "remove", "remove-confirmed"] as const;
type BulkOp = (typeof BULK_OPS)[number];

const count = (n: number, one: string, many: string) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;

/**
 * The list table's bulk bar (K-916, plan T4, decision 0817): Assign owner, Set position, Add to
 * list, Mark selected as seen, and Remove from list, for the ticked items of this one list. Every
 * id, the role, the owner, the holder, the destination list, and the Free plan's limit are checked
 * inside one transaction, and any refusal writes nothing. After the commit, one notice goes to each
 * audience that can read what changed, in runs of at most MAX_IDS ids.
 *
 * Remove asks first. With scripts the bar reads the count of positions it deletes and sends it
 * with "remove-confirmed"; without scripts "remove" lands on the list's own confirm step
 * (?remove=), which names the bills and the count and sends "remove-confirmed" on a ticked box.
 */
export async function bulkListAction(
  slug: string,
  listId: string,
  view: Record<string, string | undefined>,
  form: FormData,
): Promise<Settled> {
  const userId = await requireUserId();
  const op = String(form.get("op") ?? "") as BulkOp;
  const ids = form.getAll("itemId");
  if (!(BULK_OPS as readonly string[]).includes(op)) return finish({ error: "Choose an action." });
  if (ids.length === 0) return finish({ error: "Select at least one bill." });
  if (op === "remove") {
    // The no-script first step: nothing is removed until the confirm step sends its count.
    if (isInPlace(form)) return finish({ error: "Confirm the removal first." });
    const picked = ids.filter((v): v is string => typeof v === "string").slice(0, 100);
    redirect(folderReturn(slug, `/w/${slug}/lists/${listId}`, view, { ...filterParams(parseFilters(view)), remove: picked.join(".") }));
  }
  const notices: Notice[] = [];
  let outcome: Outcome;
  try {
    const changes = live();
    outcome = await inWorkspace(userId, slug, changes.bind(async (tx) => {
      if (!tx.ws.canEdit) throw new BulkRefused("Viewers cannot change lists.");
      const items = await listItemsFor(tx, listId, ids);
      const perClient = [...byClient(items)];
      if (op === "assign") {
        const who = text(form, "assignee");
        if (!who) throw new BulkRefused("Choose who owns the selected bills.");
        const assignee = who === "none" ? null : who === "me" ? tx.ws.userId : who;
        const token = crypto.randomUUID();
        const n = await assignItems(tx, items, assignee, token);
        if (n > 0) for (const [client, group] of perClient) notices.push({ kind: "track", ids: group.map((i) => i.itemId), scope: { client } });
        if (n === 0) return { done: "No change to the owners" };
        return {
          done: assignee ? `Owner set on ${count(n, "bill", "bills")}` : `Owner cleared on ${count(n, "bill", "bills")}`,
          undo: { slug, token, kind: "bulk" },
        };
      }
      if (op === "position") {
        const grade = text(form, "grade");
        if (!isGrade(grade)) throw new BulkRefused("Choose a position.");
        // When the workspace has clients, the editor names the holder: the workspace or a client.
        const held = text(form, "holder");
        const hasClients = (
          await tx.client.query("select 1 from app.clients where workspace_id = $1 and archived_at is null limit 1", [tx.ws.id])
        ).rows.length > 0;
        if (hasClients && !held) throw new BulkRefused("Choose who holds the position: the workspace or one client.");
        const holder = held && held !== "workspace" ? held : null;
        const token = crypto.randomUUID();
        const r = await setBulkPosition(tx, items, holder, grade, token);
        notices.push({ kind: "position", ids: [...new Set(items.map((i) => i.billId))], scope: { client: holder } });
        if (r.saved === 0) return { done: "No change to the positions" };
        return { done: `Position set to ${gradePhrase(grade)} on ${count(r.saved, "bill", "bills")}`, undo: { slug, token, kind: "bulk" } };
      }
      if (op === "copy") {
        const dest = text(form, "toList");
        if (!dest) throw new BulkRefused("Choose a list to add the bills to.");
        if (dest === listId) throw new BulkRefused("The bills are already on this list. Choose another list.");
        const token = crypto.randomUUID();
        const r = await copyItems(tx, items, dest, token);
        if (r.added.length) notices.push({ kind: "track", ids: r.added, scope: { client: r.clientId }, lead: dest });
        if (r.added.length === 0) return { done: "Every selected bill was already on that list" };
        const already = r.already ? `; ${count(r.already, "was", "were")} already there` : "";
        return { done: `${count(r.added.length, "bill", "bills")} added to the list${already}`, undo: { slug, token, kind: "bulk" } };
      }
      if (op === "seen") {
        const bills = await markItemsSeen(tx, items);
        notices.push({ kind: "seen", ids: bills, scope: "self" });
        return { done: `Marked ${count(bills.length, "bill", "bills")} as seen` };
      }
      // remove-confirmed: only the exact count the reader was shown goes ahead (K-912).
      const token = crypto.randomUUID();
      const n = await removeBulk(tx, items, text(form, "dropPositions"), token);
      for (const [client, group] of perClient) {
        notices.push({ kind: "track", ids: group.map((i) => i.itemId), scope: { client }, lead: listId });
      }
      return { done: removedLine(n), undo: { slug, token } };
    }));
    for (const n of notices) await sendChunked(changes, n.kind, n.ids, n.scope, n.lead);
  } catch (error) {
    outcome = { error: error instanceof BulkRefused ? error.message : message(error) };
  }
  revalidatePath(`/w/${slug}`, "layout");
  return finish(outcome);

  function finish(note: Outcome): Settled {
    if (isInPlace(form)) return settled(note);
    redirect(listReturn(slug, listId, view, note));
  }
}

/**
 * What removing the ticked items deletes, read as bills are ticked, before the bar's confirm opens (K-916, K-1076): the words for
 * bills on their last list, and the count "remove-confirmed" must send. Reads only; the action
 * counts again under its locks.
 */
export async function bulkRemovalImpactAction(slug: string, listId: string, itemIds: string[]): Promise<ConfirmAsk> {
  const userId = await requireUserId();
  if (!Array.isArray(itemIds)) return {};
  try {
    const impact = await inWorkspace(
      userId,
      slug,
      async (tx) => (tx.ws.canEdit ? bulkRemovalImpact(tx, await listItemsFor(tx, listId, itemIds, false)) : null),
      { readOnly: true },
    );
    if (!impact) return {};
    return { detail: bulkRemovalLine(impact), fields: { dropPositions: String(impact.positions) } };
  } catch (error) {
    return error instanceof BulkRefused ? { detail: error.message } : {};
  }
}

/**
 * The Undo button of a list removal's toast (K-929, decision 0829). It sends only the removal's
 * token. What comes back is read from the audit rows that removal wrote (lib/data/undo.ts), so a
 * forged call restores nothing the caller did not themselves remove in the last 10 minutes.
 */
export async function undoRemovalAction(slug: string, token: string): Promise<Settled> {
  const userId = await requireUserId();
  try {
    const changes = live();
    const r = await inWorkspace(userId, slug, changes.bind(async (tx) => restoreRemoval(tx, String(token))));
    if (!r.ok) return settled({ error: r.message });
    if (r.again) return settled({ done: "Already restored." });
    for (const [client, group] of byClient(r.items)) {
      await sendChunked(changes, "track", group.map((i) => i.id), { client }, r.listId);
    }
    revalidatePath(`/w/${slug}`, "layout");
    return settled({ done: restoredLine(r.items.length, r.skipped) });
  } catch (error) {
    return settled({ error: message(error) });
  }
}

/**
 * The Undo button of a bulk change's toast (K-940, decision 0841): owner, position, or Add to list.
 * Like undoRemovalAction it sends only the change's token and restores from the audit rows that
 * change wrote (lib/data/undoBulk.ts). A bill someone else changed since is left alone and counted.
 */
export async function undoBulkAction(slug: string, token: string): Promise<Settled> {
  const userId = await requireUserId();
  try {
    const changes = live();
    const r = await inWorkspace(userId, slug, changes.bind(async (tx) => restoreBulkChange(tx, String(token))));
    if (!r.ok) return settled({ error: r.message });
    if (r.again) return settled({ done: "Already undone." });
    if (r.kind === "position") {
      for (const [client, group] of byHolder(r.positions)) await sendChunked(changes, "position", group, { client });
    } else {
      await sendChunked(changes, "track", r.itemIds, { client: null });
    }
    revalidatePath(`/w/${slug}`, "layout");
    return settled({ done: bulkUndoneLine(r.kind, r.undone, r.skipped) });
  } catch (error) {
    return settled({ error: message(error) });
  }
}

function byHolder(rows: { billId: string; clientId: string | null }[]): Map<string | null, string[]> {
  const out = new Map<string | null, string[]>();
  for (const r of rows) out.set(r.clientId, [...(out.get(r.clientId) ?? []), r.billId]);
  return out;
}

export async function addBillsAction(
  slug: string,
  listId: string,
  _prev: (BulkResult & { error?: string }) | undefined,
  form: FormData,
): Promise<BulkResult & { error?: string }> {
  const userId = await requireUserId();
  try {
    const changes = live();
    const { clientId, ...result } = await inWorkspace(userId, slug, changes.bind(async (tx) => {
      if (!tx.ws.canEdit) throw new Error("Viewers cannot add bills.");
      return addBills(tx, listId, text(form, "jurisdiction"), text(form, "bills"));
    }));
    if (result.added.length) await changes.send("track", [listId], { client: clientId });
    revalidatePath(`/w/${slug}`, "layout");
    return result;
  } catch (error) {
    return { added: [], already: [], unresolved: [], overLimit: [], error: message(error) };
  }
}

/**
 * Adds the ticked bills from the topic comparison page's state panel to one list (K-951). The boxes
 * hold bill ids, since the panel lists every session and one number names a bill in each. The plan's
 * bill limit, roles, audit, and the toast's Undo are the paste's own.
 */
export async function addTopicBillsAction(slug: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId();
  const listId = text(form, "listId");
  const ids = form
    .getAll("bill")
    .filter((v): v is string => typeof v === "string" && isUuid(v))
    .slice(0, 25);
  if (ids.length === 0) return settled({ error: "Select at least one bill." });
  if (!isUuid(listId)) return settled({ error: TOPIC_COPY.ws_add_no_list });
  try {
    const changes = live();
    const token = crypto.randomUUID();
    const r = await inWorkspace(userId, slug, changes.bind(async (tx) => {
      if (!tx.ws.canEdit) throw new Error("Viewers cannot add bills.");
      return addBillsById(tx, listId, ids, token);
    }));
    if (r.added.length) await changes.send("track", [listId], { client: r.clientId });
    revalidatePath(`/w/${slug}`, "layout");
    const over = r.overLimit.length > 0
      ? `Not added, because the Free plan tracks up to 25 bills: ${r.overLimit.join(", ")}.`
      : null;
    if (r.added.length === 0) {
      if (over) return settled({ error: over });
      if (r.already.length > 0) return settled({ done: "Every selected bill was already on that list" });
      return settled({ error: TOPIC_COPY.ws_add_gone });
    }
    const already = r.already.length > 0 ? `; ${r.already.length === 1 ? "1 was" : `${r.already.length} were`} already there` : "";
    return settled({
      done: `${r.added.length === 1 ? "1 bill" : `${r.added.length} bills`} added to the list${already}${over ? `. ${over}` : ""}`,
      undo: { slug, token, kind: "bulk" },
    });
  } catch (error) {
    return settled({ error: message(error) });
  }
}

export async function createListAction(slug: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId();
  const raw = text(form, "name");
  // A refusal comes back as ?error=, shown in a FormAlert that stays on the page (K-333); in place,
  // under the form (decision 0493).
  const refuse = (error: string) => settle(form, `/w/${slug}`, { error });
  let name: string;
  try {
    name = cleanListName(raw);
  } catch (error) {
    return refuse(message(error));
  }
  // "List for" sends "" for the workspace or a client's id (K-387, decision 0456).
  const asked = text(form, "clientId");
  let id: string | null;
  let listClient: string | null = null;
  try {
    const changes = live();
    id = await inWorkspace(userId, slug, changes.bind(async (tx) => {
      if (!tx.ws.canEdit) throw new Error("Viewers cannot make lists.");
      // Only this workspace's current clients, checked here and not left to row-level security.
      const clientId = asked ? await currentClientId(tx, asked) : null;
      if (asked && !clientId) return null;
      listClient = clientId;
      // The Free plan has one list (technical spec section 11; decision 0046).
      await checkListLimit(tx);
      return createList(tx, name, clientId);
    }));
    if (id) await changes.send("list", [id], { client: listClient });
  } catch (error) {
    if (!(error instanceof LimitReached)) throw error;
    return refuse(error.message);
  }
  if (!id) return refuse("Choose a client from the list");
  revalidatePath(`/w/${slug}`, "layout");
  // The new list opens, as before; in place it is a client navigation, and the tree already has it.
  return openNew(form, `/w/${slug}/lists/${id}`);
}

/** Rename a list from its own page (K-949). Editors only; a refusal stays on screen. */
export async function renameListAction(slug: string, listId: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let outcome: Outcome = { done: "Renamed the list" };
  try {
    const changes = live();
    const r = await inWorkspace(userId, slug, changes.bind((tx) => renameList(tx, listId, text(form, "name"))));
    if (!r) outcome = { error: "That list is gone or you do not have access." };
    else {
      await changes.send("list", [listId], { client: r.clientId });
      outcome = { done: r.changed ? `Renamed the list to ${r.name}` : "No change to the list name" };
    }
  } catch (error) {
    outcome = { error: message(error) };
  }
  revalidatePath(`/w/${slug}`, "layout");
  return settle(form, `/w/${slug}/lists/${listId}`, outcome);
}

/**
 * Archive a list from its own page (K-949): asks nothing, changes no bills or positions, and
 * shows an Undo that puts it back. Editors only; in place, the page moves to the workspace home.
 */
export async function archiveListAction(slug: string, listId: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let outcome: Outcome = { done: "Archived the list" };
  let moved = false;
  try {
    const changes = live();
    const r = await inWorkspace(userId, slug, changes.bind((tx) => archiveList(tx, listId)));
    if (!r) outcome = { error: "That list is gone, archived, or you do not have access." };
    else {
      await changes.send("list", [listId], { client: r.clientId });
      moved = true;
      outcome = {
        done: `Archived the list ${r.name}`,
        undo: { slug, token: listId, kind: "list" },
      };
    }
  } catch (error) {
    outcome = { error: message(error) };
  }
  revalidatePath(`/w/${slug}`, "layout");
  if (isInPlace(form)) {
    const done = settled(outcome);
    return moved ? { ...done, to: `/w/${slug}` } : done;
  }
  redirect(moved ? withNote(`/w/${slug}`, outcome) : withNote(`/w/${slug}/lists/${listId}`, outcome));
}

/**
 * Put an archived list back (K-949), from the workspace's archived lists or the archive toast's
 * Undo. A Free plan at its one open list is refused with the same LimitReached message the New
 * list form gets, which shows the same Advocate card. Editors only.
 */
export async function restoreListAction(slug: string, listId: string, form?: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let outcome: Outcome = { done: "Put the list back" };
  try {
    const changes = live();
    const r = await inWorkspace(userId, slug, changes.bind((tx) => restoreList(tx, listId)));
    if (!r) outcome = { error: "That list is gone or you do not have access." };
    else {
      await changes.send("list", [listId], { client: r.clientId });
      outcome = { done: `Put back the list ${r.name}` };
    }
  } catch (error) {
    outcome = { error: message(error) };
  }
  revalidatePath(`/w/${slug}`, "layout");
  if (!form) return settled(outcome);
  return settle(form, `/w/${slug}`, outcome);
}

export async function inviteAction(
  slug: string,
  _prev: (InviteResult & { error?: string }) | undefined,
  form: FormData,
): Promise<InviteResult & { error?: string }> {
  const userId = await requireUserId();
  try {
    const changes = live();
    const result = await inWorkspace(userId, slug, changes.bind(async (tx) => {
      const addresses = text(form, "addresses");
      // The plan's seats and features (spec section 11) come first, as with the list limit.
      await checkInviteLimit(tx, text(form, "role"), splitAddresses(addresses).length);
      return invite(tx, {
        addresses,
        role: text(form, "role"),
        clientId: text(form, "clientId") || null,
        note: text(form, "note") || null,
      });
    }));
    await changes.send("member");
    revalidatePath(`/w/${slug}/settings`);
    return result;
  } catch (error) {
    return { sent: [], failed: [], error: message(error) };
  }
}

async function settingsAction(
  slug: string,
  form: FormData,
  done: string,
  fn: (tx: Parameters<Parameters<typeof inWorkspace>[2]>[0]) => Promise<void>,
  kind: "member" | "client" = "member",
): Promise<Settled> {
  const userId = await requireUserId();
  // A refusal comes back as ?error=, which stays on the page until the next submit (K-324).
  let outcome: Outcome = { done };
  try {
    const changes = live();
    await inWorkspace(userId, slug, changes.bind(fn));
    await changes.send(kind);
  } catch (error) {
    outcome = { error: message(error) };
  }
  revalidatePath(`/w/${slug}`, "layout");
  return settle(form, `/w/${slug}/settings`, outcome);
}

export async function resendAction(slug: string, form: FormData) {
  return settingsAction(slug, form, "Invitation sent again", async (tx) => {
    // An expired invitation holds no seat, so resending it needs one free (decision 0123).
    await checkResendLimit(tx, text(form, "id"));
    await resendInvitation(tx, text(form, "id"));
  });
}

export async function revokeAction(slug: string, form: FormData) {
  return settingsAction(slug, form, "Invitation revoked", (tx) => revokeInvitation(tx, text(form, "id")));
}

export async function changeRoleAction(slug: string, form: FormData) {
  return settingsAction(slug, form, "Role changed", (tx) => changeRole(tx, text(form, "userId"), text(form, "role")));
}

export async function removeMemberAction(slug: string, form: FormData) {
  return settingsAction(slug, form, "Member removed", (tx) => removeMember(tx, text(form, "userId")));
}

export async function addClientAction(slug: string, form: FormData) {
  return settingsAction(slug, form, "Client added", async (tx) => {
    checkClientsAllowed(tx);
    await addClient(tx, text(form, "name"));
  }, "client");
}

/**
 * Turn domain joining on or off (decision 0129). Owners and admins only; the domain is always the
 * one of the admin's own verified email, read from Click's Auth server, never from the form.
 */
export async function domainJoinAction(slug: string, form: FormData): Promise<Settled> {
  const account = await verifiedAccount();
  if (!account) redirect(`/sign-in?redirect_url=${encodeURIComponent(`/w/${slug}/settings`)}`);
  const on = form.get("on") === "on";
  let outcome: Outcome;
  try {
    const changes = live();
    const note = await inWorkspace(account.userId, slug, changes.bind(async (tx) => {
      if (!on) {
        await disableDomainJoining(tx);
        return DOMAIN_COPY.disabled;
      }
      const domain = await enableDomainJoining(tx, account.verifiedEmail);
      return fill(DOMAIN_COPY.enabled, { domain });
    }));
    await changes.send("settings");
    outcome = { done: note };
  } catch (error) {
    outcome = { error: message(error) };
  }
  revalidatePath(`/w/${slug}`, "layout");
  return settle(form, `/w/${slug}/settings`, outcome);
}

/** Join a workspace as a viewer by verified email domain, from the workspace picker. */
export async function joinByDomainAction(form: FormData): Promise<never> {
  const account = await verifiedAccount();
  if (!account) redirect(`/sign-in?redirect_url=${encodeURIComponent("/w")}`);
  let slug: string;
  try {
    slug = await joinByDomain(account.userId, text(form, "id"), account.verifiedEmail);
  } catch (error) {
    if (!(error instanceof JoinRefused)) throw error;
    redirect(`/w?error=${encodeURIComponent(error.message)}`);
  }
  // The workspace's members see the new member: its id comes from the membership just made.
  const changes = live();
  await inWorkspace(account.userId, slug, changes.bind(async () => undefined), { readOnly: true }).catch(() => undefined);
  await changes.send("member");
  revalidatePath("/w", "layout");
  redirect(`/w/${slug}`);
}
