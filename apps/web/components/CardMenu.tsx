"use client";
// A button that opens a small card of controls under it (K-1067): a native <details>, so it opens
// without scripts. The card floats over the page, so the button and everything around it keep their
// place (design spec section 10, "Stable layout"). A click outside and Escape close it; Escape gives
// focus back to the button. A choice inside that loads a page leaves it open, so a second can follow.
import { useEffect, useRef, type ReactNode } from "react";

export function CardMenu({ className, label, children }: { className: string; label: ReactNode; children: ReactNode }) {
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const outside = (e: PointerEvent) => {
      const t = e.target;
      // A dialog or a menu the card opened may sit outside it in the page.
      if (el.open && t instanceof Element && !el.contains(t) && !t.closest("dialog")) el.open = false;
    };
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || !el.open || e.defaultPrevented) return;
      el.open = false;
      el.querySelector("summary")?.focus({ preventScroll: true });
    };
    document.addEventListener("pointerdown", outside);
    el.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", outside);
      el.removeEventListener("keydown", key);
    };
  }, []);
  return (
    <details ref={ref} className={className}>
      <summary className="btn">{label}</summary>
      {children}
    </details>
  );
}
