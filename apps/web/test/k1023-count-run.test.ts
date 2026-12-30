import { describe, expect, it } from "vitest";
import { countRun } from "@/components/landing/motion";

// K-1023: the home page's count of the year slows to a stop instead of stopping at full speed.
describe("the year's count", () => {
  const FRAMES = 570; // 9.5 s at 60 frames a second
  const steps = Array.from({ length: FRAMES }, (_, i) => countRun((i + 1) / FRAMES) - countRun(i / FRAMES));

  it("runs from nothing to the whole year, never backwards, and holds outside its time", () => {
    expect(countRun(-1)).toBe(0);
    expect(countRun(0)).toBe(0);
    expect(countRun(1)).toBe(1);
    expect(countRun(2)).toBe(1);
    expect(Math.min(...steps)).toBeGreaterThan(0);
  });

  it("slows on every frame of its second half, to almost nothing at the end", () => {
    for (let i = FRAMES / 2; i < FRAMES; i++) expect(steps[i]!).toBeLessThan(steps[i - 1]!);
    expect(steps[FRAMES - 1]!).toBeLessThan(Math.max(...steps) / 50);
  });
});
