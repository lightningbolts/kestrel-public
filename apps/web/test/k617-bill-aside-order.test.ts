// K-617 (owner, 2026-12-07): sponsors and related bills come first beside a bill. On the public page
// they sit beside the summary and Weigh in sits beside the history; in a workspace the positions
// come right after the sponsors, ahead of related bills and the rest.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const read = (p: string) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

describe("bill page side columns", () => {
  it("puts sponsors and related bills above Weigh in on the public page", () => {
    const page = read("app/(public)/bills/[state]/[session]/[id]/page.tsx");
    const sponsors = page.indexOf('aria-label="Sponsors and related bills"');
    expect(sponsors).toBeGreaterThan(0);
    expect(sponsors).toBeLessThan(page.indexOf('aria-label="Weigh in"'));
    expect(sponsors).toBeLessThan(page.indexOf('id="votes"'));
  });

  it("orders the workspace aside sponsors, positions, related, workspace, dates", () => {
    const page = read("app/w/[ws]/bills/[id]/page.tsx");
    const aside = page.slice(page.indexOf('<aside className="aside cards">'));
    const at = (s: string) => aside.indexOf(s);
    const order = ["<h3>Sponsors</h3>", "<h3>Positions</h3>", "<RelatedBillsBox", "<h3>In this workspace</h3>", "<h3>Dates</h3>"].map(at);
    expect(order.every((i) => i >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
  });
});
