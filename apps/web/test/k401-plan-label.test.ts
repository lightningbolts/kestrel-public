// K-401: the plan labels in PLAN_NAMES already end in "plan" ("Firm plan"), so a page that adds
// " plan" after one prints "Firm plan plan." Read every app and component source and refuse that.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { PLAN_NAMES } from "@/lib/data/menu";

const ROOT = join(__dirname, "..");

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx?$/.test(name) ? [path] : [];
  });
}

describe("K-401 plan label", () => {
  it("every plan label already says plan", () => {
    for (const label of Object.values(PLAN_NAMES)) expect(label).toMatch(/ plan$/);
  });

  it("no page adds another plan after a plan label", () => {
    const doubled: string[] = [];
    for (const file of [...sources(join(ROOT, "app")), ...sources(join(ROOT, "components"))]) {
      const text = readFileSync(file, "utf8");
      if (!text.includes("PLAN_NAMES")) continue;
      text.split("\n").forEach((line, i) => {
        if (/PLAN_NAMES\[[^\]]+\]\}? plan\b/.test(line) || /\{plan\} plan\b/.test(line)) {
          doubled.push(`${file.slice(ROOT.length + 1)}:${i + 1}`);
        }
      });
    }
    expect(doubled).toEqual([]);
  });
});
