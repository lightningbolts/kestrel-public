"use client";
import { Suspense, useState, type ReactNode } from "react";

/**
 * Where a workspace page sits (components/FirstLoad.tsx). It has a loading boundary only when it was
 * opened as a document. What the first load chose stays, so a view switch replaces the page in place and
 * it keeps its state.
 */
export function FirstLoadFrame({ late, skeleton, children }: { late: boolean; skeleton: ReactNode; children: ReactNode }) {
  const [boundary] = useState(late);
  return boundary ? <Suspense fallback={skeleton}>{children}</Suspense> : children;
}
