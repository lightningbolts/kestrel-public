"use client";
// The workspace list's Table view slides one rounded shade between its rows (K-473, decision 0525),
// as the folder tree and the menus do (K-463, lib/glide.ts): the wrapper's ::before, inset from each
// row's rules and the table's edges (.row-glide in controls.css). Until scripts run, and on a touch
// screen, each row draws its own rounded shade under the pointer (--row-shade, globals.css).
import { useRef, type ReactNode } from "react";
import { useHoverGlide } from "@/lib/glide";

export function RowGlide({ className, children }: { className: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useHoverGlide(ref, "tbody tr[data-panel-row]");
  return (
    <div ref={ref} className={`${className} row-glide`}>
      {children}
    </div>
  );
}
