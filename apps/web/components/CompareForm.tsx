"use client";
// The From and To menus of "What changed" (K-207). With scripts on, a choice compares at once: the
// page's router replaces the address in place, so the panel neither moves (no jump to #diff) nor
// adds a history entry (Back leaves the page, as the step links do, K-84). With scripts off it is a
// plain GET form to #diff, and its submit button shows (decision 0067).
import { useRouter } from "next/navigation";
import type { FormEvent, ReactNode } from "react";

/** The address a choice opens: the page's path with the form's values, and no #diff to jump to. */
export function compareUrl(action: string, entries: Iterable<[string, FormDataEntryValue]>): string {
  const query = new URLSearchParams();
  for (const [k, v] of entries) if (typeof v === "string" && v !== "") query.set(k, v);
  const qs = query.toString();
  return qs ? `${action}?${qs}` : action;
}

export function CompareForm({ action, children }: { action: string; children: ReactNode }) {
  const router = useRouter();
  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    router.replace(compareUrl(action, new FormData(e.currentTarget)), { scroll: false });
  };
  return (
    <form className="row mt-3" action={`${action}#diff`} method="get" onSubmit={onSubmit}>
      {children}
    </form>
  );
}
