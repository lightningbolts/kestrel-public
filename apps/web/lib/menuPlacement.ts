// Where a dropdown opens (design spec section 10, "Stable layout"). A menu never scrolls the page,
// so it must fit on screen as it opens: below its button when there is room, otherwise on the
// side with more room, with its height capped to that room so every option stays reachable by
// scrolling the list itself. A menu inside a box that clips its overflow (a `.box.scroll-x` table
// with one or two rows) must also fit inside that box, or the box cuts it off (K-332, decision 0404).
const GAP = 8;
const MIN = 120;
/** The least height a menu gets inside a clipping box: about one option, so it still scrolls. */
const MIN_IN_BOX = 40;

/** The band of the window a menu can show in: its top and bottom edges, in window pixels. */
export type Band = { top: number; bottom: number };

export function menuPlacement(
  trigger: { top: number; bottom: number },
  viewportHeight: number,
  menuHeight: number,
  cap = Infinity,
  band?: Band,
): { up: boolean; maxHeight: number } {
  const below = (band ? Math.min(band.bottom, viewportHeight) : viewportHeight) - trigger.bottom - GAP;
  const above = trigger.top - (band ? Math.max(band.top, 0) : 0) - GAP;
  const need = Math.min(menuHeight, cap);
  const up = need > below && above > below;
  const room = Math.floor(up ? above : below);
  // In the window the old floor stands; in a clipping box the box's own room is the limit.
  const floor = band ? Math.min(MIN, Math.max(MIN_IN_BOX, room)) : MIN;
  return { up, maxHeight: Math.min(cap, Math.max(floor, room)) };
}

function clips(overflow: string): boolean {
  return overflow !== "visible" && overflow !== "";
}

/** A clip path cuts whatever runs past it as surely as a clipping overflow does (K-414). */
function clipped(path: string | undefined): boolean {
  return !!path && path !== "none";
}

/**
 * The window cut by every ancestor of `el` that clips its overflow or has a clip path, below the
 * body (whose overflow the window takes over). Null when no ancestor clips.
 */
export function clipBand(el: Element): Band | null {
  let band: Band | null = null;
  for (let a = el.parentElement; a && a.tagName !== "BODY" && a.tagName !== "HTML"; a = a.parentElement) {
    const s = getComputedStyle(a);
    if (!clips(s.overflowX) && !clips(s.overflowY) && !clipped(s.clipPath)) continue;
    const r = a.getBoundingClientRect();
    band = band ? { top: Math.max(band.top, r.top), bottom: Math.min(band.bottom, r.bottom) } : { top: r.top, bottom: r.bottom };
  }
  return band;
}

/**
 * Whether a menu that opens at its button's left edge would run past the right edge of the
 * window, and has room to line up with the button's right edge instead.
 */
export function menuAlignEnd(
  trigger: { left: number; right: number },
  viewportWidth: number,
  menuWidth: number,
): boolean {
  return trigger.left + menuWidth > viewportWidth - GAP && trigger.right - menuWidth >= GAP;
}

/**
 * How far to slide a menu sideways so it stays inside the window when it fits on neither side of
 * its button (a narrow button mid-row on a phone): positive moves it right. Zero when it fits.
 */
export function menuShift(
  trigger: { left: number; right: number },
  viewportWidth: number,
  menuWidth: number,
  end: boolean,
): number {
  const left = end ? trigger.right - menuWidth : trigger.left;
  const right = left + menuWidth;
  if (left < GAP) return Math.min(GAP - left, Math.max(0, viewportWidth - GAP - right));
  if (right > viewportWidth - GAP) return -Math.min(right - (viewportWidth - GAP), left - GAP);
  return 0;
}

/**
 * Applies menuPlacement and menuAlignEnd to an open menu element. A menu opens from its button's
 * left edge (`.pick-menu` and `.sel ul` both set `left: 0`); `data-end` lines it up with the
 * button's right edge instead.
 */
/**
 * Put a floated menu in the top layer (the Popover API), so no stacking context can paint over it.
 * A fixed menu with a z-index still sits inside its ancestors' stacking context: in the workspace
 * sidebar, the main column painted over the menu (K-754). Where the API is missing, the menu
 * stays fixed with its z-index, as before.
 */
function lift(menu: HTMLElement): void {
  if (typeof menu.showPopover !== "function") return;
  menu.setAttribute("popover", "manual");
  try {
    menu.showPopover();
  } catch {
    menu.removeAttribute("popover");
  }
}

/** Take a menu out of the top layer before measuring it again, so it lays out in the page. */
function drop(menu: HTMLElement): void {
  if (typeof menu.hidePopover !== "function" || !menu.hasAttribute("popover")) return;
  try {
    if (menu.matches(":popover-open")) menu.hidePopover();
  } catch {
    // An element that was never shown has nothing to hide.
  }
  menu.removeAttribute("popover");
}

/**
 * The band less the site's sticky header, which paints over a menu laid on the page (K-1225). A
 * button in the header itself, or in a dialog over it, keeps the whole band.
 */
function belowHeader(trigger: Element, rect: { top: number }, band: Band | null): Band | undefined {
  const bar = typeof document.querySelector === "function" ? document.querySelector(".pub-nav, .ws-bar") : null;
  const edge = bar?.getBoundingClientRect?.().bottom ?? 0;
  if (!(edge > 0) || rect.top < edge || trigger.closest?.("dialog")) return band ?? undefined;
  return { top: Math.max(band?.top ?? 0, edge), bottom: band?.bottom ?? window.innerHeight };
}

export function placeMenu(
  trigger: Element | null | undefined,
  menu: HTMLElement | null | undefined,
  cap = Infinity,
  options?: { float?: boolean },
): void {
  if (!trigger || !menu) return;
  drop(menu);
  menu.style.maxHeight = "";
  menu.style.translate = "";
  menu.style.position = "";
  menu.style.top = "";
  menu.style.bottom = "";
  menu.style.left = "";
  menu.style.right = "";
  menu.style.margin = "";
  menu.style.zIndex = "";
  delete menu.dataset.end;
  const rect = trigger.getBoundingClientRect();
  // Only a menu laid over the page can be cut off; one in the flow (a static pick menu) grows its box.
  const laid = getComputedStyle(menu).position === "absolute";
  const band = laid ? clipBand(menu) : null;
  const vw = document.documentElement.clientWidth;
  if (laid && band && options?.float) {
    // Inside a scrolling/clipping container (like a short .scroll-x table), lift the menu to fixed
    // viewport coordinates so it never gets sliced off to a tiny height.
    const { up, maxHeight } = menuPlacement(rect, window.innerHeight, menu.scrollHeight, cap);
    if (up) menu.dataset.up = "";
    else delete menu.dataset.up;
    menu.style.position = "fixed";
    menu.style.zIndex = "45";
    menu.style.margin = "0";
    menu.style.maxHeight = `${maxHeight}px`;
    if (up) {
      menu.style.bottom = `${Math.round(window.innerHeight - rect.top + GAP)}px`;
      menu.style.top = "auto";
    } else {
      menu.style.top = `${Math.round(rect.bottom + GAP)}px`;
      menu.style.bottom = "auto";
    }
    // Measured from the window's edge: beside its button, a narrow space would squeeze the width that
    // the menu then has, and it would run off the screen (K-1225).
    menu.style.left = "0px";
    menu.style.right = "auto";
    const end = menuAlignEnd(rect, vw, menu.offsetWidth);
    if (end) {
      menu.dataset.end = "";
      menu.style.right = `${Math.round(vw - rect.right)}px`;
      menu.style.left = "auto";
    } else {
      const shift = menuShift(rect, vw, menu.offsetWidth, false);
      menu.style.left = `${Math.round(rect.left + shift)}px`;
      menu.style.right = "auto";
    }
    lift(menu);
    return;
  }
  const { up, maxHeight } = menuPlacement(rect, window.innerHeight, menu.scrollHeight, cap, laid ? belowHeader(trigger, rect, band) : undefined);
  if (up) menu.dataset.up = "";
  else delete menu.dataset.up;
  menu.style.maxHeight = `${maxHeight}px`;
  const end = menuAlignEnd(rect, vw, menu.offsetWidth);
  if (end) menu.dataset.end = "";
  const shift = menuShift(rect, vw, menu.offsetWidth, end);
  if (laid && shift) menu.style.translate = `${shift}px 0`;
}
