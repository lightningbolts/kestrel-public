/** Compare arguments by value, including nested query filters. */
export function callKey(name: string, value: unknown): string {
  if (Array.isArray(value)) return name + "[" + value.map((v) => callKey("", v)).join(",") + "]";
  if (value && typeof value === "object") return name + "{" + Object.entries(value)
    .sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => JSON.stringify(k) + ":" + callKey("", v)).join(",") + "}";
  return name + JSON.stringify(value);
}

export type FailureState = { failed: [string, string][]; consecutive: number; repeats?: number; reason: string; target?: string; pending?: { name: string; search: string; searched: boolean; retried: boolean } };
/**
 * How much failure a turn absorbs before it stops calling tools (K-844). The on-device model loops
 * on a failed call, so it stops after two failures in a row or one repeat (K-805). A model on the
 * reader's own key can recover from a missed id or a wrong filter on its own, so a keyed turn
 * stops only after four failures in a row or a second repeat of the same failed call.
 */
export type FailureLimits = { inARow: number; repeats: number };
export const ON_DEVICE_FAILURE_LIMITS: FailureLimits = { inARow: 2, repeats: 1 };
export const KEYED_FAILURE_LIMITS: FailureLimits = { inARow: 4, repeats: 2 };

export class FailedCalls {
  constructor(private readonly limits: FailureLimits = ON_DEVICE_FAILURE_LIMITS) {}
  private failed = new Map<string, string>();
  private repeats = 0;
  private consecutive = 0;
  stopped = false;
  reason = "";
  target = "requested record";
  snapshot(): FailureState { return { failed: [...this.failed], consecutive: this.consecutive, repeats: this.repeats, reason: this.reason, target: this.target, ...(this.pending ? { pending: { ...this.pending } } : {}) }; }
  restore(state?: FailureState) {
    if (!state) return;
    this.failed = new Map(state.failed); this.consecutive = state.consecutive; this.repeats = state.repeats ?? 0; this.reason = state.reason; this.target = state.target ?? "requested record";
    this.pending = state.pending ? { ...state.pending } : undefined;
    this.stopped = this.consecutive >= this.limits.inARow;
  }
  repeat(name: string, args: unknown): string | undefined {
    const reason = this.failed.get(callKey(name, args));
    if (!reason) return;
    if (++this.repeats >= this.limits.repeats) this.stopped = true;
    this.reason = reason;
    this.target = name.replace(/^(get|search|find)_/, "").replace(/_/g, " ");
    return "This call already failed: " + reason + ". Do not repeat it; answer with what you have or try a different tool.";
  }
  /**
   * K-810: a call that failed with "Call search_people … then use the id it returns", followed by
   * that search succeeding. "How has Chris Corry voted recently?" guessed a person_id, searched,
   * and then answered from the search without reading the votes.
   */
  private pending?: { name: string; search: string; searched: boolean; retried: boolean };
  record(name: string, args: unknown, ok: boolean, reason = "Record unavailable") {
    if (ok) {
      this.consecutive = 0; this.nudged = false;
      if (this.pending?.name === name) this.pending = undefined;
      else if (this.pending?.search === name) this.pending.searched = true;
      return;
    }
    const search = /\bCall ((?:search|list|find)_[a-z_]+)\b/.exec(reason)?.[1];
    if (search && search !== name && this.pending?.name !== name) this.pending = { name, search, searched: false, retried: false };
    this.target = name.replace(/^(get|search|find)_/, "").replace(/_/g, " ");
    this.reason = reason.replace(/[.\s]+$/, "");
    this.failed.set(callKey(name, args), this.reason);
    if (++this.consecutive >= this.limits.inARow) this.stopped = true;
  }
  private nudged = false;
  get recoverable() {
    return !this.stopped && !this.nudged && this.consecutive === 1 &&
      /\b(call|use|pass|provide|omit|search|try another|accepts|required)\b/i.test(this.reason);
  }
  /** One more turn to retry the failed call once the search it asked for has returned. */
  retry(): string | undefined {
    if (this.stopped || !this.pending?.searched || this.pending.retried) return;
    this.pending.retried = true;
    return `Your ${this.pending.name} call failed before the search. Call ${this.pending.name} again with the id ${this.pending.search} returned, then answer.`;
  }
  nudge(answer: string) {
    // K-805: "I will call get_bill again" is a plan, not an answer: the model gets one more turn.
    const gaveUp = /\b(can(?:not|['’]t| not)|could(?:n['’]t| not)|unable|don['’]t know)\b/i.test(answer);
    const onlyPlanned = /\b(I\s+will|I['’]ll|let me|I\s+need\s+to|I\s+should|I\s+am\s+going\s+to)\s+(call|try|use|search|look)\b/i.test(answer);
    if (!this.recoverable || !(gaveUp || onlyPlanned)) return;
    this.nudged = true;
    return "Follow the tool's instruction, then answer.";
  }
  get instruction() {
    return "Stop calling tools. Answer now using the records already read. Explain what could not be read and why. " + this.reason;
  }
  finish(answer: string) {
    const limitation = "I could not read the " + this.target + ". " + this.reason + ".";
    return answer.trim() ? answer.trim() + "\n\n" + limitation : limitation;
  }
}
