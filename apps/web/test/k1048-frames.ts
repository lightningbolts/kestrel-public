// K-1048 (decision 0915): a frame check for parts that open, swap, or close in place. It records a
// marker's place on the page (its top plus the window's scroll, so a smooth scroll does not count)
// in every animation frame while something happens in real, hydrated components in headless Chrome
// (k433-chrome.ts), and names each way the marker failed to move once: a step back against its
// direction of more than 1 px, or more than a third of the whole distance in the first frame (a
// jump). Any browser test can use it: bundle an entry with `bundle`, open a page that runs it, and
// pass `record`'s frames to `oneMove`.
import { realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { REVEAL_EASE, REVEAL_MS } from "@/lib/reveal";
import type { Browser } from "./k433-chrome";

const WEB = join(__dirname, "..");
const req = createRequire(realpathSync(createRequire(import.meta.url).resolve("vitest/package.json")));
/** The slice of esbuild's API used here (esbuild comes with vite, so apps/web has no types for it). */
type Esbuild = { build(options: Record<string, unknown>): Promise<{ outputFiles: { text: string }[] }> };
const esbuild = createRequire(realpathSync(req.resolve("vite/package.json")))("esbuild") as Esbuild;

/**
 * Bundles `entry` (TSX that may import from `@/`) for the browser as one script. `next/link` becomes
 * a plain link, since there is no Next router in the test page. Each module in `stubs` (a server
 * action module a component imports, for example) becomes one whose every export is a function that
 * answers nothing, as Next swaps it for references in the browser.
 */
export async function bundle(entry: string, { stubs = [] as string[] } = {}): Promise<string> {
  const stubbed = new RegExp(`^(${stubs.map((x) => x.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&")).join("|") || "k1048-no-stub"})$`);
  const out = await esbuild.build({
    stdin: { contents: entry, resolveDir: WEB, loader: "tsx" },
    bundle: true,
    write: false,
    format: "iife",
    platform: "browser",
    jsx: "automatic",
    // A part may import its own stylesheet; the page the script runs in has the site's already.
    loader: { ".css": "empty" },
    logLevel: "silent",
    define: { "process.env.NODE_ENV": '"production"' },
    plugins: [
      {
        name: "next-link",
        setup(b: { onResolve: (o: object, f: () => object) => void; onLoad: (o: object, f: (a: { path: string }) => object) => void }) {
          b.onResolve({ filter: /^next\/link$/ }, () => ({ path: "next-link", namespace: "k1048" }));
          b.onResolve({ filter: stubbed }, () => ({ path: "stub", namespace: "k1048" }));
          b.onLoad({ filter: /.*/, namespace: "k1048" }, (a: { path: string }) => ({
            contents:
              a.path === "stub"
                ? // esbuild copies a module's own names and keeps its prototype, so the names are answered there.
                  "module.exports = Object.create(new Proxy({}, { get: (_, k) => (typeof k !== 'string' || k === 'then' || k === '__esModule' ? undefined : async () => undefined) }));"
                : `import { createElement } from "react"; export default function Link({ href, prefetch, ...rest }) { return createElement("a", { href, ...rest }); } export const useLinkStatus = () => ({ pending: false });`,
            loader: "js",
            resolveDir: WEB,
          }));
        },
      },
    ],
  });
  return out.outputFiles[0]!.text;
}

/**
 * One sample: milliseconds from the act to the frame, by the frame's own clock (the one animations run
 * on, so a frame that runs late still has the time it shows), and the marker's top on the page in CSS px.
 */
export type Frame = { t: number; y: number };

const RECORDER = `window.k1048Record = (selector, ms, act) => new Promise((done) => {
  const at = () => { const e = document.querySelector(selector); return e ? e.getBoundingClientRect().top + scrollY : NaN; };
  const frames = [{ t: 0, y: at() }];
  act();
  const t0 = performance.now();
  let started = false, spent = 0;
  const tick = (now) => {
    const t = now - t0;
    // A stall counts as two frames, so it never uses up the record before the motion is drawn.
    spent += Math.min(Math.max(t - frames.at(-1).t, 0), 34);
    frames.push({ t, y: at() });
    if (!started && Math.abs(frames.at(-1).y - frames[0].y) > 0.5) { started = true; spent = 0; }
    if (spent < ms) requestAnimationFrame(tick); else done(frames);
  };
  requestAnimationFrame(tick);
})`;

/**
 * Runs `act` (page script) and records `selector`'s place on the page in every frame for `ms` from
 * where it starts to move, or from the act when it does not. The first frame is taken just before the act.
 */
export async function record(browser: Browser, selector: string, act: string, ms = 600): Promise<Frame[]> {
  await browser.evaluate(RECORDER);
  return browser.evaluate<Frame[]>(`window.k1048Record(${JSON.stringify(selector)}, ${ms}, () => { ${act} })`);
}

/** The time of the last frame before the marker moved: its motion starts there, however late a busy machine made it. */
export function startOf(frames: Frame[]): number {
  const i = frames.findIndex((f) => Math.abs(f.y - frames[0]!.y) > 0.5);
  return i < 1 ? 0 : frames[i - 1]!.t;
}

/** One frame at 60 a second. */
const FRAME = 1000 / 60;
/** How many frames' time passed between two samples: 1, or more where the machine dropped some. */
export const framesIn = (ms: number): number => Math.max(1, ms / FRAME);

/** How much of its way the shared motion (REVEAL_EASE over REVEAL_MS) has gone after `ms`. */
function gone(ms: number): number {
  const [x1, y1, x2, y2] = REVEAL_EASE.match(/[\d.]+/g)!.map(Number) as [number, number, number, number];
  const at = (s: number, a: number, b: number) => 3 * (1 - s) ** 2 * s * a + 3 * (1 - s) * s * s * b + s ** 3;
  const x = Math.min(Math.max(ms / REVEAL_MS, 0), 1);
  let [lo, hi] = [0, 1];
  for (let i = 0; i < 40; i++) {
    const mid = (lo + hi) / 2;
    if (at(mid, x1, x2) < x) lo = mid;
    else hi = mid;
  }
  return at(lo, y1, y2);
}
/** The largest part of its way the shared motion covers in any `ms` of it. */
export function reach(ms: number): number {
  let most = 0;
  for (let t = 0; t < REVEAL_MS; t += 4) most = Math.max(most, gone(t + ms) - gone(t));
  return most;
}

/** Page script: the animations of parts that come and go (Grow and Unfold), running or held. */
const MOVING = `document.getAnimations().filter((a) => /^k-(grow|shrink|unfold|fold)$/.test(a.animationName))`;
/** True in the page while any part comes or goes. */
export const isMoving = `${MOVING}.length > 0`;

/**
 * Runs `act` and holds the motions it starts `ms` in, however busy the machine is; one already going is
 * left alone. What comes next in the page starts with `GO_ON`, which lets them all run on from there.
 */
export async function holdAt(browser: Browser, act: string, ms: number): Promise<void> {
  await browser.evaluate(`new Promise((done, fail) => {
    const t0 = performance.now(), had = new Set(${MOVING});
    ${act}
    const look = () => {
      const moving = ${MOVING}.filter((a) => !had.has(a));
      if (moving.length === 0) return performance.now() - t0 > 10000 ? fail(new Error("nothing moved")) : requestAnimationFrame(look);
      moving.forEach((a) => { a.pause(); a.currentTime = ${ms}; });
      done(true);
    };
    look();
  })`);
}
export const GO_ON = `${MOVING}.forEach((a) => a.play());`;

/**
 * `selector`'s place at exact times of the motion `act` starts, with every animation held, so what is
 * seen does not hang on when a frame happens to fall. The first is just before the act. Times are ms.
 */
export async function stills(browser: Browser, selector: string, act: string, times: number[]): Promise<Frame[]> {
  return browser.evaluate<Frame[]>(`new Promise((done, fail) => {
    const y = () => document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect().top + scrollY;
    const out = [{ t: 0, y: y() }];
    const t0 = performance.now();
    ${act}
    const look = () => {
      const moving = ${MOVING};
      if (moving.length === 0) return performance.now() - t0 > 10000 ? fail(new Error("nothing moved")) : requestAnimationFrame(look);
      moving.forEach((a) => a.pause());
      for (const t of ${JSON.stringify(times)}) { moving.forEach((a) => (a.currentTime = t)); out.push({ t, y: y() }); }
      moving.forEach((a) => a.play());
      done(out);
    };
    look();
  })`);
}

/**
 * Every way the marker failed to move once, in words; empty when it went straight from where it
 * was to where it ended. `still` says it should not have moved at all (then any move over 1 px is a
 * fault).
 */
export function oneMove(frames: Frame[], { still = false } = {}): string[] {
  const ys = frames.map((f) => f.y);
  if (ys.some((y) => Number.isNaN(y))) return ["the marker was not on the page in every frame"];
  const from = ys[0]!;
  const to = ys.at(-1)!;
  const total = to - from;
  const faults: string[] = [];
  const path = () => ys.map((y) => Math.round(y)).filter((y, i, a) => i === 0 || y !== a[i - 1]).join(" → ");
  if (still || Math.abs(total) <= 1) {
    const far = Math.max(...ys.map((y) => Math.abs(y - from)));
    if (far > 1) faults.push(`moved ${Math.round(far)} px and came back (${path()})`);
    return faults;
  }
  const dir = Math.sign(total);
  // Against its direction: anywhere it falls back more than 1 px from the furthest it had got.
  let best = from;
  for (let i = 1; i < ys.length; i++) {
    const y = ys[i]!;
    if ((y - best) * dir > 0) best = y;
    else if ((best - y) * dir > 1) {
      faults.push(`moved ${Math.round(Math.abs(best - y))} px against its direction at ${Math.round(frames[i]!.t)} ms (${path()})`);
      break;
    }
  }
  // Overshoot past where it ended counts the same: it had to come back.
  const step = ys[1]! - from;
  if (Math.abs(step) > Math.abs(total) / 3 + 1) faults.push(`covered ${Math.round(Math.abs(step))} of ${Math.round(Math.abs(total))} px in the first frame (${path()})`);
  return faults;
}
