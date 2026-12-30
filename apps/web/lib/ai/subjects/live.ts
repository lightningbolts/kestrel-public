// The map's Ask AI links switch the panel already on the page to another subject without a reload
// (K-728): a chosen district, or a chosen state's slider weeks. The event carries the same mount a
// page passes, and the panel remounts about it and reads its saved answers. Nothing here reads the
// server; a page that mounts no panel simply has no listener.
import { AI_SUBJECT_KINDS } from "@kestrel/schema/ai";
import type { SubjectMount } from "./panel";

/** The event a map link sends to the panel on the same page. */
export const ASK_AI_SUBJECT_EVENT = "kestrel:ask-ai-subject";

/**
 * The kinds a same-page event may name: every subject kind except `bill_version`, which is the bill
 * panel's own and never arrives this way. Checked from the light registry so first load stays small.
 */
const LIVE_KINDS = new Set<string>(AI_SUBJECT_KINDS.filter((k) => k !== "bill_version"));

/** Whether a value from the event is a subject mount this build can draw. */
export function isSubjectMount(value: unknown): value is SubjectMount {
  if (!value || typeof value !== "object") return false;
  const v = value as Partial<SubjectMount>;
  return typeof v.kind === "string" && LIVE_KINDS.has(v.kind) && typeof v.id === "string" && (v.asOf === null || typeof v.asOf === "string");
}

/**
 * The subject a panel takes from a same-page event: the new one when it is a live subject, else the
 * one it already has. A bill panel (no subject) takes none, so the map's event never changes it.
 */
export function subjectFrom(current: SubjectMount | undefined, detail: unknown): SubjectMount | undefined {
  if (current === undefined) return undefined;
  return isSubjectMount(detail) ? detail : current;
}

/**
 * Ask the page's panel about `subject`: all listeners switch to it, and the page scrolls to the
 * panel's section and moves focus to its heading. A page with no panel ignores it (the link is never
 * an overlay on the map). Reduced motion scrolls without animation.
 */
export function askAiAbout(subject: SubjectMount): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent<SubjectMount>(ASK_AI_SUBJECT_EVENT, { detail: subject }));
  const section = document.getElementById("ask-ai");
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
  if (section && typeof section.scrollIntoView === "function") {
    section.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
  }
  document.getElementById("ask-ai-h")?.focus({ preventScroll: true });
}
