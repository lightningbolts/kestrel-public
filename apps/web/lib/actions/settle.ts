// The end of a form action (K-435, decision 0493): in place, return the outcome so the page stays
// put; without scripts, redirect to the same page with ?done= or ?error=, as before. Not a server
// action file: the actions import it.
import { redirect } from "next/navigation";
import { isInPlace, settled, withNote, type Outcome, type Settled } from "@/lib/inPlace";

/**
 * `landing` is the note the no-script redirect carries when it differs from the in-place outcome:
 * a few pages have always shown a refusal in the ?done= toast, and keep doing so without scripts.
 */
export function settle(
  form: FormData | null | undefined,
  path: string,
  outcome: Outcome,
  opts: { hash?: string; landing?: Outcome } = {},
): Settled {
  if (isInPlace(form)) return settled(outcome);
  redirect(withNote(path, opts.landing ?? outcome, opts.hash));
}

/** A change that made a new item: in place, the client opens it without a reload; else redirect. */
export function openNew(form: FormData | null | undefined, to: string): Settled {
  if (isInPlace(form)) return { ok: true, message: "", to };
  redirect(to);
}
