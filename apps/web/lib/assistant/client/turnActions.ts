// The decisions behind Stop, Regenerate, and Edit and resend (K-798), kept out of the component so
// they are tested with no browser: which turn may be replaced, what the saved pair's DELETE does
// before the turn, what the composer gets, and what a stop keeps. The drawer supplies the calls.

export type ActionTurn = {
  question: string;
  answer: string;
  running: boolean;
};

export type ActionPhase = "ready" | "probing" | import("@/lib/assistant/client/turn").TurnErrorKind;

export type SendPlan = {
  question: string;
  /** The saved pair is taken back out, so the new answer replaces it and never stacks. */
  replace: boolean;
  /** The DELETE failed; the new answer carries the quiet save note. */
  saveNote: boolean;
};

/** The last finished turn, when there is one to replace. */
export function lastFinished(turns: readonly ActionTurn[], busy: boolean): ActionTurn | null {
  const last = turns[turns.length - 1];
  if (!last || busy || last.running || !last.answer) return null;
  return last;
}

/** Only the last finished turn can be regenerated, and only from a usable composer. */
export function canRegenerate(turns: readonly ActionTurn[], busy: boolean, phase: ActionPhase): ActionTurn | null {
  return phase === "ready" ? lastFinished(turns, busy) : null;
}

/**
 * Regenerate: take the last saved pair out first, then ask the same question again with the same
 * page and model choice. A failed DELETE still runs the turn, with the save note.
 */
export async function regeneratePlan(input: {
  turns: readonly ActionTurn[];
  busy: boolean;
  phase: ActionPhase;
  threadId: string | null;
  drop: (threadId: string) => Promise<boolean>;
}): Promise<SendPlan | null> {
  const last = canRegenerate(input.turns, input.busy, input.phase);
  if (!last) return null;
  const saveNote = input.threadId ? !(await input.drop(input.threadId)) : false;
  return { question: last.question, replace: true, saveNote };
}

/** Edit fills the composer with the last question and remembers the draft Esc restores. */
export function editPlan(
  turns: readonly ActionTurn[],
  busy: boolean,
  currentDraft: string,
): { question: string; restore: string } | null {
  const last = lastFinished(turns, busy);
  if (!last) return null;
  return { question: last.question, restore: currentDraft };
}

/** Sending an edited question drops the saved pair first, then replaces it. */
export async function editSubmitPlan(input: {
  editing: boolean;
  value: string;
  busy: boolean;
  phase: ActionPhase;
  threadId: string | null;
  drop: (threadId: string) => Promise<boolean>;
}): Promise<SendPlan | null> {
  const question = input.value.trim();
  if (!input.editing || !question || input.busy || input.phase !== "ready") return null;
  const saveNote = input.threadId ? !(await input.drop(input.threadId)) : false;
  return { question, replace: true, saveNote };
}

/** Stop keeps the text already streamed and never saves the turn. */
export function stoppedPatch(): { running: false; stopped: true } {
  return { running: false, stopped: true };
}

/** A turn is saved only when it finished; a stopped or failed turn is not. */
export function savesTurn(status: string): status is "done" {
  return status === "done";
}
