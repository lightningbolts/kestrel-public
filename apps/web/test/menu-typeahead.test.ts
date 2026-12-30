// Typing a letter on a menu (UI test 2026-11-25 review): with nothing chosen the search starts at
// the first option, and a key no option starts with, such as / for search, is left to the page.
import { describe, expect, it } from "vitest";
import { nextStartingWith } from "@/components/MenuSelect";

describe("menu typeahead", () => {
  it("starts at the first option when nothing is chosen, and finds nothing for /", () => {
    const options = [
      { value: "acme", label: "Acme" },
      { value: "atlas", label: "Atlas" },
      { value: "birch", label: "Birch" },
    ];
    expect(nextStartingWith(options, "a", -1)).toBe(0);
    expect(nextStartingWith(options, "A", 0)).toBe(1);
    expect(nextStartingWith(options, "a", 1)).toBe(0);
    expect(nextStartingWith(options, "/", -1)).toBe(-1);
  });
});
