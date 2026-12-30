// Where the Ask Kestrel dialog grows from (K-795): the Ask button's own corner. The dialog is fixed
// and CSS lays it out from two custom properties, so opening or closing it never moves the page.
// Small and first-load safe: DrawerShell and HeaderCapsule read it too, and it imports no drawer,
// turn, or sandbox code.
import { useEffect, useLayoutEffect, useState, type CSSProperties } from "react";

export type AnchorStyle = CSSProperties & {
  "--ask-anchor-top"?: string;
  "--ask-anchor-right"?: string;
};

/** The gap between the Ask button's bottom and the dialog's top. */
export const ASK_ANCHOR_GAP = 8;
/** The smallest distance the dialog's right edge keeps from either side of the viewport. */
export const ASK_ANCHOR_EDGE = 16;

export type AnchorRect = { right: number; bottom: number };

/**
 * The dialog's place under the Ask button: its top sits 8 px below the button, and its right edge
 * lines up with the button's right edge, at least 16 px from either viewport side. Returned as the
 * two custom properties the dialog's CSS reads.
 */
export function anchorStyle(rect: AnchorRect, viewportWidth: number): AnchorStyle {
  const furthest = Math.max(ASK_ANCHOR_EDGE, Math.round(viewportWidth) - ASK_ANCHOR_EDGE);
  const right = Math.min(Math.max(viewportWidth - rect.right, ASK_ANCHOR_EDGE), furthest);
  const top = Math.max(0, rect.bottom + ASK_ANCHOR_GAP);
  return {
    "--ask-anchor-top": `${Math.round(top)}px`,
    "--ask-anchor-right": `${Math.round(right)}px`,
  };
}

/** The sidebar opens by default only where there is room for two columns (768 px and above). */
export function defaultSidebarOpen(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return true;
  return window.matchMedia("(min-width: 768px)").matches;
}

/** True when the reader asked for no motion. */
export function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Anchors the dialog to the Ask button when it opens, and again on every resize while it is open.
 * A missing button leaves the CSS defaults in place, and a browser without a rect keeps them too.
 */
// K-827: a client-only layout effect, so the first painted frame already has the anchored place.
// The anchor was read in useEffect, after paint: after a reload the panel painted once in the
// stylesheet's default place and then jumped under the Ask button.
export const useIsoLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

function placeOf(anchor: HTMLElement | null | undefined): CSSProperties {
  if (typeof window === "undefined" || !anchor || typeof anchor.getBoundingClientRect !== "function") return {};
  return anchorStyle(anchor.getBoundingClientRect(), window.innerWidth);
}

export function useAskAnchor(anchor: HTMLElement | null | undefined, open: boolean): CSSProperties {
  const [style, setStyle] = useState<CSSProperties>(() => (open ? placeOf(anchor) : {}));
  useIsoLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      if (!anchor || typeof anchor.getBoundingClientRect !== "function") return;
      setStyle(anchorStyle(anchor.getBoundingClientRect(), window.innerWidth));
    };
    place();
    if (typeof window.addEventListener !== "function") return;
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [anchor, open]);
  return style;
}
