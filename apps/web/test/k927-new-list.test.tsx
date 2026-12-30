// K-927: the folder tree's New list form is closed behind a "New list" button that opens without
// scripts, the empty folder's #new-list link still reaches it, and "(the workspace)" never breaks.
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {}, refresh: () => {} }) }));

import { NewListForm } from "@/components/NewListForm";
import { launch } from "./k433-chrome";
import { runDir } from "./tmp-setup";

const read = (f: string) => readFileSync(join(__dirname, "..", f), "utf8");

describe("the tree's New list (K-927)", () => {
  it("is a closed details with the same form inside", () => {
    expect(read("app/w/[ws]/layout.tsx")).toMatch(
      /<details className="new-list">\s*<summary className="btn">New list<\/summary>\s*<NewListForm [^>]*\/>\s*<\/details>/,
    );
  });

  it("keeps the two words of (the workspace) together", () => {
    const html = renderToStaticMarkup(
      <NewListForm slug="acme" workspaceName="Click Platforms" clients={[{ id: "c", name: "Acme" }]} />,
    );
    expect(html).toContain("Click Platforms (the\u00a0workspace)");
  });

  it("opens when a link goes to the name field", async () => {
    const file = join(mkdtempSync(join(runDir(), "k927-")), "tree.html");
    const tree = renderToStaticMarkup(
      <details className="new-list">
        <summary className="btn">New list</summary>
        <NewListForm slug="acme" workspaceName="Click Platforms" clients={[]} />
      </details>,
    );
    writeFileSync(file, `<!doctype html><a id="go" href="#new-list">create a list</a>${tree}`);
    const browser = await launch();
    try {
      await browser.open(pathToFileURL(file).href, { width: 375 });
      expect(await browser.evaluate<boolean>(`document.querySelector("details").open`)).toBe(false);
      await browser.evaluate(`document.querySelector("#go").click()`);
      await new Promise((r) => setTimeout(r, 100));
      expect(await browser.evaluate<boolean>(`document.querySelector("details").open`)).toBe(true);
    } finally {
      browser.close();
    }
  }, 60_000);
});
