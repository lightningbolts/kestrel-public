// K-624: the home page's address search and lists sit between two full-width sections. They keep
// --section-gap above and below, so no line sits on a band's edge (owner screenshot, 2026-12-07;
// the sections are decision 0857's).
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

describe("the home page's lists between the bands (K-624)", () => {
  it("keep the section gap above and below, at every width", () => {
    const rules = [...siteCss().matchAll(/\.home-pad\s*\{([^}]*)\}/g)].map((m) => m[1]!.trim());
    expect(rules).toEqual(["padding: var(--section-gap) 0;"]);
  });
});
