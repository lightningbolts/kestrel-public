"use client";
// Mounted once in the root layout (K-964, decision 0863): Kestrel's own line for every field the
// browser refuses, and its own tooltip for every `title`, each through a few delegated listeners, so
// a page adds nothing for them. Without scripts the browser's own bubble and tooltip stay.
//
// Two parts listen from the start, because the browser acts at once: the field errors (the browser
// draws its bubble unless the first `invalid` is answered) and lib/titleAside (the browser draws its
// tooltip unless the title is set aside as the mouse arrives). The bubble's own code loads when a
// mouse first rests on, or a keyboard first lands on, an element with a title; it then shows for
// whatever the mouse is on by the time it arrives, so a slow load never drops the first tooltip.
import { useEffect } from "react";
import { installFieldErrors } from "@/lib/fieldErrors";
import { installAside, sourceAt } from "@/lib/titleAside";

export function OwnControls() {
  useEffect(() => {
    const errors = installFieldErrors();
    const aside = installAside();
    let tips: (() => void) | null = null;
    let asked = false;
    let gone = false;
    const opts = { capture: true, passive: true } as const;
    const load = (first?: Event) => {
      if (asked) return;
      asked = true;
      stopFocus();
      unlisten();
      void import("@/lib/tips").then(({ installTips }) => {
        if (!gone) tips = installTips(aside, first);
      });
    };
    const onFocus = (e: FocusEvent) => {
      if (sourceAt(e.target) === e.target) load(e);
    };
    const stopFocus = () => document.removeEventListener("focusin", onFocus, opts);
    const unlisten = aside.listen({ enter: () => load(), leave: () => {}, change: () => {}, own: () => {} });
    document.addEventListener("focusin", onFocus, opts);
    return () => {
      gone = true;
      stopFocus();
      unlisten();
      tips?.();
      aside.uninstall();
      errors();
    };
  }, []);
  return null;
}
