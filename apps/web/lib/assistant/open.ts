// K-765 (decision 0729): one tiny way to open the Ask Kestrel drawer from outside the header
// capsule. The search dialog and the bills page dispatch this window event; HeaderCapsule listens
// for it and opens the same lazy drawer its own button opens, with the question passed through.
// This module imports nothing, so it can sit in any route's first load.
export const ASK_EVENT = "kestrel:ask";

/** `fresh` asks for a new chat about the page on screen, never the chat that is already open. */
export type AskDetail = { question?: string; fresh?: boolean };

/**
 * Ask Kestrel, with the reader's question when there is one. A question about the page's own record
 * passes `fresh`, so it never goes out with another page's subject (K-920, decision 0821).
 */
export function openAsk(question?: string, { fresh = false }: { fresh?: boolean } = {}): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent<AskDetail>(ASK_EVENT, { detail: fresh ? { question, fresh } : { question } }));
}

/** Hear every `openAsk` until the returned function is called. */
export function onAsk(handler: (question?: string, fresh?: boolean) => void): () => void {
  if (typeof window === "undefined") return () => undefined;
  const listener = (event: Event) => {
    const detail = (event as CustomEvent<AskDetail>).detail;
    handler(typeof detail?.question === "string" ? detail.question : undefined, detail?.fresh === true);
  };
  window.addEventListener(ASK_EVENT, listener);
  return () => window.removeEventListener(ASK_EVENT, listener);
}
