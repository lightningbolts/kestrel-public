"use client";
// The search dialog moves only for the mouse (K-1235, decision 1003). Whatever a key does there is
// instant: opening with "/" or Cmd-K, the shade under the arrow keys and under new results, Esc, and
// what Enter opens. The mouse and touch keep every animation.
//
// The dialog says which of the two the reader used last in `data-by`; styles/controls.css drops its
// transitions while that is "keys". How it was opened stays in `data-opened`, because an open
// animation switched back on when the mouse moved would play again.
import { useMemo, useRef, type RefObject } from "react";

export type InputMode = "keys" | "pointer";

/** A click a key made (Enter or Space on a button, or element.click()) has no press count. */
export const clickMode = (e?: { detail: number }): InputMode => (e?.detail === 0 ? "keys" : "pointer");

/** What a key in the dialog can open: a Track or Follow menu, the side panel, the Ask drawer. */
const OPENED = ".pick-menu, .side-panel, .panel-scrim, .ask-drawer";
/** Long enough for a panel whose script or data arrives a moment after the key. */
const SETTLE_MS = 1000;

let until = 0;
let running = false;

/** Finish the entrance and exit of whatever a key just opened or closed, before it is painted. */
export function settleMotion(): void {
  if (typeof document.getAnimations !== "function") return;
  until = performance.now() + SETTLE_MS;
  if (running) return;
  running = true;
  // A press anywhere, not only in the dialog a key just closed, starts motion of the mouse's own.
  document.addEventListener("pointerdown", stopSettling, { capture: true, once: true });
  const tick = () => {
    for (const a of document.getAnimations()) {
      const effect = a.effect as KeyframeEffect | null;
      // A spinner has no end to go to, and it says that something is still loading.
      if (!effect?.target?.closest(OPENED) || effect.getComputedTiming().endTime === Infinity) continue;
      a.finish();
    }
    running = performance.now() < until;
    if (running) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

/** The mouse is in use again: what is still to open may move. */
function stopSettling(): void {
  until = 0;
}

/** The handlers that keep `data-by` on the dialog at what the reader last used. */
export function useInputMode(ref: RefObject<HTMLElement | null>) {
  const at = useRef<{ x: number; y: number } | null>(null);
  return useMemo(() => {
    const mark = (mode: InputMode) => {
      if (ref.current) ref.current.dataset.by = mode;
      if (mode === "keys") settleMotion();
      else stopSettling();
    };
    // Capture, so the choice is made before a key's own handler acts on it.
    return {
      onKeyDownCapture: () => mark("keys"),
      onPointerDownCapture: () => mark("pointer"),
      // Rows that scroll under a resting mouse send moves too, always from the same place.
      onPointerMoveCapture: (e: { clientX: number; clientY: number }) => {
        const last = at.current;
        at.current = { x: e.clientX, y: e.clientY };
        if (last && (last.x !== e.clientX || last.y !== e.clientY) && ref.current?.dataset.by !== "pointer") mark("pointer");
      },
    };
  }, [ref]);
}
