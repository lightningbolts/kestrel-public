// K-1170 (decision 0955): the Kestrel mark is in every header, and the tab icon is the logo's tile.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { BrandMark } from "@/components/BrandMark";
import { BRAND_MARK_PATHS } from "@/lib/brandMark";
import { plainPage } from "@/lib/route";
import { WORKSPACE_ENABLED } from "@/lib/workspace-slots/server";

const root = fileURLToPath(new URL("..", import.meta.url));
const read = (f: string) => readFileSync(`${root}/${f}`, "utf8");

describe("the Kestrel logo", () => {
  it("stands in every header link that names the site", () => {
    const files = execFileSync("grep", ["-rlE", 'className="(ws-bar-)?brand"', "app"], { cwd: root, encoding: "utf8" }).trim().split("\n");
    expect(files.length).toBeGreaterThanOrEqual(WORKSPACE_ENABLED ? 7 : 1);
    for (const f of files) expect(read(f), f).toMatch(/className="(ws-bar-)?brand">\s*<BrandMark \/>\s*Kestrel/);
  });

  it("stands alone in a header, with the word kept unseen as the link's name (K-1171)", () => {
    const css = read("app/globals.css");
    expect(css).toMatch(/\n\.pub-nav \.brand, \.ws-bar > \.ws-bar-brand \{[^}]*min-height: 44px; font-size: 0;/);
    expect(read("app/styles/workspace.css")).not.toMatch(/\.ws-bar-brand \{ font/);
  });

  it("is hidden from a screen reader, which reads the word", () => {
    const svg = renderToStaticMarkup(createElement(BrandMark));
    expect(svg).toContain('aria-hidden="true"');
    for (const d of BRAND_MARK_PATHS) expect(svg).toContain(d);
  });

  it("stands on a page answered as plain HTML", () => {
    const html = plainPage("Sign in to continue", "Members only.");
    expect(html).toMatch(/<a class="brand" href="\/"><svg class="brand-mark".*<\/svg>Kestrel<\/a>/);
    expect(html).toContain(".brand-mark{");
  });

  it("is the tab icon, with nothing loaded from elsewhere", () => {
    const icon = read("app/icon.svg");
    expect(icon).toContain('viewBox="0 0 32 32"');
    expect(icon).toContain("linearGradient");
    expect(icon.replace("http://www.w3.org/2000/svg", "")).not.toMatch(/https?:|href/);
  });
});
