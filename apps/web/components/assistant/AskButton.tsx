"use client";
// The header's "Ask Kestrel" button (K-737): tiny, in the first load. It opens the lazy drawer;
// below 480 px the words hide and the icon keeps the accessible name "Ask Kestrel".
import type { Ref } from "react";
import { ASK_HEADER_COPY } from "@/lib/assistant/header-copy";

export function AskButton({
  status = "idle",
  onClick,
  open,
  controls,
  buttonRef,
}: {
  status?: "working" | "ready" | "idle";
  onClick: () => void;
  open: boolean;
  controls: string;
  buttonRef?: Ref<HTMLButtonElement>;
}) {
  return (
    <button
      ref={buttonRef}
      type="button"
      className="ask-button"
      aria-label={status === "working" ? "Ask Kestrel, working" : status === "ready" ? "Ask Kestrel, answer ready" : ASK_HEADER_COPY.title}
      aria-haspopup="dialog"
      aria-expanded={open}
      aria-controls={open ? controls : undefined}
      onClick={onClick}
    >
      {status === "working" ? <svg className="ask-spinner" width="18" height="18" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2a6 6 0 1 1-6 6" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>
        : status === "ready" ? <span className="ask-ready-dot" aria-hidden="true" /> : <svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8">
        <path d="M4.5 5.5h15v10h-9l-6 4v-14Z" strokeLinejoin="round" />
        <path d="M9 9h6M9 12h4" strokeLinecap="round" />
      </svg>}
      <span className="ask-button-label">{ASK_HEADER_COPY.title}</span>
    </button>
  );
}
