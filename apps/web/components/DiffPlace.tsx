"use client";
// Where the reader lands after picking another step from inside "What changed" (K-719, decision
// 0698). The step pager in the comparison's sticky toolbar and the Versions rail beside the
// comparison are marked data-diff-step. A pick made there never scrolls on its own (the pager holds
// its row under the pointer, the rail stays stuck); once the new comparison is in place, and before
// it is painted, a reader who was below its start is put at its start, so the toolbar stays exactly
// where it was stuck and the first change sits under it. A reader still above the comparison is
// not moved. Then a link picked in the rail is put back where it was clicked: a shorter comparison
// (a step with the same wording) would otherwise end the page early and the rail would jump. The
// page gets the room it lacks under the footer, as the pager does (lib/pagerHold.ts). Keyed by the
// pair, so it runs once per comparison; it draws nothing.
import { useLayoutEffect } from "react";
import { holdAt } from "@/lib/pagerHold";

const FRESH_MS = 15_000;
type Pick = { at: number; rail: { href: string; top: number } | null };
let picked: Pick | null = null;
let bound = false;

function onClick(e: MouseEvent): void {
  const t = e.target;
  const a = t instanceof Element ? t.closest("[data-diff-step] a") : null;
  if (!a) return;
  // The pager's own hold keeps its row in place; only the rail's links are held here.
  const rail = a.closest("nav[data-diff-step]") !== null && a.closest("nav.pager") === null;
  picked = { at: Date.now(), rail: rail ? { href: a.getAttribute("href") ?? "", top: a.getBoundingClientRect().top } : null };
}

/** The height of the bar stuck at the top of the window (K-408). */
function stickyTop(): number {
  return parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--sticky-top")) || 0;
}

/** How far to scroll so the comparison starts under the header; 0 when its start is in view. */
export function placeOffset(anchorTop: number, top: number): number {
  return anchorTop < top ? anchorTop - top : 0;
}

export function DiffPlace() {
  useLayoutEffect(() => {
    if (!bound) {
      document.addEventListener("click", onClick, true);
      bound = true;
    }
    const pick = picked;
    picked = null;
    if (!pick || Date.now() - pick.at > FRESH_MS) return;
    // Only a comparison with changes has a start to put the reader at. A step with none (same
    // wording) is short, and the control that was clicked is held where it was instead.
    const anchor = document.querySelector("#diff .diffview");
    if (anchor) {
      const by = placeOffset(anchor.getBoundingClientRect().top, stickyTop());
      if (by !== 0) window.scrollBy({ left: 0, top: by, behavior: "instant" as ScrollBehavior });
    }
    if (!pick.rail) return;
    const { href, top } = pick.rail;
    const link = [...document.querySelectorAll("nav[data-diff-step] a")].find((a) => a.getAttribute("href") === href);
    if (link) holdAt(link, top);
  }, []);
  return null;
}
