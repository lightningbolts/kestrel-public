// In-place form actions (K-435, decision 0493). A workspace form posts to a server action. With
// scripts on, ActionForm adds the IN_PLACE field and the action returns a Settled result instead
// of redirecting: the page stays where it is, the action's revalidatePath refreshes every panel
// that shows the change, and the result's words show as a toast or, on a refusal, in place. With
// scripts off the field is missing, and the action redirects back with ?done= or ?error= as before
// (decision 0067). Pure: no server or React imports, so both sides and the tests can use it.

/** The form field a scripted submit adds. Never set by the server-rendered markup. */
export const IN_PLACE = "_inplace";

/** What an action did: the toast words, or the refusal words. */
export type Outcome = { done: string; undo?: Undo } | { error: string };

/** What the toast's Undo button sends back for a list removal (K-929) or a bulk change (K-940): the workspace and the change's token. */
export type Undo = { slug: string; token: string; /** "bulk" for a bulk change of owner, position, or list (K-940), "list" to put an archived list back (K-949); a removal when absent. */ kind?: "bulk" | "list" };

/**
 * An in-place action's answer. `to` is set only when the change made a new item that the reader
 * goes on to (a new list, a new draft, a joined workspace): the client moves there without a reload.
 * `undo` is set only by a list removal: the toast then offers Undo.
 */
export type Settled = { ok: boolean; message: string; to?: string; undo?: Undo };

export function isInPlace(form: FormData | null | undefined): boolean {
  return form?.get(IN_PLACE) === "1";
}

export function settled(outcome: Outcome): Settled {
  if ("error" in outcome) return { ok: false, message: outcome.error };
  return outcome.undo ? { ok: true, message: outcome.done, undo: outcome.undo } : { ok: true, message: outcome.done };
}

/** `path` with ?done= or ?error= added, then `hash`: the no-script landing, as each action built it. */
export function withNote(path: string, outcome: Outcome, hash = ""): string {
  const note = "error" in outcome ? `error=${encodeURIComponent(outcome.error)}` : `done=${encodeURIComponent(outcome.done)}`;
  return `${path}${path.includes("?") ? (path.endsWith("?") ? "" : "&") : "?"}${note}${hash}`;
}

/** What the client needs from the page around a form: the toast and a navigation without reload. */
export type InPlaceHooks = { toast: (text: string, undo?: Undo) => void; go: (to: string) => void };

/**
 * Run one scripted submit: mark the form as in place, call the action, then show its words. An
 * action that throws (a network failure) counts as a refusal with the usual words, so the form's
 * optimistic state rolls back and the reader sees why.
 */
export async function submitInPlace(
  action: (form: FormData) => Promise<Settled | void>,
  form: FormData,
  hooks: InPlaceHooks,
): Promise<Settled | null> {
  form.set(IN_PLACE, "1");
  let result: Settled | void;
  try {
    result = await action(form);
  } catch (error) {
    // A redirect from the action (sign-in) is Next's to follow, not a refusal.
    if (error instanceof Error && /NEXT_REDIRECT|NEXT_NOT_FOUND/.test(String((error as { digest?: string }).digest ?? error.message))) {
      throw error;
    }
    return { ok: false, message: "Something went wrong. Try again." };
  }
  if (!result) return null;
  if (result.ok && result.message) {
    if (result.undo) hooks.toast(result.message, result.undo);
    else hooks.toast(result.message);
  }
  if (result.ok && result.to) hooks.go(result.to);
  return result;
}
