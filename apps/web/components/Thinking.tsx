"use client";
// What a reader sees while long work runs (K-1130, decision 0950): the site's ring and words that say
// what is being read, over the page, so nothing on it moves. It names only work that is really going
// on, and says why it is slow once it is. Work that ends sooner shows none of it.
import { useEffect, useState } from "react";
import { SearchSpinner } from "./Searching";
import { DONE_TAP, tap } from "@/lib/haptics";

/** A load has to last this long before the words come: a quick one keeps the ring by its control alone. */
export const THINK_AFTER_MS = 1_200;
/** Long enough that a reader may have looked away. */
const LONG_MS = 2_500;

export type ThinkingWords = {
  /** `{q}` is the search that is loading. */
  search: string;
  /** The same search with another filter. */
  filter: string;
  /** Why it is slow. */
  later: string;
};

/** Taps when a long wait it stood in for ends on the same page. */
export function TapWhenDone() {
  useEffect(() => {
    const from = performance.now();
    const at = window.location.pathname;
    return () => {
      if (performance.now() - from >= LONG_MS && window.location.pathname === at) tap(DONE_TAP);
    };
  }, []);
  return null;
}

export function ThinkingPill({ line, later }: { line: string; later: string }) {
  const [on, setOn] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setOn(true), THINK_AFTER_MS);
    return () => clearTimeout(timer);
  }, []);
  return (
    <>
      <TapWhenDone />
      {on ? (
        <div className="think-pill" role="status">
          <SearchSpinner />
          <p><strong>{line}</strong><span>{later}</span></p>
        </div>
      ) : null}
    </>
  );
}
