// K-35: tabs with counts (design spec section 4). The keys follow the WAI-ARIA tabs pattern: Left
// and Right move to the previous and next tab and wrap, Home and End go to the ends, and the
// focused tab is the selected one. Each tab is a real link to its own address.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Tabs, tabHref, tabKeyTarget } from "@/components/Tabs";

describe("tab keys", () => {
  it.each([
    ["ArrowRight", 0, 1],
    ["ArrowRight", 3, 0],
    ["ArrowLeft", 2, 1],
    ["ArrowLeft", 0, 3],
    ["Home", 2, 0],
    ["End", 1, 3],
  ])("%s from tab %i goes to tab %i", (key, from, to) => {
    expect(tabKeyTarget(key, from, 4)).toBe(to);
  });

  it.each(["ArrowUp", "ArrowDown", "Enter", "a", "Tab"])("%s is left alone", (key) => {
    expect(tabKeyTarget(key, 1, 4)).toBeNull();
  });
});

describe("tab addresses", () => {
  it("sets the tab and keeps the other parameters", () => {
    expect(tabHref("/w/acme/bills/1", "?from=a&to=b", "tab", "votes")).toBe("/w/acme/bills/1?from=a&to=b&tab=votes");
  });

  it("replaces an earlier tab", () => {
    expect(tabHref("/w/acme/bills/1", "?tab=text", "tab", "votes")).toBe("/w/acme/bills/1?tab=votes");
  });
});

describe("the tab list", () => {
  const html = renderToStaticMarkup(
    <Tabs
      label="Bill record"
      initial="votes"
      tabs={[
        { id: "history", label: "History", count: 14, panel: <p>History panel</p> },
        { id: "votes", label: "Votes", count: 12, panel: <p>Votes panel</p> },
        { id: "drafts", label: "Amendment drafts", count: 0, panel: <p>Drafts panel</p> },
      ]}
    />,
  );

  it("is a labelled tablist of links", () => {
    expect(html).toMatch(/<div[^>]*role="tablist"[^>]*aria-label="Bill record"/);
    expect(html.match(/<a[^>]*role="tab"/g)).toHaveLength(3);
    expect(html).toContain('href="?tab=history"');
  });

  it("shows a count after each label", () => {
    expect(html).toMatch(/Votes<!-- --> <span class="count">12<\/span>|Votes <span class="count">12<\/span>/);
    expect(html).toMatch(/<span class="count">0<\/span>/);
  });

  it("selects one tab and lets only it take Tab focus", () => {
    const tabs = html.match(/<a[^>]*role="tab"[^>]*>/g) ?? [];
    const selected = tabs.filter((t) => t.includes('aria-selected="true"'));
    expect(selected).toHaveLength(1);
    expect(selected[0]).toContain('id="tab-votes"');
    expect(selected[0]).toContain('tabindex="0"');
    for (const t of tabs.filter((x) => !x.includes('aria-selected="true"'))) expect(t).toContain('tabindex="-1"');
  });

  it("hides every panel but the selected one", () => {
    const panels = html.match(/<div[^>]*role="tabpanel"[^>]*>/g) ?? [];
    expect(panels).toHaveLength(3);
    expect(panels.filter((p) => !/\shidden(=""|\s|>)/.test(p))).toHaveLength(1);
    const votes = panels.find((p) => p.includes('id="tabpanel-votes"')) ?? "";
    expect(votes).toContain('aria-labelledby="tab-votes"');
    expect(votes).not.toMatch(/\shidden/);
  });
});
