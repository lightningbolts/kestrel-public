"use server";
// Keep rulemakings on lists (K-944, decision 0845); Follow and its alert are in follow.ts. Plain forms that work without scripts: each action
// checks the session, does its work in inWorkspace (which writes the audit log), and lands back
// on its page with what happened.
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound, type WorkspaceTx } from "@/lib/db";
import { LimitReached } from "@/lib/data/limits";
import {
  addListRule,
  removeListRule,
  updateListRule,
} from "@/lib/data/ruleFollows";
import { followHref, parseTarget, type TargetRef } from "@/lib/follow/kinds";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SLUG = /^[a-z0-9-]{1,100}$/i;

function problem(error: unknown): string {
  if (error instanceof LimitReached) return error.message;
  if (error instanceof NotFound) return "That workspace is gone or you do not have access.";
  if (error instanceof Error && /row-level security|permission denied/i.test(error.message)) {
    return "Your role does not allow this change.";
  }
  return error instanceof Error ? error.message : "Something went wrong.";
}

/** Run one change as the signed-in user, then land on `back` with what happened. */
async function change(
  slug: string,
  back: string,
  work: (tx: WorkspaceTx) => Promise<string>,
): Promise<never> {
  const userId = await requireUserId(back);
  let done = "";
  let error = "";
  try {
    if (!SLUG.test(slug)) throw new NotFound("workspace");
    done = await inWorkspace(userId, slug, work);
    revalidatePath(`/w/${slug}`, "layout");
  } catch (caught) {
    error = problem(caught);
  }
  const to = new URL(back, "http://x");
  to.searchParams.delete("done");
  to.searchParams.delete("error");
  to.searchParams.set(error ? "error" : "done", error || done);
  redirect(`${to.pathname}${to.search}`);
}

function refOf(form: FormData): TargetRef {
  const ref = parseTarget(form.get("kind"), form.get("target"));
  if (!ref) redirect("/account");
  return ref;
}

export async function addListRuleAction(slug: string, form: FormData): Promise<void> {
  const ref = refOf(form);
  const listId = String(form.get("listId") ?? "");
  const back = form.get("from") === "list" && UUID.test(listId) ? `/w/${slug}/lists/${listId}` : followHref(ref.kind, ref.target);
  await change(slug, back, async (tx) => {
    if (!UUID.test(listId) || ref.kind !== "rulemaking") throw new Error("Choose a list.");
    return `Added ${(await addListRule(tx, listId, ref.target)).label}`;
  });
}

export async function updateListRuleAction(slug: string, listId: string, id: string, form: FormData): Promise<void> {
  if (!UUID.test(listId) || !UUID.test(id)) redirect(`/w/${encodeURIComponent(slug)}`);
  await change(slug, `/w/${slug}/lists/${listId}`, async (tx) => {
    const assignee = String(form.get("assignee") ?? "");
    await updateListRule(tx, id, {
      assigneeId: UUID.test(assignee) ? assignee : null,
      position: String(form.get("position") ?? ""),
      note: String(form.get("note") ?? ""),
    });
    return "Saved";
  });
}

export async function removeListRuleAction(slug: string, listId: string, id: string): Promise<void> {
  if (!UUID.test(listId) || !UUID.test(id)) redirect(`/w/${encodeURIComponent(slug)}`);
  await change(slug, `/w/${slug}/lists/${listId}`, async (tx) => {
    await removeListRule(tx, id);
    return "Removed from the list";
  });
}
