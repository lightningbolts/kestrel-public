// The Free plan's 25 tracked bills, said at the right moment (K-940, decision 0841). Pure.
// - From 18 bills (a quarter of the room left or less) a quiet line says how many are used.
// - At the limit the offer names the thing that was being done, so the reader knows why it shows,
//   and after Checkout a link takes them back to it. Nothing here writes the plan (rule 20): the
//   Stripe webhook does, and the link is only an address.
import { formatCount } from "@/lib/format";

export const FREE_BILL_LIMIT = 25;
/** The count from which the quiet line shows. */
export const QUIET_FROM = 18;

/** "18 of 25 bills tracked on the Free plan." from 18 up to the limit; null below, and at the limit (the offer speaks then). */
export function quietLimitLine(count: number, limit: number = FREE_BILL_LIMIT): string | null {
  if (count < QUIET_FROM || count >= limit) return null;
  return `${formatCount(count)} of ${formatCount(limit)} bills tracked on the Free plan.`;
}

/** What was being done when the limit stopped it, and where to go back to. */
export type Doing = { what: string; resume: string };

/** `resume` as a safe same-site path to return to, or null: one slash, no scheme, no control characters. */
export function safeResume(value: unknown): string | null {
  if (typeof value !== "string" || value.length === 0 || value.length > 300) return null;
  if (!value.startsWith("/") || value.startsWith("//") || /[\\\u0000-\u001f\u007f]/.test(value)) return null;
  try {
    const url = new URL(value, "https://kestrel.invalid");
    if (url.origin !== "https://kestrel.invalid") return null;
    // Normalization can turn "/.//host" into a pathname that starts "//"; reject it and any
    // destination outside the supported workspace and bill addresses.
    if (url.pathname.startsWith("//") || url.pathname.includes("//")) return null;
    if (!/^\/(?:w|bills)(?:\/|$)/.test(url.pathname)) return null;
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return null;
  }
}

/** The words of what was being done, cleaned to one short line; null when empty. */
export function cleanWhat(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const text = value.replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim().slice(0, 120);
  return text || null;
}

/** "Adding 12 bills to Housing needs more room than the Free plan's 25 bills." */
export function limitReason(what: string): string {
  return `${what.charAt(0).toUpperCase()}${what.slice(1)} needs more room than the Free plan's ${FREE_BILL_LIMIT} bills.`;
}

/** "Adding 1 bill" / "Adding 12 bills": what a bulk add was doing. */
export function addingWords(count: number): string {
  return `adding ${count === 1 ? "1 bill" : `${formatCount(count)} bills`}`;
}

/** The notice's query for the billing page after Checkout: where to go back to, and why. */
export function resumeQuery(doing: Doing | null): string {
  const resume = doing ? safeResume(doing.resume) : null;
  const what = doing ? cleanWhat(doing.what) : null;
  if (!resume || !what) return "";
  return `&resume=${encodeURIComponent(resume)}&what=${encodeURIComponent(what)}`;
}
