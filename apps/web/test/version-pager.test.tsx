// Review fixes on PR 123 (K-84): the public step links skip a step with no stored diff, and a
// "Go to change" link moves focus to the change. Pure renders, no database.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { VersionDiff } from "@/components/VersionDiff";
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
const versions = ["a", "c", "d", "e"].map(v); // b was dropped, so a and c have no stored diff
const diff = (from: string, to: string): Diff => ({
  fromId: from,
  toId: to,
  wordsAdded: 1,
  wordsRemoved: 1,
  hunks: [
    { segments: [["+", "one"]], old_at: null, new_at: null },
    { segments: [["-", "two"]], old_at: null, new_at: null },
  ],
  createdAt: new Date("2026-11-01T00:00:00Z"),
});
const stored = [
  { fromId: "c", toId: "d" },
  { fromId: "d", toId: "e" },
];

function render(from: string, to: string, opts: { stored?: typeof stored } = {}) {
  const pair: [Version, Version] = [versions.find((x) => x.id === from)!, versions.find((x) => x.id === to)!];
  return renderToStaticMarkup(
    <VersionDiff href="/t" versions={versions} pair={pair} diff={diff(from, to)} summaries={[]} queued={false} {...opts} />,
  );
}

describe("public step links", () => {
  it("skip a step with no stored diff", () => {
    const html = render("c", "d", { stored });
    expect(html).not.toMatch(/<a [^>]*>Previous step/); // a to c has no diff
    expect(html).toContain('?from=d&amp;to=e#diff">Next step<span class="link-pending"');
  });

  it("link every step when no stored list is given (the workspace)", () => {
    expect(render("c", "d")).toContain('?from=a&amp;to=c#diff">Previous step<span class="link-pending"');
  });

  it("offer the latest stored step for a pair that is not a step", () => {
    const html = render("a", "e", { stored: [{ fromId: "a", toId: "c" }, { fromId: "c", toId: "d" }] });
    expect(html).toContain('?from=c&amp;to=d#diff">Latest step<span class="link-pending"');
  });
});

describe("Go to change", () => {
  it("targets rows that can take focus", () => {
    const html = render("c", "d", { stored });
    expect(html).toContain('id="change-1" tabindex="-1"');
    expect(html).toContain('id="change-2" tabindex="-1"');
  });
});
