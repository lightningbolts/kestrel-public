// Shared pieces of the landing pages' scripted demos (decision 0857).

export const clamp = (v: number, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
export const mix = (a: number, b: number, t: number) => a + (b - a) * t;
export const easeInOut = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
/** A count's run: a soft start, its quickest a third of the way in, then slower and slower to a stop. */
export const countRun = (t: number) => 1 - Math.pow(1 - Math.pow(clamp(t), 1.4), 1.8);

export const prefersStill = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export type Point = [number, number];

/** Sizes a canvas to its box at the screen's density (capped), clears it, and gives its size. */
export function fitCanvas(cv: HTMLCanvasElement, x: CanvasRenderingContext2D): Point {
  const w = cv.clientWidth;
  const h = cv.clientHeight;
  const d = Math.min(w < 600 ? 1.75 : 2, window.devicePixelRatio || 1);
  const pw = Math.round(w * d);
  const ph = Math.round(h * d);
  if (cv.width !== pw || cv.height !== ph) {
    cv.width = pw;
    cv.height = ph;
  }
  x.setTransform(d, 0, 0, d, 0, 0);
  x.clearRect(0, 0, w, h);
  return [w, h];
}

/** One animation frame at a time, and none after stop(): each demo asks again only while it moves. */
export function frameLoop(frame: (now: number) => void) {
  let id = 0;
  let stopped = false;
  return {
    ask() {
      if (id || stopped) return;
      id = requestAnimationFrame((now) => {
        id = 0;
        frame(now);
      });
    },
    stop() {
      stopped = true;
      cancelAnimationFrame(id);
    },
  };
}

// Calm hover (decision 0868): emphasis eases, a held target waits before it lets go, and a target is
// picked up nearer than it is let go.
export const EASE_MS = 140;
export const HOLD_MS = 120;
export const REACH = { pick: 18, drop: 28, margin: 6 };

/** Moves v towards goal by at most dt / ms of a unit, so the speed is the same at 60 and 120 Hz. */
export function approach(v: number, goal: number, dt: number, ms = EASE_MS) {
  const step = dt / ms;
  return Math.abs(goal - v) <= step ? goal : v + Math.sign(goal - v) * step;
}

/**
 * Given each candidate's distance from the pointer and the one held now: `want` is the candidate to
 * take now (inside the pick-up reach, and clearly nearer than the held one), `keep` says the held one
 * is still inside the let-go reach.
 */
export function reach(dist: number[], held: number | null) {
  let best = -1;
  let near = Infinity;
  dist.forEach((d, i) => {
    if (d < near) {
      near = d;
      best = i;
    }
  });
  const mine = held === null ? Infinity : dist[held] ?? Infinity;
  const want = near < REACH.pick && (held === null || best === held || near < mine - REACH.margin) ? best : null;
  return { want: want === null ? null : want, keep: mine <= REACH.drop };
}

/** What the pointer holds: it changes at once to a new target, and lets go only after `holdMs` of nothing. */
export function latch<T>(holdMs = HOLD_MS) {
  let held: T | null = null;
  let since = -1;
  return {
    get held() {
      return held;
    },
    /** A let-go is waiting, so the caller must ask for another frame. */
    get pending() {
      return since >= 0;
    },
    update(now: number, want: T | null, keep: boolean): T | null {
      if (want !== null) {
        held = want;
        since = -1;
      } else if (held !== null) {
        if (keep) since = -1;
        else if (since < 0) since = now;
        else if (now - since >= holdMs) {
          held = null;
          since = -1;
        }
      }
      return held;
    },
    set(to: T | null) {
      held = to;
      since = -1;
    },
  };
}
