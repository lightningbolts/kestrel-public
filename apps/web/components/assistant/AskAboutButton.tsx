"use client";
// K-765 (decision 0729): one plain button that opens Ask Kestrel with a question already written,
// first above the bills page's question-shaped search. K-920 (decision 0821) lets a page name its
// own `label` and take the 36 px `small` size beside a heading. The question goes into the drawer's
// field and waits there: only the reader's own Send runs a model (AGENTS.md rule 18). It always
// starts a new chat about this page, so an open chat keeps its own subject and draft. This imports
// only the tiny open event, so the drawer and the sandbox stay lazy.
import { ASK_HEADER_COPY } from "@/lib/assistant/header-copy";
import { openAsk } from "@/lib/assistant/open";

export function AskAboutButton({ question, label = ASK_HEADER_COPY.ask_about, small = false }: { question: string; label?: string; small?: boolean }) {
  return (
    <button type="button" className={small ? "btn small" : "btn ask-about"} onClick={() => openAsk(question, { fresh: true })}>
      {label}
    </button>
  );
}
