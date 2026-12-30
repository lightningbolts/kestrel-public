"use client";
// A workspace form whose action runs in place (K-435, decision 0493). Before the page hydrates, and
// for a reader without scripts, it is a plain form that posts to the server action, which
// redirects back with ?done= or ?error= (decision 0067). Once hydrated, a submit calls the action
// with the IN_PLACE field instead: the address, scroll, and focus stay; the action's
// revalidatePath refreshes every panel that shows the change (the folder tree counts, the list,
// the bell); the action's words show as a toast, or under the form on a refusal, where they stay
// until the next submit (decision 0397). `remove` hides the row around the form while the action
// runs, and shows it again on a refusal. SubmitButton and ConfirmButton work inside it unchanged.
// The router through its context, not useRouter, so a form rendered outside the app router (a
// server markup test) still renders; there is always a router in the app itself.
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { useContext, useLayoutEffect, useOptimistic, useRef, useState, useSyncExternalStore, type ComponentProps } from "react";
import { submitInPlace, type Settled, type Undo } from "@/lib/inPlace";
import { RowLeave } from "./GrowList";
import { showToast } from "./Toast";

const noop = () => () => {};

/** False on the server and while hydrating, true after: the no-script form until then. */
export function useScripted(): boolean {
  return useSyncExternalStore(noop, () => true, () => false);
}

export type FormAction = (form: FormData) => Promise<Settled | void>;

/**
 * A toast, and for a list removal (K-929, decision 0829) an Undo button. The button sends only the
 * removal's token; the server restores from what the removal recorded. A refusal (the ten minutes
 * passed, the list was archived) shows in a new toast; a failed call leaves this one for a retry.
 */
export function toastWithUndo(text: string, undo?: Undo): void {
  if (!undo) return showToast(text);
  showToast(text, {
    action: {
      label: "Undo",
      onAction: async () => {
        // The one action this toast needs, read only when it is needed.
        const actions = await import("@/lib/actions/workspace");
        const result =
          undo.kind === "bulk"
            ? await actions.undoBulkAction(undo.slug, undo.token)
            : undo.kind === "list"
              ? await actions.restoreListAction(undo.slug, undo.token)
              : await actions.undoRemovalAction(undo.slug, undo.token);
        showToast(result.message);
      },
    },
  });
}

export function ActionForm({
  action,
  remove = false,
  onSettled,
  children,
  ...form
}: Omit<ComponentProps<"form">, "action"> & {
  action: FormAction;
  /** Hide the table row or list item around the form while the action runs (a removal). */
  remove?: boolean;
  /** Called with the action's answer, for a form that also keeps its own state. */
  onSettled?: (result: Settled) => void;
}) {
  const scripted = useScripted();
  const router = useContext(AppRouterContext);
  const [refusal, setRefusal] = useState<{ n: number; text: string; typed: [string, string][] } | null>(null);
  const [gone, setGone] = useOptimistic(false);
  // In a GrowList the row folds away instead, and grows back on a refusal (K-1051).
  const leaveRow = useContext(RowLeave);
  const ref = useRef<HTMLFormElement>(null);

  // React clears a form after its action; on a refusal, put back what the reader typed. It can
  // reset the fields after the refusal renders, so restore after the frame too (K-949).
  useLayoutEffect(() => {
    if (!refusal || !ref.current) return;
    const form = ref.current;
    const restore = () => {
      for (const [name, value] of refusal.typed) {
        const el = form.elements.namedItem(name);
        if (el instanceof HTMLTextAreaElement || (el instanceof HTMLInputElement && /^(text|email|search|url|number|date)$/.test(el.type))) {
          // Make the typed value the field's default too, so React's own form.reset() after
          // the action lands on it rather than clearing it (K-949).
          if (el.defaultValue !== value) el.defaultValue = value;
          if (el.value !== value) el.value = value;
        }
      }
    };
    restore();
    const frame = typeof requestAnimationFrame === "function" ? requestAnimationFrame(restore) : null;
    const timer = setTimeout(restore, 0);
    return () => {
      if (frame !== null) cancelAnimationFrame(frame);
      clearTimeout(timer);
    };
  }, [refusal]);

  async function run(data: FormData) {
    if (remove && leaveRow) leaveRow();
    else if (remove) setGone(true);
    const typed = [...data.entries()].filter((e): e is [string, string] => typeof e[1] === "string");
    const result = await submitInPlace(action, data, { toast: toastWithUndo, go: (to) => router?.push(to) });
    setRefusal((r) => (result && !result.ok ? { n: (r?.n ?? 0) + 1, text: result.message, typed } : null));
    if (result) onSettled?.(result);
  }

  // The no-script post needs the server action itself, which React renders as a real form post.
  const post = action as unknown as (form: FormData) => Promise<void>;
  return (
    <form {...form} ref={ref} action={scripted ? run : post} data-gone={gone ? "" : undefined}>
      {children}
      {refusal ? (
        <p className="error" role="alert" data-form-error="">
          {refusal.text}
        </p>
      ) : null}
    </form>
  );
}
