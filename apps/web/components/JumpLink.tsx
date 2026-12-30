"use client";
// A link to a place further down the same page (K-84). Without scripts it is a plain "#id" link.
// With scripts it scrolls there and replaces the address's hash instead of adding a history entry,
// so the Back link and the browser's back button leave the page instead of stepping back through
// each place the reader jumped to.
import type { MouseEvent, ReactNode } from "react";

export function JumpLink({ to, label, children }: { to: string; label?: string; children: ReactNode }) {
  function onClick(e: MouseEvent<HTMLAnchorElement>) {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    const target = document.getElementById(to);
    if (!target) return;
    e.preventDefault();
    target.scrollIntoView({ block: "start" });
    // A fragment link moves keyboard focus to its target; do the same, so Tab and a screen reader
    // carry on from the change. The target carries tabIndex -1 so it can take focus.
    target.focus({ preventScroll: true });
    window.history.replaceState(window.history.state, "", `#${to}`);
  }
  return (
    <a href={`#${to}`} aria-label={label} onClick={onClick}>
      {children}
    </a>
  );
}
