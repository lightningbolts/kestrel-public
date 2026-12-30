"use client";
// The dialog's shortcuts help (K-798): one small `?` beside Close, and a non-modal popover that
// lists the four keys in two columns. It is absolutely positioned, so opening it moves nothing.
// Esc or a click outside closes it and returns focus to the button.
import { useEffect, useRef, useState } from "react";
import { DIALOG_COPY } from "@/lib/assistant/client/dialog-copy";
import { createHelpController, isMacPlatform, modKey } from "@/lib/assistant/client/shortcuts";

const SHORTCUTS = [
  { key: "K", shift: false, label: DIALOG_COPY.shortcut_toggle },
  { key: "O", shift: true, label: DIALOG_COPY.shortcut_new },
  { keys: "Alt+↑", label: DIALOG_COPY.shortcut_previous },
  { keys: "Alt+↓", label: DIALOG_COPY.shortcut_next },
] as const;

function HelpIcon() {
  return (
    <svg viewBox="0 0 16 16" width={18} height={18} fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" aria-hidden="true">
      <circle cx="8" cy="8" r="6" />
      <path d="M6.3 6.2a1.8 1.8 0 1 1 2.6 1.6c-.6.3-.9.7-.9 1.4" />
      <path d="M8 11.6h.01" strokeWidth={2} />
    </svg>
  );
}

export function ShortcutsHelp({
  open,
  onToggle,
  onClose,
}: {
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
}) {
  const button = useRef<HTMLButtonElement>(null);
  const popover = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  // The server and the first client render say Ctrl; on a Mac the effect swaps in the symbols.
  const [mac, setMac] = useState(false);

  useEffect(() => {
    setMac(isMacPlatform());
  }, []);

  useEffect(() => {
    if (!open) return;
    const trigger = button.current;
    const control = createHelpController({
      onClose: () => close.current(),
      focus: (target) =>
        (target === "popover" ? popover.current : trigger)?.focus({ preventScroll: true }),
    });
    control.open();
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      control.key(event.key);
    };
    const onPointer = (event: PointerEvent) => {
      const target = event.target as Node | null;
      const inside = Boolean(target && (popover.current?.contains(target) || trigger?.contains(target)));
      control.pointer(inside);
    };
    document.addEventListener("keydown", onKey, true);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      document.removeEventListener("pointerdown", onPointer);
      trigger?.focus({ preventScroll: true });
    };
  }, [open]);

  return (
    <span className="ask-help">
      <button
        ref={button}
        type="button"
        className="btn link ask-help-button ask-icon-button ask-header-icon"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={DIALOG_COPY.shortcuts}
        onClick={onToggle}
      >
        <HelpIcon />
      </button>
      <div
        ref={popover}
        className="ask-help-pop"
        role="dialog"
        aria-label={DIALOG_COPY.shortcuts}
        tabIndex={-1}
        aria-hidden={open ? undefined : true}
        hidden={!open}
      >
        <dl className="ask-help-list">
          {SHORTCUTS.map((shortcut) => (
            <div className="ask-help-row" key={shortcut.label}>
              <dt>{"key" in shortcut ? modKey(shortcut.key, shortcut.shift, mac) : shortcut.keys}</dt>
              <dd>{shortcut.label}</dd>
            </div>
          ))}
        </dl>
      </div>
    </span>
  );
}
