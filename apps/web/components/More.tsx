// The rest of a long list, folded under one line (decision 0058): "Show all 37 actions". A native
// <details>, so it opens without JavaScript, keeps its place in the find-in-page search, and the
// browser remembers it on Back.
import type { ReactNode } from "react";

export function More({ label, children }: { label: string; children: ReactNode }) {
  return (
    <details className="more">
      <summary>{label}</summary>
      {children}
    </details>
  );
}
