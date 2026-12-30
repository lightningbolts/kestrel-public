// Kestrel's own tooltip for every element with a `title` (K-964, decision 0863). The browser's stock
// tooltip is drawn by the system in its own font and colors; this one is the header tooltips' bubble
// (globals.css, `[data-tip]`): ink fill, raised text, small type, a 2 px drop over 120 ms.
//
// One bubble serves the page, through a few delegated listeners and no work while idle. A mouse that
// rests on an element with a title for TIP_DELAY_MS, or a keyboard focus that lands on one, shows it;
// moving from one such element to the next moves the same bubble, so two never show at once. Setting
// the title aside while the mouse is on the element, so the browser draws nothing of its own, is
// lib/titleAside.ts's work, which runs from the first hover; this module, loaded on first use, draws
// the bubble for whatever it holds. A keyboard focus never touches the attribute, because a screen
// reader reads the name as focus lands. Parts that draw their own bubble (OWN_TIPS) get none here.
//
// The bubble is a manual popover, so it sits in the top layer over an open dialog. It stays inside the
// window, and it is skipped when its text is empty or is the element's own text shown in full.

import { readText, sourceAt, type Aside } from "@/lib/titleAside";

export const TIP_DELAY_MS = 400;
/** The gap between the element and the bubble, as in the header tooltips (top: calc(100% + 7px)). */
export const TIP_GAP = 7;
/** The bubble keeps this far from each edge of the window. */
export const TIP_EDGE = 8;
/** An element taller than this anchors the bubble at the pointer, as the browser's own tooltip does. */
const TALL = 64;

export type Box = { left: number; top: number; width: number; height: number };

/**
 * Where the bubble goes: centered under the anchor, or over it when there is no room below, and
 * moved sideways to stay inside the window.
 */
export function placeTip(anchor: Box, size: { width: number; height: number }, view: { width: number; height: number }): { left: number; top: number; above: boolean } {
  const below = anchor.top + anchor.height + TIP_GAP;
  const above = below + size.height > view.height - TIP_EDGE && anchor.top - TIP_GAP - size.height >= TIP_EDGE;
  const top = above ? anchor.top - TIP_GAP - size.height : Math.min(below, Math.max(TIP_EDGE, view.height - TIP_EDGE - size.height));
  const centered = anchor.left + anchor.width / 2 - size.width / 2;
  const left = Math.max(TIP_EDGE, Math.min(centered, view.width - TIP_EDGE - size.width));
  return { left: Math.round(left), top: Math.round(top), above };
}

const squash = (s: string) => s.replace(/\s+/g, " ").trim();

/** Whether a tooltip adds anything: not when it is empty, or the element's own text shown in full. */
export function tipWorthShowing(text: string, ownText: string, cutOff: boolean): boolean {
  const t = squash(text);
  if (!t) return false;
  return cutOff || t !== squash(ownText);
}


function cutOff(el: Element): boolean {
  return el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1;
}

/**
 * Draws the one bubble for what `aside` holds and for keyboard focus; returns the uninstaller. The
 * element the mouse is on when this arrives is shown as if just entered; `first` is a focus event
 * that loaded this code (OwnControls).
 */
export function installTips(aside: Aside, first?: Event): () => void {
  let tip: HTMLDivElement | null = null;
  let shown: Element | null = null;
  let viaFocus = false;
  let wait = 0;
  let leave = 0;
  // An element Escape dismissed stays quiet until the pointer or focus leaves it.
  let dismissed: Element | null = null;

  function bubble(): HTMLDivElement {
    if (tip) return tip;
    tip = document.createElement("div");
    tip.className = "k-tip";
    tip.setAttribute("role", "tooltip");
    // The title (or, while set aside, its aria-label or description) stays what is read; the bubble only draws it.
    tip.setAttribute("aria-hidden", "true");
    if ("popover" in tip) tip.setAttribute("popover", "manual");
    document.body.append(tip);
    return tip;
  }

  function anchorBox(el: Element): Box {
    const r = el.getBoundingClientRect();
    const p = aside.pointer();
    if (r.height > TALL && !viaFocus) return { left: p.x - 8, top: p.y + 12, width: 16, height: 0 };
    return { left: r.left, top: r.top, width: r.width, height: r.height };
  }

  function show(el: Element, focus: boolean) {
    const text = readText(el);
    const own = el instanceof SVGElement ? "" : (el.textContent ?? "");
    if (!tipWorthShowing(text, own, !(el instanceof SVGElement) && cutOff(el))) return hide(true);
    viaFocus = focus;
    const b = bubble();
    const wasOn = b.hasAttribute("data-on");
    // A dialog opened since the bubble last showed is above it in the top layer: show it again on top.
    if (b.hasAttribute("popover")) {
      const over = document.querySelector(":modal, [popover]:popover-open:not(.k-tip)");
      if (over && b.matches(":popover-open")) b.hidePopover();
      if (!b.matches(":popover-open")) b.showPopover();
    }
    b.textContent = text.trim();
    const size = { width: b.offsetWidth, height: b.offsetHeight };
    const at = placeTip(anchorBox(el), size, { width: document.documentElement.clientWidth, height: window.innerHeight });
    b.style.left = `${at.left}px`;
    b.style.top = `${at.top}px`;
    b.toggleAttribute("data-above", at.above);
    if (!wasOn) void b.offsetWidth; // Commit the place first, so only the fade and drop animate.
    b.setAttribute("data-on", "");
    shown = el;
    document.documentElement.setAttribute("data-k-tip", "");
  }

  function hide(now = false) {
    clearTimeout(wait);
    clearTimeout(leave);
    shown = null;
    document.documentElement.removeAttribute("data-k-tip");
    if (!tip) return;
    tip.removeAttribute("data-on");
    if (now) tip.setAttribute("data-now", "");
    else tip.removeAttribute("data-now");
  }

  function enter(el: Element) {
    clearTimeout(wait);
    clearTimeout(leave);
    if (el === dismissed) return;
    dismissed = null;
    // A bubble already showing moves to the next element at once; otherwise it waits for a rest.
    if (shown && !viaFocus) show(el, false);
    else wait = window.setTimeout(() => aside.held() === el && show(el, false), TIP_DELAY_MS);
  }

  const unlisten = aside.listen({
    enter,
    leave(el) {
      clearTimeout(wait);
      if (dismissed === el) dismissed = null;
      // A short grace, so the bubble can move to the next element instead of fading and coming back.
      clearTimeout(leave);
      leave = window.setTimeout(() => {
        if (shown === el && !viaFocus) hide();
      }, 60);
    },
    change(el) {
      if (shown === el) show(el, viaFocus);
    },
    // A part with its own bubble: ours goes at once, so two never show.
    own: () => hide(true),
  });

  const onFocus = (e: FocusEvent) => {
    const t = e.target;
    if (!(t instanceof Element) || !t.matches(":focus-visible")) return;
    const el = sourceAt(t);
    if (el && el === t) {
      dismissed = null;
      show(el, true);
    }
  };

  const onBlur = (e: FocusEvent) => {
    if (shown && viaFocus && e.target === shown) hide();
  };

  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape" && shown) {
      dismissed = shown;
      hide();
    }
  };

  const quiet = () => {
    if (shown) hide(true);
    clearTimeout(wait);
  };

  const opts = { capture: true, passive: true } as const;
  const on = document.addEventListener.bind(document);
  on("focusin", onFocus, opts);
  on("focusout", onBlur, opts);
  on("keydown", onKey, opts);
  on("pointerdown", quiet, opts);
  on("scroll", quiet, opts);
  // The mouse may have moved on while this code loaded: what it rests on now is what counts.
  const now = aside.held();
  if (now) enter(now);
  else if (first?.type === "focusin" && first.target === document.activeElement) onFocus(first as FocusEvent);
  return () => {
    const off = document.removeEventListener.bind(document);
    unlisten();
    off("focusin", onFocus, opts);
    off("focusout", onBlur, opts);
    off("keydown", onKey, opts);
    off("pointerdown", quiet, opts);
    off("scroll", quiet, opts);
    hide(true);
    tip?.remove();
    tip = null;
  };
}
