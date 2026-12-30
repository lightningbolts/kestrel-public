"use client";
// Brings a legislature's panel into view when a map shape or a count opened it (K-951, K-1231). It is
// in the panel and in its skeleton, so the page glides once, as soon as the panel has a place. Paging
// and filters carry no "#state", so they never move the page.
import { useEffect, useRef } from "react";
import { revealPanel } from "@/lib/topics/reveal";

export function RevealState({ stamp, at = "state" }: { stamp: string; /** The panel's id. */ at?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const panel = ref.current?.closest<HTMLElement>(`#${at}`);
    if (panel) revealPanel(panel, at);
  }, [stamp, at]);
  return <span ref={ref} hidden />;
}
