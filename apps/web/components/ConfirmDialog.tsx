"use client";
// The one question Kestrel asks before a removal or another weighty action (K-1067, decision 0931):
// a dialog in the middle of the screen, over a scrim, with the page behind it inert. The button that
// opened it stays where it is, so nothing on the page moves (design spec section 10).
//
// It is drawn at the end of <body>, so a table cell, a scroll box or a hidden row never clips it and
// a click in it is never a click on the row behind it. Focus starts on Cancel, Escape and a click on
// the scrim are Cancel, and focus goes back to the opener (useModal). It opens and closes on the
// motion every Kestrel dialog has (`.modal`, styles/controls.css).
//
// It opens whole (K-1076): it has no loading state, so a caller must hold every word before it opens
// the dialog. It never fills in, grows or shrinks in front of the reader.
import { useEffect, useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { closeDialog, useModal } from "./useModal";

export type ConfirmTone = "danger" | "plain";

export function ConfirmDialog({
  title,
  detail,
  action,
  tone = "danger",
  busy = false,
  error,
  onConfirm,
  onClose,
}: {
  /** The question, with its question mark: "Remove HB 1427 from this list?" */
  title: string;
  /** What the action deletes, records or shares. */
  detail?: ReactNode;
  /** The verb on the button, the same as on the button that asked. */
  action: string;
  tone?: ConfirmTone;
  /** The action is running and the dialog stays until it settles. */
  busy?: boolean;
  /** A failure the reader can try again. */
  error?: string | null;
  /** Runs the action. Return false to keep the dialog open until the caller unmounts it. */
  onConfirm: () => void | boolean;
  /** Called once the dialog has closed, whether the reader confirmed or not. */
  onClose: () => void;
}) {
  const ref = useModal(onClose);
  const cancel = useRef<HTMLButtonElement>(null);
  const sent = useRef(false);
  const id = useId();
  useEffect(() => cancel.current?.focus({ preventScroll: true }), []);
  useEffect(() => {
    // A failed run may be tried again.
    if (!busy) sent.current = false;
  }, [busy, error]);
  const node = (
    <dialog ref={ref} className="modal confirm-dialog" role="alertdialog" aria-labelledby={`${id}-t`} aria-describedby={detail ? `${id}-d` : undefined} data-confirm="">
      <h2 id={`${id}-t`}>{title}</h2>
      {detail ? (
        <div id={`${id}-d`} className="confirm-dialog-body" data-confirm-detail="">
          {detail}
        </div>
      ) : null}
      {error ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : null}
      <div className="confirm-dialog-actions">
        <button ref={cancel} type="button" className="btn" onClick={() => closeDialog(ref.current, onClose)}>
          Cancel
        </button>
        <button
          type="button"
          className={tone === "danger" ? "btn confirm-danger" : "btn primary"}
          disabled={busy}
          aria-busy={busy || undefined}
          onClick={() => {
            // A second click while the dialog leaves sends nothing.
            if (sent.current) return;
            sent.current = true;
            if (onConfirm() !== false) closeDialog(ref.current, onClose);
          }}
        >
          {action}
        </button>
      </div>
    </dialog>
  );
  return typeof document === "undefined" || !document.body ? node : createPortal(node, document.body);
}
