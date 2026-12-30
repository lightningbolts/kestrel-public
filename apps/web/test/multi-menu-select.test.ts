// The multi-select menu's toggle rule (decision 0074): choices keep the reader's order, the "any"
// item clears them, and a choice past the limit is refused instead of pushing out an earlier one.
import { describe, expect, it } from "vitest";
import { toggleValue } from "@/components/MultiMenuSelect";
import { MAX_FILTER_VALUES } from "@/lib/filter-values";

describe("multi-select toggle", () => {
  it("adds a new value last, so the first choice stays first", () => {
    expect(toggleValue(["wa"], "or")).toEqual(["wa", "or"]);
    expect(toggleValue(["wa", "or"], "ak")).toEqual(["wa", "or", "ak"]);
  });

  it("removes a chosen value and keeps the others in order", () => {
    expect(toggleValue(["wa", "or", "ak"], "or")).toEqual(["wa", "ak"]);
  });

  it("clears every value on the any item", () => {
    expect(toggleValue(["wa", "or"], "")).toEqual([]);
  });

  it("refuses a value past the limit, and still lets one be removed", () => {
    const full = Array.from({ length: MAX_FILTER_VALUES }, (_, i) => `v${i}`);
    expect(toggleValue(full, "new")).toBeNull();
    expect(toggleValue(full, "v0")).toEqual(full.slice(1));
  });
});
