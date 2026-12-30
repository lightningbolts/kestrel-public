// K-472: the cutoff flags' dashed lines ran through the Gantt's axis labels (Feb 2, Mar 2). A tick
// label now sits above the flags, on the header's own shade, and below the Today flag.
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
const rule = (sel: string) => [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)].find((m) => m[1]!.trim() === sel)?.[2] ?? "";
const z = (body: string) => Number(/z-index:\s*(\d+)/.exec(body)?.[1] ?? 0);

describe("the Gantt's axis labels", () => {
  it("draw over the cutoff flags on the header's shade", () => {
    const tick = rule(".gantt-tick");
    expect(tick).toMatch(/background: var\(--raised\)/);
    expect(z(tick)).toBeGreaterThan(z(rule(".gantt-cut-flag")));
  });

  it("stay under the Today flag", () => {
    expect(z(rule(".gantt-tick"))).toBeLessThan(z(rule(".gantt-today-flag")));
  });
});
