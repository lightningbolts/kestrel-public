"use server";
// Server actions for workspace notes on bill text (K-194, decision 0282). Each runs behind
// middleware.ts (a session and a rate limit), looks up the user again, and does its work in
// inWorkspace (lib/db), where row-level security and the workspace filter both apply.
import { revalidatePath } from "next/cache";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { AnnotationError, addAnnotation, deleteAnnotation } from "@/lib/data/annotations";
import { live } from "@/lib/live/notify";

const UUID = /^[0-9a-f-]{36}$/i;

export type NoteFormState = { error?: string; body?: string; saved?: number };

function text(form: FormData, key: string): string {
  const v = form.get(key);
  return typeof v === "string" ? v : "";
}

function message(error: unknown): string {
  if (error instanceof NotFound) return "That item is gone or you do not have access.";
  if (error instanceof AnnotationError) return error.message;
  if (error instanceof Error && /row-level security|permission denied/i.test(error.message)) {
    return "Your role does not allow this change.";
  }
  return "Something went wrong. Try again.";
}

/** The printed position from the form's `page` and `line`, or null when either is missing. */
function position(form: FormData): [number, number] | null {
  const page = Number(text(form, "page"));
  const line = Number(text(form, "line"));
  return Number.isInteger(page) && Number.isInteger(line) && page > 0 && line > 0 && page < 32768 && line < 32768
    ? [page, line]
    : null;
}

export async function addAnnotationAction(
  slug: string,
  billId: string,
  _prev: NoteFormState | undefined,
  form: FormData,
): Promise<NoteFormState> {
  const userId = await requireUserId();
  const body = text(form, "body");
  const versionId = text(form, "versionId");
  try {
    if (!UUID.test(billId) || !UUID.test(versionId)) throw new NotFound();
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) =>
      addAnnotation(tx, billId, { versionId, at: position(form), quote: text(form, "quote") || null }, body)),
    );
    await changes.send("note", [billId]);
  } catch (error) {
    // The form keeps what was typed (design spec section 7).
    return { error: message(error), body };
  }
  revalidatePath(`/w/${slug}/bills/${billId}`);
  return { saved: Date.now() };
}

export async function deleteAnnotationAction(slug: string, billId: string, form: FormData): Promise<void> {
  const userId = await requireUserId();
  const id = text(form, "id");
  if (!UUID.test(id)) return;
  const changes = live();
  await inWorkspace(userId, slug, changes.bind((tx) => deleteAnnotation(tx, id)));
  await changes.send("note", [billId, id]);
  revalidatePath(`/w/${slug}/bills/${billId}`);
}
