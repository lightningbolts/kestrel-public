// K-971 (decision 0868): calm hover on the home and organization pages. The easing, hold and reach
// helpers run here on a fake clock; the real frames are recorded in Chrome (see the pull request).
import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { ghostOut } from "@/lib/menuExit";
import { EASE_MS, HOLD_MS, approach, latch, reach } from "@/components/landing/motion";

/** Nodes on a line, 40 px apart, so there is a gap wider than both reaches between neighbours. */
const X = [0, 40, 80, 120];
const dist = (px: number) => X.map((x) => Math.abs(x - px));

/** The pointer, the latch and a clock, stepped like the drawing loop does. */
function run(frameMs = 1000 / 60) {
  const grip = latch<number>();
  let now = 0;
  return {
    grip,
    at(px: number) {
      const { want, keep } = reach(dist(px), grip.held);
      return grip.update(now, want, keep);
    },
    tick(px: number, ms: number) {
      const seen: (number | null)[] = [];
      for (let t = 0; t < ms; t += frameMs) {
        now += frameMs;
        seen.push(this.at(px));
      }
      return seen;
    },
    sweep(from: number, to: number, speed: number) {
      const seen: (number | null)[] = [];
      const ms = Math.abs(to - from) / speed;
      for (let t = 0; t < ms; t += frameMs) {
        now += frameMs;
        seen.push(this.at(from + ((to - from) * t) / ms));
      }
      return seen;
    },
  };
}

describe("easing", () => {
  it("moves a unit in EASE_MS whatever the frame rate", () => {
    for (const hz of [30, 60, 120, 240]) {
      const dt = 1000 / hz;
      let v = 0;
      let ms = 0;
      while (v < 1) {
        v = approach(v, 1, dt);
        ms += dt;
      }
      expect(ms).toBeGreaterThanOrEqual(EASE_MS);
      expect(ms).toBeLessThan(EASE_MS + dt + 1e-6);
    }
  });

  it("never moves more than one frame's share, and settles exactly on its goal", () => {
    const dt = 1000 / 60;
    let v = 0.3;
    let busy = 0;
    for (let i = 0; i < 60; i++) {
      const next = approach(v, i < 30 ? 1 : 0.3, dt);
      expect(Math.abs(next - v)).toBeLessThanOrEqual(dt / EASE_MS + 1e-12);
      busy += next === (i < 30 ? 1 : 0.3) ? 0 : 1;
      v = next;
    }
    expect(v).toBe(0.3);
    expect(busy).toBeGreaterThan(0);
    // At rest it reports the goal itself, so a drawing loop can see nothing moves and stop.
    expect(approach(1, 1, dt)).toBe(1);
  });

  it("a frame after a long stall moves no further than the figure's 50 ms cap allows", () => {
    expect(approach(0, 1, 50)).toBeCloseTo(50 / EASE_MS, 9);
  });
});

describe("reach", () => {
  it("picks up within 18 px and not beyond", () => {
    expect(reach(dist(40 + 17), null).want).toBe(1);
    expect(reach(dist(40 + 19), null).want).toBeNull();
  });

  it("lets go only beyond 28 px", () => {
    expect(reach(dist(40 + 27), 1).keep).toBe(true);
    expect(reach(dist(40 + 29), 1).keep).toBe(false);
  });

  it("jittering across the 18 px edge never changes what is held", () => {
    const g = run();
    g.at(40);
    const seen = new Set<number | null>();
    for (let i = 0; i < 200; i++) seen.add(g.tick(40 + (i % 2 ? 17.5 : 18.5), 17)[0]!);
    expect([...seen]).toEqual([1]);
  });

  it("switches only when another node is clearly nearer", () => {
    // Held node 1; the pointer at x = 66 is 26 from node 1 and 14 from node 2: nearer by 12, over the 6 px margin.
    expect(reach(dist(66), 1).want).toBe(2);
    // At x = 62: 22 from node 1 and 18 from node 2, nearer by only 4: stay.
    expect(reach(dist(62.5), 1).want).toBeNull();
    // Held node 2, at x = 63: 17 from node 2... the held node is its own pick.
    expect(reach(dist(63), 2).want).toBe(2);
  });
});

describe("what the map's pointer holds", () => {
  it("moves at once to a neighbouring state, whatever state it held before", () => {
    const g = latch<string>();
    g.update(0, "ri", false);
    expect(g.update(16, "ct", false)).toBe("ct");
    expect(g.update(33, "ma", false)).toBe("ma");
    expect(g.pending).toBe(false);
  });

  it("ends on empty map after the hold, and reports the wait until then", () => {
    const g = latch<string>();
    g.update(0, "ri", false);
    expect(g.update(10, null, false)).toBe("ri");
    expect(g.pending).toBe(true);
    expect(g.update(10 + HOLD_MS - 1, null, false)).toBe("ri");
    expect(g.update(10 + HOLD_MS, null, false)).toBeNull();
    expect(g.pending).toBe(false);
  });

  it("a border sliver shorter than the hold does not let go", () => {
    const g = latch<string>();
    g.update(0, "ri", false);
    g.update(16, null, false);
    expect(g.update(50, "ct", false)).toBe("ct");
    expect(g.pending).toBe(false);
  });
});

describe("hold", () => {
  it("lets go only after HOLD_MS of nothing near", () => {
    const g = run();
    g.at(40);
    const seen = g.tick(100, 400); // 60 px from node 1 and 20 from node 2... out of both pick-ups? 100 is 20 from 80 and 20 from 120.
    expect(seen[0]).toBe(1);
    const gone = seen.findIndex((s) => s === null);
    expect(gone * (1000 / 60)).toBeGreaterThanOrEqual(HOLD_MS - 1000 / 60);
    expect(gone * (1000 / 60)).toBeLessThanOrEqual(HOLD_MS + 2 * (1000 / 60));
  });

  it("crossing the gap from A to B never lets go, at walking and at hurried speeds", () => {
    for (const speed of [0.25, 0.5, 1, 2]) {
      const g = run();
      g.at(40);
      const seen = g.sweep(40, 120, speed);
      expect(seen).not.toContain(null);
      expect(seen.at(-1)).toBe(3);
      // Only forward steps: 1, then 2, then 3 (it may skip a node, never go back).
      const steps = seen.filter((v, i) => v !== seen[i - 1]);
      expect(steps).toEqual([...steps].sort());
    }
  });

  it("a stall in the gap keeps the node until HOLD_MS, and arriving at B cancels the let-go", () => {
    const g = run();
    g.at(40);
    g.tick(60.5, 100); // 20.5 from both, under the hold
    expect(g.grip.held).toBe(1);
    expect(g.grip.pending || g.grip.held === 1).toBe(true);
    g.tick(80, 20);
    expect(g.grip.held).toBe(2);
    expect(g.grip.pending).toBe(false);
  });

  it("leaving the figure (set) lets go at once, and a touch can hold with no pointer", () => {
    const g = run();
    g.grip.set(2);
    expect(g.grip.held).toBe(2);
    g.grip.set(null);
    expect(g.grip.held).toBeNull();
  });

  it("reports pending only while a let-go waits, so the loop can stop after it", () => {
    const g = run();
    g.at(40);
    expect(g.grip.pending).toBe(false);
    g.tick(200, HOLD_MS / 2);
    expect(g.grip.pending).toBe(true);
    g.tick(200, HOLD_MS * 2);
    expect(g.grip.held).toBeNull();
    expect(g.grip.pending).toBe(false);
  });
});

describe("the figure's drawing loop", () => {
  const src = readFileSync("components/landing/BillLinks.tsx", "utf8");

  it("eases every emphasis by time, and no longer switches hover in one frame", () => {
    expect(src).toContain("approach(a[i]!, goal, dt)");
    expect(src).not.toMatch(/c\.globalAlpha = related\(i\)/);
    expect(src).not.toContain("at(e, 18)");
  });

  it("stops asking for frames when nothing moves, and keeps no React state per frame", () => {
    expect(src).toMatch(/if \(p !== t \|\| \(hover < 0 && sway !== swayTo\) \|\| busy \|\| fading \|\| grip\.pending\) kick\(\);\s*else last = 0;/);
    expect(src).not.toContain("useState");
  });

  it("freezes the sway while a node is held", () => {
    expect(src).toMatch(/if \(hover < 0\) \{\s*swayTo = /);
  });

  it("shows the tip only for text that is not drawn", () => {
    expect(src).toContain("hover >= 0 && !done.has(hover)");
    expect(src).toMatch(/if \(l2 \|\| !big\) done\.add\(i\)/);
  });

  it("the map holds and eases its outline the same way", () => {
    const map = readFileSync("components/landing/YearMap.tsx", "utf8");
    expect(map).toContain("latch<string>()");
    expect(map).toContain("s.ring");
  });

  // The review of K-971: the highlighted state is the one a click opens, it ends on empty map, and the
  // map never moves under a resting pointer without looking again.
  it("the map takes the state under the pointer at once and keeps no retention area for the last one", () => {
    const map = readFileSync("components/landing/YearMap.tsx", "utf8");
    expect(map).toContain("grip.update(now, clock < CAMERA_MS || !ptr.over ? null : at(ptr), false)");
    expect(map).not.toContain("isPointInStroke");
  });

  it("the map asks for the frame that ends a let-go, also under reduced motion", () => {
    const map = readFileSync("components/landing/YearMap.tsx", "utf8");
    expect(map).toMatch(/if \(grip\.pending\) kick\(\);/);
    expect(map).toContain("grip.pending;");
  });

  it("the map stops turning while a state is held, and looks again after every drawn frame", () => {
    const map = readFileSync("components/landing/YearMap.tsx", "utf8");
    expect(map).toContain("yawTo = hover === null ? yawGoal : yaw;");
    expect(map).toMatch(/draw\(camera\(clamp\(clock \/ CAMERA_MS\)\), clamp\(clock \/ 2400\)\);\s*\/\/[^\n]*\n\s*probe\(now\);/);
  });

  it("a click opens what is highlighted, also during the short hold in a gap", () => {
    const map = readFileSync("components/landing/YearMap.tsx", "utf8");
    expect(map).toContain("const key = at(e) ?? hover;");
  });

  it("the figure looks again at a resting pointer after its last step", () => {
    expect(src).toMatch(/const was = hover;\s*if \(mouse\) choose\(now\);\s*if \(hover !== was\) kick\(\);/);
  });
});

describe("a header menu that closes while it fades in", () => {
  it("leaves its fading copy at the opacity and offset it had, not at full brightness", async () => {
    vi.stubGlobal("window", { matchMedia: () => ({ matches: false }), getComputedStyle: () => ({ opacity: "0.41", transform: "matrix(1, 0, 0, 1, 0, -2.4)" }) });
    const style: Record<string, string> = {};
    const ghost = { removeAttribute() {}, setAttribute() {}, addEventListener() {}, remove() {}, querySelectorAll: () => [], style };
    const inserted: unknown[] = [];
    const parent = { isConnected: true, insertBefore: (n: unknown) => void inserted.push(n) };
    const el = { isConnected: true, parentNode: parent, nextSibling: null, cloneNode: () => ghost };
    ghostOut(el as unknown as HTMLElement);
    el.isConnected = false;
    await Promise.resolve();
    expect(inserted).toEqual([ghost]);
    expect(style).toEqual({ opacity: "0.41", transform: "matrix(1, 0, 0, 1, 0, -2.4)" });
    vi.unstubAllGlobals();
  });
});

describe("the page's other hovers", () => {
  const css = readFileSync("app/(public)/landing.css", "utf8");
  it("a quiet link's underline and a figure link's thickness arrive over 120 ms", () => {
    expect(css).toContain(".landing .k-quiet { text-decoration: underline transparent; transition: text-decoration-color 120ms var(--ease); }");
    expect(css).toContain(":where(.landing a:not([class]), .landing a.fig) { transition: text-decoration-thickness 120ms var(--ease); }");
  });
});
