// The in-memory conversation the drawer sends with each turn (K-737). It always alternates: one user
// message, one assistant reply. A stopped or failed turn takes its own user message back out, so the
// next question (or Retry) sends the question once and never two user messages in a row.
import type { AssistantMessage } from "./turn";

/** The question as the conversation holds it, before the route reads it. */
export function asked(conversation: readonly AssistantMessage[], text: string): AssistantMessage[] {
  return [...conversation, { role: "user", text }];
}

/** The answer, once the turn finished. */
export function answered(conversation: readonly AssistantMessage[], text: string): AssistantMessage[] {
  return [...conversation, { role: "assistant", text }];
}

/**
 * Take back the last finished pair, so Regenerate and Edit ask the same question once against the
 * conversation before it (K-798). A trailing user message alone comes off too.
 */
export function rewound(conversation: readonly AssistantMessage[]): AssistantMessage[] {
  const last = conversation[conversation.length - 1];
  if (!last) return [];
  return conversation.slice(0, last.role === "assistant" ? -2 : -1);
}

/** Take back the turn's unanswered question: a stop or an error leaves no dangling user message. */
export function withdrawn(conversation: readonly AssistantMessage[]): AssistantMessage[] {
  const last = conversation[conversation.length - 1];
  return last?.role === "user" ? conversation.slice(0, -1) : [...conversation];
}

/** True when roles go user, assistant, user, assistant, with no two of a kind in a row. */
export function alternates(conversation: readonly AssistantMessage[]): boolean {
  return conversation.every((message, index) =>
    index === 0 ? message.role === "user" : message.role !== conversation[index - 1]!.role,
  );
}
