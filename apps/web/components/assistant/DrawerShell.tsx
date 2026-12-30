"use client";
// The drawer's first-open shell (K-737, K-795): the same frame as the lazy dialog, with its own
// sidebar, header, conversation, and composer skeleton, so the first click shows the panel growing
// from the Ask button at once, before its chunk arrives. It lives in the first-load file and imports
// neither the drawer nor the sandbox.
import { useRef, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { dockWide } from "@/lib/assistant/client/dock";
import { ASK_HEADER_COPY } from "@/lib/assistant/header-copy";
import { defaultSidebarOpen, useAskAnchor } from "@/lib/assistant/client/anchor";
import { useDialogSize } from "./ResizeHandles";

export function DrawerShell({
  id,
  onClose,
  sideOpen = defaultSidebarOpen(),
  anchor = null,
  restored = false,
}: {
  id: string;
  onClose: () => void;
  sideOpen?: boolean;
  anchor?: HTMLElement | null;
  /** Coming back after a reload (K-1027): in place at once, with no growth. */
  restored?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const anchored = useAskAnchor(anchor, true);
  // K-829: the shell takes the saved size, as the drawer does (on a wide screen), so the drawer
  // that replaces it opens at the same place and size; it had painted the default size first.
  const sizing = useDialogSize(anchor, defaultSidebarOpen(), dockWide());
  const anchorStyle = { ...anchored, ...sizing.style } as CSSProperties;
  const shell = (
    <dialog ref={dialog} className="ask-drawer" open aria-labelledby={`${id}-title`} aria-busy="true" style={anchorStyle}
      data-dock={dockWide() ? "" : undefined} data-settled={restored ? "" : undefined}>
      <div className="ask-dialog" data-ask-drawer="" data-side={sideOpen ? "open" : "closed"}>
        <div className="ask-drawer-handle" aria-hidden="true" />
        <aside className="ask-side" aria-hidden="true">
          <div className="ask-side-list">
            <div className="sk ask-shell-line" />
            <div className="sk ask-shell-line" />
          </div>
        </aside>
        <div className="ask-main">
          <div className="ask-drawer-head">
            <h2 id={`${id}-title`}>{ASK_HEADER_COPY.title}</h2>
            <button type="button" className="btn link ask-close ask-icon-button ask-header-icon" onClick={onClose} aria-label={ASK_HEADER_COPY.close_label}>
              <svg viewBox="0 0 16 16" width={18} height={18} fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" aria-hidden="true">
                <path d="m4 4 8 8M12 4l-8 8" />
              </svg>
            </button>
          </div>
          <div className="ask-drawer-scroll ask-shell" aria-hidden="true">
            <div className="sk ask-shell-line" />
            <div className="sk ask-shell-line short" />
            <div className="sk ask-shell-line" />
          </div>
          <div className="ask-drawer-foot" aria-hidden="true">
            <div className="sk ask-shell-input" />
          </div>
        </div>
      </div>
    </dialog>
  );
  // Rendered at the end of the body, as the loaded drawer is (K-1027), so it sits above the page.
  const target = typeof HTMLElement !== "undefined" && typeof document !== "undefined" && document.body instanceof HTMLElement ? document.body : null;
  return target ? createPortal(shell, target) : shell;
}
