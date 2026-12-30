// Ask Kestrel words added by K-848 and K-849, kept apart from copy.ts so Neon's finished drawer
// copy (K-738) stays exactly as it was applied. Every line here waits for Neon's wording.
// COPY: Neon
export const ASK_DRAFT_COPY = {
  scrollToBottom: "Scroll to bottom",
  sourceCount: "Sources ({count})",
  downloadMarkdown: "Download as Markdown",
  reconnecting: "Reconnecting...",
  interrupted: "The connection dropped before the answer was ready.",
  provider_limited: "The model provider’s rate limit was reached. Try again in a few minutes.",
  overloaded: "The model provider is busy. Try again in a moment.",
  refused: "The model’s safety rules blocked this answer.",
  key_rejected: "The model provider rejected the key. Check the key in AI settings.",
  no_text: "The model returned an empty answer.",
} as const;
