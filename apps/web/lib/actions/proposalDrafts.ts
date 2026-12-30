"use server";
// The assistant's Confirm needs a new draft's id without the drafting page's redirect, so it can
// open the draft after every card row has run. This calls the page's own createDraftAction and turns
// its redirect into the id; the rows, audit entry, live notice, and revalidation stay the action's
// own (K-740).
import { createDraftAction } from "./drafts";

/** The redirect a server action throws, as its target. */
function redirectTarget(error: unknown): string | null {
  const digest = (error as { digest?: string })?.digest;
  if (typeof digest !== "string" || !digest.startsWith("NEXT_REDIRECT;")) return null;
  return digest.split(";")[2] ?? null;
}

export async function createDraftForCardAction(
  slug: string,
  billId: string,
  form: FormData,
): Promise<{ error?: string; id?: string }> {
  try {
    return await createDraftAction(slug, billId, undefined, form);
  } catch (error) {
    const id = redirectTarget(error)?.match(/\/drafts\/([0-9a-f-]{36})$/i)?.[1];
    if (id) return { id };
    throw error;
  }
}
