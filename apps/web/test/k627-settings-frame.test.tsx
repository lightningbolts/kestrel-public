// K-627 (decision 0651): the settings tabs share one frame. The head and the tab row live in the
// settings layout, so a click from one tab to another loads only the tab's body; the page skeleton
// never redraws the head. On 2026-12-07 the owner saw the whole page's skeleton on every tab click.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { TabBodySkeleton } from "@/components/PageSkeleton";
import { frameOf, sameFrame, skeletonTarget } from "@/lib/page-loading";
import { settingsTabOf } from "@/app/w/[ws]/settings/SettingsTabs";

const DIR = join(__dirname, "..", "app", "w", "[ws]", "settings");
const read = (...p: string[]) => readFileSync(join(DIR, ...p), "utf8");

function pages(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? pages(p) : n === "page.tsx" ? [p] : [];
  });
}

const ORIGIN = "https://kestrel.test";

describe("the settings frame (K-627)", () => {
  it("the layout draws the head and the tab row", () => {
    const layout = read("layout.tsx");
    expect(layout).toContain("<PageShell");
    expect(layout).toContain("<SettingsTabs");
  });

  it("no settings tab draws its own head or tab row", () => {
    for (const p of pages(DIR)) {
      const src = readFileSync(p, "utf8");
      expect(src, p).not.toMatch(/<PageShell\b/);
      expect(src, p).not.toMatch(/<SettingsTabs\b/);
    }
  });

  it("the tab's loading view is only the body: no page frame, head, or tabs", () => {
    expect(read("loading.tsx")).toContain("TabBodySkeleton");
    const html = renderToStaticMarkup(<TabBodySkeleton />);
    expect(html).not.toContain("<main");
    expect(html).not.toContain("<h1");
    expect(html).not.toContain("settings-tabs");
    expect(html).toContain('data-skeleton=""');
    expect(html).toContain('class="section"');
  });

  it("marks the tab from the address", () => {
    expect(settingsTabOf("/w/acme/settings")).toBe("members");
    expect(settingsTabOf("/w/acme/settings/")).toBe("members");
    expect(settingsTabOf("/w/acme/settings/alerts")).toBe("alerts");
    expect(settingsTabOf("/w/acme/settings/billing")).toBe("billing");
    expect(settingsTabOf("/w/acme/settings/clients")).toBe("clients");
    expect(settingsTabOf("/w/acme/settings/slack")).toBe("slack");
  });
});

describe("a sibling page in one frame gets no page skeleton (K-627)", () => {
  it("knows the frame of a path", () => {
    expect(frameOf("/w/acme/settings/alerts")).toBe("/w/acme/settings");
    expect(frameOf("/w/acme/settings")).toBe("/w/acme/settings");
    expect(frameOf("/w/acme/settingsx")).toBeNull();
    expect(frameOf("/w/acme/lists/1")).toBeNull();
  });

  it("tab to tab in one workspace: no page skeleton", () => {
    expect(sameFrame("/w/acme/settings", "/w/acme/settings/alerts")).toBe(true);
    expect(skeletonTarget(`${ORIGIN}/w/acme/settings/alerts`, ORIGIN, "/w/acme/settings", "workspace")).toBeNull();
    expect(skeletonTarget(`${ORIGIN}/w/acme/settings`, ORIGIN, "/w/acme/settings/billing", "workspace")).toBeNull();
  });

  it("into settings from elsewhere, or another workspace's settings: the page skeleton", () => {
    expect(skeletonTarget(`${ORIGIN}/w/acme/settings/alerts`, ORIGIN, "/w/acme", "workspace")).toBe("/w/acme/settings/alerts");
    expect(sameFrame("/w/acme/settings", "/w/other/settings/alerts")).toBe(false);
  });
});
