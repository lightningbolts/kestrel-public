"use server";
// Server actions for amendment drafts (spec section 16). Each one runs behind middleware.ts (a
// session and a rate limit), looks up the user again, and does its work in inWorkspace (lib/db),
// where row-level security and the workspace filter both apply.
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import {
  addComment,
  createDraft,
  DraftError,
  isDraftStatus,
  rebaseDraft,
  saveSection,
  setDetails,
  setStatus,
  STATUS_LABELS,
  type SaveResult,
} from "@/lib/data/drafts";
import type { Settled } from "@/lib/inPlace";
import { settle } from "./settle";
import { live } from "@/lib/live/notify";

const UUID = /^[0-9a-f-]{36}$/i;

function text(form: FormData, key: string): string {
  const v = form.get(key);
  return typeof v === "string" ? v.trim() : "";
}

function message(error: unknown): string {
  if (error instanceof NotFound) return "That item is gone or you do not have access.";
  if (error instanceof DraftError) return error.message;
  if (error instanceof Error && /row-level security|permission denied/i.test(error.message)) {
    return "Your role does not allow this change.";
  }
  return "Something went wrong. Try again.";
}

/**
 * Back to the draft page: a success as ?done= (a toast), a refusal as ?error=, which the page shows
 * in a FormAlert that stays until the next submit (K-333, decision 0397). In place, the same words
 * as a toast or under the form, and the page stays where it is (decision 0493).
 */
function back(
  slug: string,
  draftId: string,
  form: FormData,
  result: { done: string } | { error: string },
  hash = "",
): Settled {
  return settle(form, `/w/${slug}/drafts/${draftId}`, result, { hash });
}

function checkId(id: string): void {
  if (!UUID.test(id)) throw new DraftError("That draft is gone or you do not have access.");
}

export async function createDraftAction(
  slug: string,
  billId: string,
  _prev: { error?: string } | undefined,
  form: FormData,
): Promise<{ error?: string }> {
  const userId = await requireUserId();
  const versionId = text(form, "versionId");
  const clientId = text(form, "clientId");
  let id: string;
  try {
    if (!UUID.test(versionId)) throw new DraftError("Pick the version to amend.");
    if (clientId && !UUID.test(clientId)) throw new DraftError("Pick a client from the list.");
    const changes = live();
    id = await inWorkspace(userId, slug, changes.bind(async (tx) => {
      const own = await tx.client.query("select 1 from core.bill_versions where id = $1 and bill_id = $2", [
        versionId,
        billId,
      ]);
      if (own.rowCount === 0) throw new DraftError("Pick the version to amend.");
      return createDraft(tx, { versionId, title: text(form, "title"), clientId: clientId || null });
    }));
    await changes.send("draft", [id], { client: clientId || null });
  } catch (error) {
    return { error: message(error) };
  }
  revalidatePath(`/w/${slug}`, "layout");
  redirect(`/w/${slug}/drafts/${id}`);
}

export async function saveSectionAction(
  slug: string,
  draftId: string,
  sectionId: string,
  body: string,
  known: string,
): Promise<SaveResult | { ok: false; error: string }> {
  const userId = await requireUserId();
  try {
    checkId(draftId);
    checkId(sectionId);
    if (body.length > 200_000) throw new DraftError("That section is too long to save.");
    const changes = live();
    const saved = await inWorkspace(userId, slug, changes.bind((tx) => saveSection(tx, draftId, sectionId, body, known)));
    // A refused save (someone else saved first) changed nothing.
    if (saved.ok) await changes.send("draft", [draftId]);
    return saved;
  } catch (error) {
    return { ok: false, error: message(error) };
  }
}

export async function setStatusAction(
  slug: string,
  draftId: string,
  status: string,
): Promise<{ ok: boolean; error?: string; label?: string; status?: string }> {
  const userId = await requireUserId();
  try {
    checkId(draftId);
    if (!isDraftStatus(status)) throw new DraftError("Pick a status from the list.");
    // The status as stored, read back, so the menu never shows a status the server did not keep.
    const changes = live();
    const saved = await inWorkspace(userId, slug, changes.bind((tx) => setStatus(tx, draftId, status)));
    await changes.send("draft", [draftId]);
    revalidatePath(`/w/${slug}/drafts/${draftId}`);
    return { ok: true, label: STATUS_LABELS[saved], status: saved };
  } catch (error) {
    return { ok: false, error: message(error) };
  }
}

export async function saveDetailsAction(
  slug: string,
  draftId: string,
  input: { title?: string; effect?: string; clientId?: string | null },
): Promise<{ ok: boolean; error?: string }> {
  const userId = await requireUserId();
  try {
    checkId(draftId);
    if (input.clientId && !UUID.test(input.clientId)) throw new DraftError("Pick a client from the list.");
    if ((input.effect?.length ?? 0) > 20_000) throw new DraftError("The effect statement is too long.");
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) => setDetails(tx, draftId, input)));
    await changes.send("draft", [draftId]);
    revalidatePath(`/w/${slug}/drafts/${draftId}`);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: message(error) };
  }
}

export async function saveEffectAction(
  slug: string,
  draftId: string,
  effect: string,
): Promise<{ ok: boolean; error?: string }> {
  return saveDetailsAction(slug, draftId, { effect });
}

export async function saveTitleAction(slug: string, draftId: string, form: FormData): Promise<Settled> {
  const result = await saveDetailsAction(slug, draftId, { title: text(form, "title") });
  return back(slug, draftId, form, result.ok ? { done: "Title saved" } : { error: result.error ?? "Something went wrong. Try again." });
}

export async function saveClientAction(slug: string, draftId: string, form: FormData): Promise<Settled> {
  const clientId = text(form, "clientId");
  const result = await saveDetailsAction(slug, draftId, { clientId: clientId || null });
  revalidatePath(`/w/${slug}`, "layout");
  return back(slug, draftId, form, result.ok ? { done: "Client saved" } : { error: result.error ?? "Something went wrong. Try again." });
}

export async function addCommentAction(slug: string, draftId: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let result: { done: string } | { error: string } = { done: "Comment added" };
  try {
    checkId(draftId);
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) => addComment(tx, draftId, text(form, "body"))));
    await changes.send("draft", [draftId]);
  } catch (error) {
    result = { error: message(error) };
  }
  revalidatePath(`/w/${slug}/drafts/${draftId}`);
  // A refusal shows at the top of the page, so it lands there rather than at the comments.
  return back(slug, draftId, form, result, "error" in result ? "" : "#comments");
}

export async function rebaseAction(slug: string, draftId: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let result: { done: string } | { error: string };
  try {
    checkId(draftId);
    const to = text(form, "versionId");
    checkId(to);
    const changes = live();
    const r = await inWorkspace(userId, slug, changes.bind((tx) => rebaseDraft(tx, draftId, to)));
    await changes.send("draft", [draftId]);
    const done =
      r.unresolved.length === 0
        ? `Moved to the new version, ${r.applied} ${r.applied === 1 ? "change" : "changes"} carried over`
        : `Moved to the new version; ${r.unresolved.length} ${r.unresolved.length === 1 ? "change needs" : "changes need"} a person (see comments)`;
    result = { done };
  } catch (error) {
    result = { error: message(error) };
  }
  revalidatePath(`/w/${slug}`, "layout");
  return back(slug, draftId, form, result);
}
