"use client";
// The confirm step of a destructive or weighty action (copy C-11, K-324, decisions 0397 and 0931):
// the button only asks, in the dialog in the middle of the screen (components/ConfirmDialog.tsx),
// "{action} {thing}?". Its {action} button submits the form around this one; Cancel, Escape and a
// click outside close the question and send nothing. The button itself never moves or changes. It
// must sit inside the <form> whose action it confirms.
//
// Without scripts (K-912, decision 0813) the button cannot open anything, so a <noscript> confirm
// takes its place: a required "Yes, {action} {thing}" checkbox beside a real submit button. The
// browser will not send the form until the box is ticked, so the reader still confirms on purpose,
// and the server action needs no second step. `detail` says what the action will do, and `fields` are
// what the server checks (the positions a removal deletes), so a stale page is refused rather than
// acted on. The page brings both with it: the question opens whole and reads nothing (K-1076).
import { useRef, useState, type ReactNode } from "react";
import { ConfirmDialog } from "./ConfirmDialog";

/** What the server says about an action before it runs: the words to show and fields to send. */
export type ConfirmAsk = { detail?: string | null; fields?: Record<string, string> };

/** The no-script line for the checkbox: "Yes, remove HB 1427 from this list". */
export function noScriptLine(action: string, thing: string): string {
  return `Yes, ${action.charAt(0).toLowerCase()}${action.slice(1)} ${thing}`;
}

export function ConfirmButton({
  action,
  thing,
  className = "btn small danger",
  label,
  children,
  detail,
  fields,
  fallback,
  tone = "danger",
}: {
  /** The verb, as on the button: "Remove", "Revoke", "Turn off". */
  action: string;
  /** What it acts on, as read after the verb: "Pat Lee", "#leg-alerts". */
  thing: string;
  /** The first button's class. */
  className?: string;
  /** The first button's accessible name, when its text alone is ambiguous in a table. */
  label?: string;
  /** The first button's text; the verb when left out. */
  children?: ReactNode;
  /** A line under the question: what the action records or deletes. */
  detail?: ReactNode;
  /** Hidden fields the server checks, sent with the dialog's yes. */
  fields?: Record<string, string>;
  /** The no-script confirm's own line and fields, in place of `detail` and `fields`. */
  fallback?: ReactNode;
  /** "danger" for a removal; "plain" for a weighty action that deletes nothing (an acknowledgment). */
  tone?: "danger" | "plain";
}) {
  const [open, setOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const submitClass = tone === "danger" ? "btn small danger" : "btn small primary";
  // A plain action never borrows the danger look by default: its first button is a plain button.
  const openerClass = tone === "plain" && className === "btn small danger" ? "btn" : className;

  function press() {
    // A field the form still needs is named before the question, not after the reader's yes.
    if (opener.current?.form && !opener.current.form.reportValidity()) return;
    setOpen(true);
  }

  return (
    <>
      <button ref={opener} type="button" className={openerClass} aria-label={label} aria-haspopup="dialog" onClick={press}>
        {children ?? action}
      </button>
      <noscript>
        {/* The first button does nothing without scripts, so this confirm stands in for it. */}
        <style>{"button:has(+noscript [data-confirm-noscript]){display:none}"}</style>
        <span className="confirm" data-confirm-noscript="">
          <label className="check confirm-line">
            <input type="checkbox" name="_confirmed" value="1" required /> {noScriptLine(action, thing)}
          </label>
          {fallback ?? (detail ? <span className="note confirm-detail">{detail}</span> : null)}
          <span className="confirm-buttons">
            <button type="submit" className={submitClass}>
              {action}
            </button>
          </span>
        </span>
      </noscript>
      {/* The fields the server checks belong to the form, so they stay here and not in the dialog. */}
      {open ? Object.entries(fields ?? {}).map(([name, value]) => <input key={name} type="hidden" name={name} value={value} />) : null}
      {open ? (
        <ConfirmDialog
          title={`${action} ${thing}?`}
          detail={detail}
          action={action}
          tone={tone}
          onConfirm={() => opener.current?.form?.requestSubmit()}
          onClose={() => setOpen(false)}
        />
      ) : null}
    </>
  );
}
