"use server";
// Server actions for saved views (K-940, decision 0841). Each runs behind middleware.ts (a session
// and a rate limit), looks the user up again, and works in inWorkspace, where row-level security
// and the workspace filter both apply. With scripts the answer is a toast; without, a redirect
// back to the list with ?done= or ?error=.
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { changeView, deleteView, saveView, ViewRefused } from "@/lib/data/savedViews";
import { isInPlace, settled, withNote, type Outcome, type Settled } from "@/lib/inPlace";
import type { SavedViewScope } from "@kestrel/schema/app";

const text = (form: FormData, key: string) => {
  const v = form.get(key);
  return typeof v === "string" ? v : "";
};

function message(error: unknown): string {
  if (error instanceof ViewRefused) return error.message;
  if (error instanceof NotFound) return "That workspace is gone or you do not have access.";
  return "Something went wrong. Try again.";
}

function finish(form: FormData, back: string, note: Outcome): Settled {
  if (isInPlace(form)) return settled(note);
  redirect(withNote(back, note));
}

/** Names the filters of the page the form was drawn on. `fields` is that page's own address. */
export async function saveViewAction(
  slug: string,
  scope: SavedViewScope,
  listId: string | null,
  back: string,
  fields: Record<string, string>,
  form: FormData,
): Promise<Settled> {
  const userId = await requireUserId();
  let note: Outcome;
  try {
    const shared = text(form, "shared") === "1";
    const v = await inWorkspace(userId, slug, (tx) =>
      saveView(tx, { scope, listId, name: text(form, "name"), fields, shared }),
    );
    revalidatePath(`/w/${slug}`, "layout");
    note = { done: shared ? `Saved the view "${v.name}" and shared it with the workspace` : `Saved the view "${v.name}"` };
  } catch (error) {
    note = { error: message(error) };
  }
  return finish(form, back, note);
}

/** The Save and Delete buttons of one view (`op`). */
export async function changeViewAction(slug: string, id: string, back: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId();
  const op = text(form, "op");
  let note: Outcome;
  try {
    const ok = await inWorkspace(userId, slug, (tx) =>
      op === "delete"
        ? deleteView(tx, id)
        : changeView(tx, id, { name: text(form, "name"), shared: text(form, "shared") === "1" }),
    );
    revalidatePath(`/w/${slug}`, "layout");
    note = ok
      ? { done: op === "delete" ? "Deleted the saved view" : "Saved the changes to the view" }
      : { error: "That view is gone, or only its maker can change it." };
  } catch (error) {
    note = { error: message(error) };
  }
  return finish(form, back, note);
}
