import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { DEFAULT_DAILY_LIMIT, PLAN_DAILY_LIMITS, dailyLimit } from "@/lib/ai/server/store";

it("raises the daily limit with the plan", () => {
  expect(dailyLimit({}, null)).toBe(DEFAULT_DAILY_LIMIT);
  expect(dailyLimit({}, "public")).toBe(100);
  expect(dailyLimit({}, "advocate")).toBe(300);
  expect(dailyLimit({}, "team")).toBe(1000);
  expect(dailyLimit({}, "firm")).toBe(5000);
  expect(dailyLimit({}, "unknown")).toBe(DEFAULT_DAILY_LIMIT);
  expect(PLAN_DAILY_LIMITS.firm).toBeGreaterThan(PLAN_DAILY_LIMITS.team);
});

it("lets a set AI_DAILY_LIMIT override every plan", () => {
  expect(dailyLimit({ AI_DAILY_LIMIT: "0" }, "firm")).toBe(0);
  expect(dailyLimit({ AI_DAILY_LIMIT: "7" }, "public")).toBe(7);
  expect(dailyLimit({ AI_DAILY_LIMIT: "x" }, "team")).toBe(1000);
});

it("reads the best member plan, never a client guest's, inside the counting query", () => {
  const src = readFileSync("lib/ai/server/store.ts", "utf8");
  expect(src).toMatch(/m\.role <> 'guest' and w\.deleted_at is null/);
  expect(src).toMatch(/order by array_position\(array\['public', 'advocate', 'team', 'firm'\], w\.plan\) desc limit 1/);
  for (const file of ["lib/assistant/generation.ts", "lib/ai/server/generate.ts", "lib/ai/server/private.ts", "lib/ai/server/subject.ts"]) {
    expect(readFileSync(file, "utf8")).toMatch(/dailyLimit\(process\.env, used\.plan\)/);
  }
});
