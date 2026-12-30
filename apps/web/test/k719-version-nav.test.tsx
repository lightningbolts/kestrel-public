// K-719, decision 0698: a reader inside "What changed" switches version pairs without scrolling
// back to the top. The step pager rides in the comparison's sticky toolbar, a second Versions rail
// sits beside the comparison on a wide screen, and every step control is marked so a pick made
// there puts the new comparison's start under the toolbar. Pure renders, no database.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { VersionDiff } from "@/components/VersionDiff";
import { VersionPath } from "@/components/VersionPath";
import type { Version, VersionDiff as Diff } from "@/lib/data/versions";

const v = (id: string): Version => ({
  id,
  label: id.toUpperCase(),
  note: null,
  versionDate: null,
  url: `https://example.test/${id}.pdf`,
  pageCount: 1,
  hasText: true,
  fromScan: false,
});
const versions = ["a", "b", "c", "d"].map(v);
const pairOf = (from: string, to: string): [Version, Version] => [
  versions.find((x) => x.id === from)!,
  versions.find((x) => x.id === to)!,
];
const diff = (from: string, to: string, hunks = 2): Diff => ({
  fromId: from,
  toId: to,
  wordsAdded: hunks,
  wordsRemoved: hunks,
  hunks: Array.from({ length: hunks }, () => ({ segments: [["+", "word"]], old_at: null, new_at: null })),
  createdAt: new Date("2026-11-01T00:00:00Z"),
});
const steps = [
  { fromId: "a", toId: "b", wordsAdded: 35, wordsRemoved: 6 },
  { fromId: "b", toId: "c", wordsAdded: 0, wordsRemoved: 0 },
  { fromId: "c", toId: "d", wordsAdded: 3, wordsRemoved: 1 },
];

function renderDiff(from: string, to: string, d: Diff | null) {
  return renderToStaticMarkup(
    <VersionDiff href="/t" versions={versions} pair={pairOf(from, to)} diff={d} summaries={[]} queued={false} stored={steps} />,
  );
}

describe("the step pager inside the comparison", () => {
  it("rides in the sticky toolbar when there are changes to read", () => {
    const html = renderDiff("a", "b", diff("a", "b"));
    const bar = html.indexOf('class="diff-bar"');
    const pager = html.indexOf('aria-label="Steps between versions"');
    expect(bar).toBeGreaterThan(0);
    expect(pager).toBeGreaterThan(bar);
    // Only one step pager on the page, so the two never disagree.
    expect(html.match(/aria-label="Steps between versions"/g)).toHaveLength(1);
    expect(html).toContain("Step 1 of 3");
    expect(html).toContain('?from=b&amp;to=c#diff">Next step<span class="link-pending"');
    // The pick is marked as made inside the comparison.
    expect(html.slice(bar, pager)).toContain("data-diff-step");
  });

  it("stays at the top of the panel when the step has no changes to scroll", () => {
    const html = renderDiff("b", "c", diff("b", "c", 0));
    expect(html).not.toContain('class="diff-bar"');
    expect(html).toContain("Step 2 of 3");
    expect(html).toMatch(/data-diff-step[^>]*><nav class="pager step-nav" aria-label="Steps between versions">/);
  });

  it("keeps the J and K keys and the change pager", () => {
    const html = renderDiff("a", "b", diff("a", "b"));
    expect(html).toContain("<kbd>J</kbd> next, <kbd>K</kbd> previous");
    expect(html).toContain("Next change");
  });
});

describe("the Versions rail beside the comparison", () => {
  const rail = (inPlace: boolean) =>
    renderToStaticMarkup(
      <VersionPath
        href="/t"
        versions={versions}
        shown={versions[3]!}
        pair={pairOf("b", "c")}
        steps={steps}
        keep={{ version: null, from: "b", to: "c" }}
        inPlace={inPlace}
      />,
    );

  it("marks the pair shown, and every step link opens the comparison", () => {
    const html = rail(true);
    expect(html.match(/<li class="vp-step" aria-current="true">/g)).toHaveLength(1);
    expect(html).toMatch(/<li class="vp-step" aria-current="true"><a [^>]*href="\/t\?from=b&amp;to=c#diff"/);
    for (const s of steps) expect(html).toContain(`?from=${s.fromId}&amp;to=${s.toId}#diff`);
  });

  it("marks its step picks as made inside the comparison, and the top rail's not", () => {
    expect(rail(true)).toMatch(/^<nav[^>]*data-diff-step/);
    expect(rail(false)).not.toContain("data-diff-step");
  });
});

describe("the text page", () => {
  const page = readFileSync(join(__dirname, "../app/(public)/bills/[state]/[session]/[id]/text/page.tsx"), "utf8");
  const css = readFileSync(join(__dirname, "../app/styles/bills.css"), "utf8");

  it("draws a second, sticky Versions rail beside the comparison", () => {
    expect(page).toMatch(/<VersionPath[\s\S]*?inPlace/);
    // The rail's own class sticks it under the header on a wide screen.
    expect(page).toContain('className="aside path-aside diff-aside"');
    expect(css).toMatch(/\.path-aside \{ position: sticky; top: calc\(var\(--sticky-top\)/);
  });

  it("hides that rail where the columns stack, since the toolbar carries the steps there", () => {
    expect(css).toMatch(/@media \(max-width: 900px\) \{[^}]*\.diff-aside \{ display: none; \}/);
  });
});
