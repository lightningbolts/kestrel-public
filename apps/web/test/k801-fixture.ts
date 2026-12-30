import { expect } from "vitest";
import { sourcesFrom } from "@/lib/assistant/client/view";
import type { AssistantChecks } from "@/lib/assistant/checks";

export const origin = "https://kestrel.test";
export const billVotes = {
  identifier: "HB 1960", title: "Renewable energy", source: origin + "/bills/wa/2025-2026/hb-1960",
  roll_calls: [
    { chamber: "House", voted_on: "2026-03-11", motion: "Final passage", counts: { Aye: 86, Nay: 9 },
      label: "House final passage, Mar 11, 2026: 86 Aye, 9 Nay", source: origin + "/votes/h",
      Nay: ["Corry", "Doglio", "Hill", "Jones", "Kim", "Lane", "Park", "Stone", "Walsh"] },
    { chamber: "Senate", voted_on: "2026-03-15", motion: "Final passage", counts: { Aye: 42, Nay: 6 },
      label: "Senate final passage, Mar 15, 2026: 42 Aye, 6 Nay", source: origin + "/votes/s",
      Nay: ["Adams", "Bell", "Chen", "Diaz", "Evans", "Fox"] },
  ],
};

export function checkGroups(answer: string, checks: AssistantChecks) {
  const [house, senate] = billVotes.roll_calls;
  const split = answer.indexOf(house!.label);
  expect(split).toBeGreaterThan(0);
  expect(answer.slice(0, split)).toContain(senate!.label);
  expect(answer.slice(0, split)).toContain(senate!.Nay.join(", "));
  expect(answer.slice(split)).toContain(house!.Nay.join(", "));
  expect(checks.ok).toBe(true);
  const saved = sourcesFrom(answer, checks, origin);
  expect(sourcesFrom(answer, checks, origin, [...saved, { href: "/votes/h/", label: "Roll call" }])).toEqual(saved);
  expect(sourcesFrom(answer + " [again](/votes/h/)", checks, origin).map(s => s.label)).toEqual([
    "HB 1960, Renewable energy", "Senate final passage, Mar 15, 2026", "House final passage, Mar 11, 2026",
  ]);
}
