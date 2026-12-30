// A short tap a phone can feel (K-1130, decision 0950): when long work the reader started moves on or
// ends. Only browsers that offer it do anything (Android's, not iOS's), only after the reader has
// pressed something on the page, and never for a reader who asked for less motion.
export function tap(pattern: number | number[] = 10): void {
  if (typeof navigator === "undefined" || typeof navigator.vibrate !== "function") return;
  if (!navigator.userActivation?.hasBeenActive || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  navigator.vibrate(pattern);
}
/** Work that took long enough to look away from is done. */
export const DONE_TAP = [12, 60, 12];
