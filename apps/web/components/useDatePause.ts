// A date field applies once it holds a whole date and the reader pauses (K-596, decision 0624): a
// native date field fires a change for each part typed ("0002", "0020", "2025") and for a pick from
// its calendar, which does not blur the field, so waiting for blur alone left a picked date unused.
import { useEffect, useRef } from "react";

/** How long a whole date waits for more typing before it applies. */
export const DATE_PAUSE_MS = 500;
/** A whole date in a plausible year, so a year part way through being typed waits. */
export const WHOLE_DATE = /^(1[89]|2\d)\d\d-\d\d-\d\d$/;

/** A change handler that runs `apply` after a pause, once the field is empty or holds a whole date. */
export function useDatePause(apply: () => void): (value: string) => void {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const latest = useRef(apply);
  latest.current = apply;
  useEffect(() => () => (timer.current ? clearTimeout(timer.current) : undefined), []);
  return (value: string) => {
    if (timer.current) clearTimeout(timer.current);
    const v = value.trim();
    if (v !== "" && !WHOLE_DATE.test(v)) return;
    timer.current = setTimeout(() => latest.current(), DATE_PAUSE_MS);
  };
}
