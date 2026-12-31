// The browser's side of comparing the law on a topic (K-1082): the plan first, then the states, a few
// at a time, with the reader's saved key in X-AI-Key to Kestrel's own route only. A step another reader
// is running is asked for again until it is stored. One state's failure leaves that state unread and
// goes on; a problem with the key or the limit ends the run, because every other call would meet it too.
import type { SavedKey } from "@/lib/workspace-slots/client";
import type { LawStepResult } from "@/lib/workspace-slots/server";
import { TOGETHER } from "./cost";

export const AT_ONCE = 4;
/** How long each pause is when a provider limits the key, before the run gives up. Limits are counted by the minute, so all but the first outlast one. */
export const PAUSES = [15_000, 65_000, 65_000, 65_000] as const;
/** How often a step someone is running is asked for again: ten minutes, longer than a plan can take. A claim left behind is taken over well before. */
const BUSY = 200;
/** Other tries at one step. */
const TRIES = 12;
/** What a step for several states answers: each one's own result (K-1186). */
export type LawStatesResult = { status: "states"; states: Record<string, LawStepResult> };
export type LawStop = "key_rejected" | "provider_limited" | "limit_reached" | "refused" | "unreadable" | "no_law" | "too_few" | "unauthorized" | "failed" | "stopped";
/** Where the run is: the states being read now, those done, and whether the provider asked it to wait. */
export type LawProgress = { reading: string[]; read: string[]; failed: string[]; waiting: boolean };
export type LawRun = { ended: "done" | LawStop; read: string[]; failed: string[] };

type Options = {
  q: string;
  states: readonly string[];
  key: SavedKey;
  signal: AbortSignal;
  /** Read the states in groups that share their second look, for fewer requests (K-1186). */
  fewer?: boolean;
  onPlan?: () => void;
  onProgress?: (progress: LawProgress) => void;
  fetch?: typeof fetch;
  /** Waits between tries; a test passes one that does not wait. */
  wait?: (ms: number) => Promise<void>;
};

export async function compareLaw({ q, states, key, signal, fewer = false, onPlan, onProgress, ...o }: Options): Promise<LawRun> {
  const send = o.fetch ?? fetch;
  const wait = o.wait ?? ((ms: number) => new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => { clearTimeout(timer); resolve(); }, { once: true });
  }));
  const reading = new Set<string>();
  const read: string[] = [];
  const failed: string[] = [];
  /** Failed states whose latest failure was transient (provider_error or network/5xx), eligible for a second backed-off recovery pass. */
  const transient = new Set<string>();
  // The provider's limit is on the key, not on a state, so one pause holds every worker (K-1195).
  let pause: Promise<void> | null = null;
  /** Pauses begun so far, and those in a row with no answer after them. */
  let pauses = 0;
  let inRow = 0;
  /** Requests let out at once: one fewer after each pause, so a key that met its limit does not meet it every minute (K-1205). */
  let atOnce = fewer ? 1 : AT_ONCE;
  let stopped: LawStop | null = null;
  // Held to at every request, tries again among them: four that met the limit together would else all go out again together.
  let out = 0;
  let waiting: (() => void)[] = [];
  /** Waits for its turn; false when the run is over. */
  const seat = async (): Promise<boolean> => {
    for (;;) {
      if (signal.aborted || stopped) return false;
      if (pause) await pause;
      else if (out < atOnce) {
        out += 1;
        return true;
      } else await new Promise<void>((next) => waiting.push(next));
    }
  };
  const leave = () => {
    out -= 1;
    const next = waiting;
    waiting = [];
    next.forEach((go) => go());
  };
  /** Waits out the limit a call sent in pause `sent` met; false when waiting has not helped. */
  const rest = async (sent: number): Promise<boolean> => {
    if (!pause && sent === pauses) {
      if (inRow === PAUSES.length) return false;
      pauses += 1;
      pause = wait(PAUSES[inRow]!);
      inRow += 1;
      atOnce = Math.max(1, atOnce - 1);
      tell();
      await pause;
      pause = null;
      tell();
      return true;
    }
    await pause;
    return true;
  };
  let planned = false;
  // A failed state being read once more shows as being read.
  const tell = () => { if (planned) onProgress?.({ reading: [...reading], read: [...read], failed: failed.filter((abbr) => !reading.has(abbr)), waiting: pause !== null }); };
  /** Runs a step until it is answered. `body` is asked for anew each try: a group asks only for the states left. */
  const step = async (body: () => Record<string, unknown>, settle: (answer: LawStepResult | LawStatesResult) => LawStepResult = (a) => a as LawStepResult): Promise<LawStepResult | LawStop> => {
    let busy = 0;
    for (let tries = 0; tries < TRIES && busy < BUSY;) {
      if (!(await seat())) return "stopped";
      const sent = pauses;
      let res: Response;
      let answer: LawStepResult | null;
      try {
        res = await send("/api/topics/law", {
          method: "POST",
          headers: { "content-type": "application/json", "x-ai-key": key.key },
          body: JSON.stringify({ q, provider: key.provider, model: key.model, ...body() }),
          signal,
        });
        const got = res.ok ? ((await res.json().catch(() => null)) as LawStepResult | LawStatesResult | null) : null;
        answer = got && settle(got);
        // Said before the next request may go out, so none does once the run is over.
        if (answer) stopped ??= fatal(answer);
      } catch {
        return signal.aborted ? "stopped" : "failed";
      } finally {
        leave();
      }
      if (res.status === 401) return "unauthorized";
      // Kestrel's own rate limit, or the provider's: wait and ask again before giving up.
      if (res.status === 429 || (answer?.status === "failed" && answer.kind === "provider_limited")) {
        if (stopped) return stopped;
        tries += 1;
        if (!(await rest(sent))) return "provider_limited";
        continue;
      }
      if (sent === pauses) inRow = 0;
      if (!answer) return "failed";
      if (answer.status !== "busy") return answer;
      busy += 1;
      await wait(3_000);
    }
    return "failed";
  };
  const end = (ended: LawRun["ended"]): LawRun => ({ ended, read, failed });
  /** The reason to end the run, or null to go on. */
  const fatal = (r: LawStepResult | LawStop): LawStop | null => {
    if (typeof r === "string") return r === "failed" ? null : r;
    if (r.status === "refused") return "refused";
    if (r.status === "failed" && (r.kind === "key_rejected" || r.kind === "limit_reached")) return r.kind;
    return null;
  };

  const plan = await step(() => ({ step: "plan" }));
  const no = fatal(plan);
  if (no) return end(no);
  if (typeof plan === "string" || plan.status !== "done") return end(typeof plan !== "string" && plan.status === "failed" && (plan.kind === "unreadable" || plan.kind === "no_law" || plan.kind === "too_few") ? plan.kind : "failed");
  planned = true;
  onPlan?.();

  let queue = [...states];
  let size = fewer ? TOGETHER : 1;
  const worker = async (n: number) => {
    while (n < atOnce && !stopped) {
      const group = queue.splice(0, size);
      if (group.length === 0) return;
      const left = new Set(group);
      const over = (abbr: string, r: LawStepResult | LawStop) => {
        left.delete(abbr);
        reading.delete(abbr);
        const done = typeof r !== "string" && r.status === "done";
        const isTransient = r === "failed" || (typeof r !== "string" && r.status === "failed" && r.kind === "provider_error");
        if (done) inRow = 0;
        const at = failed.indexOf(abbr);
        if (done) {
          read.push(abbr);
          transient.delete(abbr);
        } else if (isTransient) transient.add(abbr);
        else transient.delete(abbr);
        if (done && at >= 0) failed.splice(at, 1);
        if (!done && at < 0) failed.push(abbr);
      };
      group.forEach((abbr) => reading.add(abbr));
      tell();
      const r = group.length === 1
        ? await step(() => ({ step: "state", state: group[0] }))
        : await step(() => ({ step: "states", states: [...left] }), (answer) => {
            if (answer.status !== "states") return answer;
            // Each state is settled by its own result; one still busy, or held back by the provider, is asked for again.
            let next: LawStepResult = { status: "done" };
            for (const abbr of [...left]) {
              const own = answer.states[abbr] ?? { status: "failed", kind: "unreadable" };
              const again = own.status === "busy" || (own.status === "failed" && own.kind === "provider_limited");
              if (!again && !fatal(own)) over(abbr, own);
              else if (fatal(own) || next.status === "done" || own.status === "failed") next = fatal(next) ? next : own;
            }
            tell();
            return next;
          });
      group.forEach((abbr) => reading.delete(abbr));
      const why = fatal(r);
      if (why) {
        stopped ??= why;
        return;
      }
      for (const abbr of [...left]) over(abbr, r);
      tell();
    }
  };
  const readAll = () => Promise.all(Array.from({ length: Math.min(atOnce, queue.length) }, (_, n) => worker(n)));
  await readAll();
  // Most failures are one bad reply, a transient 5xx, or one slow search: all failed states get one
  // single-state retry, and transient failures (provider_error or network/5xx) get a second pass after
  // a brief backoff so stragglers settle without a manual rerun (K-1205, K-1229).
  for (let pass = 0; pass < 2 && !stopped && !signal.aborted && failed.length > 0; pass += 1) {
    const next = pass === 0 ? [...failed] : failed.filter((abbr) => transient.has(abbr));
    if (next.length === 0) break;
    if (pass > 0) await wait(3_000);
    if (signal.aborted || stopped) break;
    queue = next;
    size = 1;
    await readAll();
  }
  return end(stopped ?? (signal.aborted ? "stopped" : "done"));
}
