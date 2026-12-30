"use client";
// A native modal <dialog> for as long as the component is mounted: it opens with showModal (so
// focus stays inside and the page behind is inert), Esc and a click on the backdrop call
// `onClose`, and on unmount focus goes back to whatever had it before (design spec section 10).
import { useEffect, useLayoutEffect, useRef } from "react";

const EXIT_MS = 400;

// The control last pressed. Safari does not focus a button on a mouse click, so there the page's body
// had the focus when a dialog opened, and closing it left the reader at the top of the page (K-1067).
let pressed: HTMLElement | null = null;
if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
  document.addEventListener("click", (e) => { pressed = e.target instanceof Element ? e.target.closest<HTMLElement>("button, summary, a[href]") : null; }, true);
}
/** What had the focus, or else the control whose press opened the dialog. */
const opener = () => (document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : pressed);

/**
 * Plays the modal's exit animation before calling `onClose`, so closing feels as smooth as opening.
 * It keeps the dialog mounted (with `data-closing`) until its own `animationend`, and unmounts on a
 * 400 ms fallback if the animation never fires (a hidden tab, a style that failed). Under
 * prefers-reduced-motion or when the dialog is not open, closes immediately, and so does a search
 * dialog the reader is using from the keyboard (lib/inputMode.ts, decision 1003).
 */
export function closeDialog(d: HTMLDialogElement | null, onClose: () => void): void {
  if (!d || !d.open || d.hasAttribute("data-closing")) {
    if (!d || !d.open) onClose();
    return;
  }
  const reduced = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  if (reduced || d.dataset?.by === "keys") {
    onClose();
    return;
  }
  const el = d;
  el.setAttribute("data-closing", "");
  let done = false;
  const timeout: { handle?: ReturnType<typeof setTimeout> } = {};
  function finish() {
    if (done) return;
    done = true;
    el.removeEventListener("animationend", onEnd);
    if (timeout.handle !== undefined) clearTimeout(timeout.handle);
    onClose();
  }
  function onEnd(event: Event) {
    if (event.target === el) finish();
  }
  el.addEventListener("animationend", onEnd);
  timeout.handle = setTimeout(finish, EXIT_MS);
}

const useModalLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

/**
 * `modal` false opens the same dialog with show() instead (K-1027): no backdrop, no inert page and
 * no scroll lock of the browser's own, while Esc inside it still closes it. A change of `modal`
 * while it is open reopens it the other way without moving focus.
 */
export function useModal(onClose: () => void, modal = true) {
  const ref = useRef<HTMLDialogElement>(null);
  const close = useRef(onClose);
  close.current = onClose;

  // K-827: opened before the first paint. In useEffect the dialog painted closed for a frame, so
  // the Ask panel vanished between its loading shell and the loaded dialog.
  useModalLayoutEffect(() => {
    const d = ref.current;
    if (!d) return;
    const before = opener();
    const requestClose = () => closeDialog(d, close.current);
    const onCancel = (e: Event) => {
      e.preventDefault();
      requestClose();
    };
    // A click on the dialog element outside its box landed on the backdrop.
    const onClick = (e: MouseEvent) => {
      if (e.target !== d) return;
      const r = d.getBoundingClientRect();
      const inside = e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
      if (!inside) requestClose();
    };
    // Esc closes on the first press: a search field would otherwise clear itself first, and the
    // browser may skip the cancel event for a repeated Esc.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.isComposing) return;
      // An open Track or Follow menu in the dialog takes the first Esc (components/PickButton.tsx).
      if ((e.target as Element | null)?.closest?.(".pick")?.querySelector(".pick-menu:not([data-closing])")) return;
      e.preventDefault();
      requestClose();
    };
    d.addEventListener("cancel", onCancel);
    d.addEventListener("click", onClick);
    d.addEventListener("keydown", onKey);
    return () => {
      d.removeEventListener("cancel", onCancel);
      d.removeEventListener("keydown", onKey);
      d.removeEventListener("click", onClick);
      if (d.open) d.close();
      if (before?.isConnected) before.focus({ preventScroll: true });
    };
  }, []);

  useModalLayoutEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (d.open && (isModal(d) ?? modal) === modal) return;
    const focused = document.activeElement;
    if (d.open) d.close();
    if (modal) d.showModal();
    else d.show();
    // show() moves focus into the dialog; a non-modal one leaves it where the reader had it, and the
    // caller decides whether to take it (a dialog restored after a reload does not).
    if (focused instanceof HTMLElement && focused !== document.body && (d.contains(focused) || !modal)) focused.focus({ preventScroll: true });
    else if (!modal && document.activeElement instanceof HTMLElement && d.contains(document.activeElement)) document.activeElement.blur();
  }, [modal]);

  return ref;
}

function isModal(d: HTMLDialogElement): boolean | null {
  try {
    return typeof d.matches === "function" ? d.matches(":modal") : null;
  } catch {
    return null;
  }
}
