// The shared motion for parts that trade places in script (K-1051, decision 0919): the reveal's
// 220 ms and curve (lib/reveal.ts), and the copy a part leaves behind while it fades out.
import { REVEAL_EASE, REVEAL_MS } from "@/lib/reveal";

export const MOVE: KeyframeAnimationOptions = { duration: REVEAL_MS, easing: REVEAL_EASE };

/** False where nothing may move: reduced motion, a tab nobody sees, or a browser (or a test page) with no animations. */
export function canMove(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof Element !== "undefined" &&
    typeof Element.prototype.animate === "function" &&
    !document.hidden &&
    !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
  );
}

/**
 * Runs `done` once, when a motion is over however it ends: it finished, or it was cancelled, or the
 * reader turned reduced motion on or left the tab part way. So no part is left between its two states.
 * Returns what forgets the motion, for a caller that ends it itself or leaves the page.
 */
export function whenOver(anims: Animation[], done: () => void): () => void {
  let live = true;
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  const forget = () => {
    live = false;
    reduced?.removeEventListener("change", check);
    document.removeEventListener("visibilitychange", check);
  };
  const over = () => {
    if (!live) return;
    forget();
    done();
  };
  function check() {
    if (reduced?.matches || document.hidden) over();
  }
  reduced?.addEventListener("change", check);
  document.addEventListener("visibilitychange", check);
  Promise.all(anims.map((a) => a.finished)).then(over, over);
  // It may have changed before anyone listened.
  queueMicrotask(check);
  return forget;
}

/** The opacity an element is drawn at now, part way through a motion or at rest. */
export function opacityOf(el: Element | null | undefined): number {
  if (!el) return 0;
  const o = Number.parseFloat(getComputedStyle(el).opacity);
  return Number.isFinite(o) ? o : 1;
}

/**
 * A copy of a part that is leaving, as lib/menuExit.ts leaves one of a menu: inert and hidden from
 * assistive technology, so it takes no clicks, keys, or focus and is not read out. It carries no
 * ids, no field names, and no submit button, so a form sent meanwhile does not hold it.
 */
export function ghostOf(el: Element): HTMLElement {
  const ghost = el.cloneNode(true) as HTMLElement;
  ghost.querySelectorAll("noscript, script").forEach((n) => n.remove());
  for (const n of [ghost, ...ghost.querySelectorAll<HTMLElement>("*")]) {
    for (const a of ["id", "name", "role", "aria-live", "autofocus", "required", "data-confirm"]) n.removeAttribute(a);
    if (n instanceof HTMLButtonElement) n.type = "button";
  }
  ghost.setAttribute("aria-hidden", "true");
  ghost.setAttribute("inert", "");
  ghost.setAttribute("data-ghost", "");
  return ghost;
}
