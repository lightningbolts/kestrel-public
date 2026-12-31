"use client";
// The comparison a reader started on this page (K-1130). It lives beside the page's components, not in
// one: the first states to arrive turn the empty section into the map, which draws the button and its
// line anew, and a run held by the old one ended there. It stops when the reader leaves the topic.
import { compareLaw, type LawProgress, type LawRun } from "./run";
import type { SavedKey } from "@/lib/workspace-slots/client";
import { DONE_TAP, tap } from "@/lib/haptics";

export type LawPhase =
  | { kind: "idle" }
  | { kind: "planning"; states: string[] }
  | ({ kind: "reading"; states: string[]; /** Milliseconds a state has taken so far, all told. */ pace: number | null } & LawProgress)
  | { kind: "ended"; run: LawRun };

export const IDLE: LawPhase = { kind: "idle" };
/** Each this many states, the page is read again, so the map fills as they arrive. */
const REDRAW = 12;
/** States read before their pace says anything about the rest. */
const PACE_AFTER = 4;

type Live = { phase: LawPhase; stop: AbortController | null; watchers: Set<() => void>; redraw: () => void; /** Where the controls stood in the window as they were last taken away. */ top: number | null; /** The reader asked for fewer requests (K-1186). */ fewer: boolean };
const lives = new Map<string, Live>();
const live = (q: string): Live => {
  let l = lives.get(q);
  if (!l) lives.set(q, (l = { phase: IDLE, stop: null, watchers: new Set(), redraw: () => undefined, top: null, fewer: false }));
  return l;
};

export const lawPhase = (q: string): LawPhase => lives.get(q)?.phase ?? IDLE;
export const wantsFewer = (q: string): boolean => lives.get(q)?.fewer ?? false;
/** Kept beside the run, so the choice stays when the page draws the controls anew. */
export function askFewer(q: string, fewer: boolean): void {
  const l = live(q);
  if (l.stop) return;
  l.fewer = fewer;
  l.watchers.forEach((changed) => changed());
}
export const stopLaw = (q: string) => lives.get(q)?.stop?.abort();

export function watchLaw(q: string, changed: () => void, redraw: () => void): () => void {
  const l = live(q);
  l.watchers.add(changed);
  l.redraw = redraw;
  return () => {
    l.watchers.delete(changed);
    // The next controls take over in the same moment; none a moment later means the reader left.
    setTimeout(() => {
      if (l.watchers.size > 0) return;
      l.stop?.abort();
      if (lives.get(q) === l) lives.delete(q);
    }, 500);
  };
}

/** Controls leaving the page say where they stood, and those that follow them take the place once. */
export const leaveAt = (q: string, top: number) => { const l = lives.get(q); if (l?.stop) l.top = top; };
export const cameFrom = (q: string): number | null => {
  const l = lives.get(q);
  const top = l?.top ?? null;
  if (l) l.top = null;
  return top;
};

export async function startLaw(q: string, states: string[], key: SavedKey, compare: typeof compareLaw = compareLaw): Promise<void> {
  const l = live(q);
  if (l.stop) return;
  const own = new AbortController();
  l.stop = own;
  const show = (phase: LawPhase) => {
    l.phase = phase;
    l.watchers.forEach((changed) => changed());
  };
  let from = 0;
  let drawn = 0;
  tap();
  show({ kind: "planning", states });
  const run = await compare({
    q,
    states,
    key,
    signal: own.signal,
    fewer: l.fewer,
    onPlan: () => { from = performance.now(); tap(); },
    onProgress: (p) => {
      const n = p.read.length + p.failed.length;
      show({ kind: "reading", states, pace: n >= PACE_AFTER ? (performance.now() - from) / n : null, ...p });
      if (p.read.length >= drawn + REDRAW) {
        drawn = p.read.length;
        l.redraw();
      }
    },
  });
  l.stop = null;
  show({ kind: "ended", run });
  if (run.ended !== "stopped") tap(DONE_TAP);
  if (run.read.length > 0 && l.watchers.size > 0) l.redraw();
}
