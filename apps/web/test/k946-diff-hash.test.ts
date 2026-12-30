// K-946: #change-N sets the current change from the address on load and on a hash change.
import { describe, expect, it } from "vitest";
import { changeFromHash } from "@/components/DiffView";

describe("the comparison's change from the address", () => {
  it("reads #change-3 as the third change", () => {
    expect(changeFromHash("#change-3", 25)).toBe(2);
    expect(changeFromHash("#change-1", 25)).toBe(0);
    expect(changeFromHash("#change-25", 25)).toBe(24);
  });

  it("ignores anything that is not a change in this comparison", () => {
    expect(changeFromHash("", 25)).toBe(-1);
    expect(changeFromHash("#diff", 25)).toBe(-1);
    expect(changeFromHash("#change-0", 25)).toBe(-1);
    expect(changeFromHash("#change-26", 25)).toBe(-1);
    expect(changeFromHash("#change-3x", 25)).toBe(-1);
  });
});
