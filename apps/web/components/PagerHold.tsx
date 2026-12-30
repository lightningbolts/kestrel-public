"use client";
// Puts the pager's row of links back where the reader clicked it (K-474, lib/pagerHold.ts). It draws
// nothing; `stamp` changes with every page, so its layout effect runs once the new page is in place
// and before the browser paints it.
import { useLayoutEffect, useRef } from "react";
import { releasePager, restorePager } from "@/lib/pagerHold";

export function PagerHold({ stamp }: { stamp: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const row = ref.current?.parentElement;
    if (row) restorePager(row);
  }, [stamp]);
  useLayoutEffect(() => releasePager, []);
  return <span ref={ref} hidden />;
}
