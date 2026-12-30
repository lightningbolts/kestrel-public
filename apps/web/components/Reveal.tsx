"use client";
// The client side of the shared reveal (K-476, decision 0528; lib/reveal.ts does the work). A
// skeleton rendered by React arms itself through this ref, so when it leaves after being on screen
// it cross-fades into what replaced it. The root layout's <head> script defines window.__kReveal
// before React runs.
import { useCallback, type ReactNode } from "react";

type Arm = (el: Element, fromReact: number) => void;

/** A ref for an element with data-skeleton: arms the reveal when React mounts it. */
export function useRevealRef() {
  return useCallback((el: Element | null) => {
    if (el) (window as unknown as { __kReveal?: Arm }).__kReveal?.(el, 1);
  }, []);
}

/** A page skeleton's <main> (components/PageSkeleton.tsx), armed for the reveal. */
export function SkeletonRoot({ className, children }: { className?: string; children: ReactNode }) {
  const ref = useRevealRef();
  return (
    <main id="main" ref={ref} className={className} aria-busy="true" data-skeleton="">
      {children}
    </main>
  );
}

/**
 * A skeleton for part of a page, such as a tab's body under a layout that stays on screen (K-627,
 * decision 0651), armed for the reveal like a page skeleton's <main>.
 */
export function SkeletonBody({ className, say = "Loading", children }: { className?: string; /** What is loading, for a reader who hears it. */ say?: string; children: ReactNode }) {
  const ref = useRevealRef();
  return (
    <div ref={ref} className={className} aria-busy="true" data-skeleton="">
      <p className="sr-only" role="status">
        {say}
      </p>
      {children}
    </div>
  );
}
