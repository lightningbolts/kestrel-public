import { expect, it } from "vitest";
import { directionLabel, directionMatch } from "@/lib/policyDirection";

const bill = { topic: "short-term rentals", direction: "restricts", confidence: "high" } as const;

it("compares only clear changes on an already matched pair", () => {
  expect(directionLabel(bill)).toBe("Restricts: short-term rentals");
  expect(directionMatch(bill, { ...bill, topic: "Short-term   rentals", confidence: "medium" })).toBe("Same direction");
  expect(directionMatch(bill, { ...bill, direction: "expands" })).toBe("Opposite direction");
  // A matched pair is one subject, whatever words the model chose for each topic.
  expect(directionMatch(bill, { ...bill, topic: "vacation rental limits", direction: "expands" })).toBe("Opposite direction");
  const mixed = { ...bill, direction: "mixed" } as const;
  expect(directionLabel(mixed)).toBe("Mixed: short-term rentals");
  expect(directionMatch(mixed, bill)).toBeNull();
});

it("hides missing, low-confidence and neutral readings on either side", () => {
  for (const hidden of [null, { ...bill, confidence: "low" }, { ...bill, direction: "neutral" }] as const) {
    expect(directionLabel(hidden)).toBeNull();
    expect(directionMatch(hidden, bill)).toBeNull();
    expect(directionMatch(bill, hidden)).toBeNull();
  }
});
