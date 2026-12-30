// K-927: at 320 and 375 px nothing in the Connections view or the Needs attention rows runs past the
// screen, measured in headless Chrome (k433-chrome.ts) with the site's own stylesheets.
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { createRef, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => "/connections" }));

import { ConnectionsExplorer } from "@/components/ConnectionsExplorer";
import { ReviewRow } from "@/components/TriageLines";
import type { ConnectionNode, ConnectionsGraph } from "@/lib/data/connections";
import { GraphControls } from "@/lib/graph/GraphControls";
import { launch, type Browser } from "./k433-chrome";
import { runDir } from "./tmp-setup";

const web = join(__dirname, "..");
const css = [...readFileSync(join(web, "app/layout.tsx"), "utf8").matchAll(/^import "\.\/(.+\.css)";$/gm)]
  .map((m) => readFileSync(join(web, "app", m[1]!), "utf8"))
  .join("\n");

const node = (id: string, label: string): ConnectionNode => ({
  key: `bill:${id}`,
  id,
  kind: "bill",
  label,
  sublabel: "Concerning comprehensive residential landlord-tenant protections",
  href: `/bills/wa/2025-26/${id}`,
});
const center = node("1", "HB 1000");
const other = node("2", "SB 5555");
const graph: ConnectionsGraph = {
  center,
  nodes: [center, other],
  edges: [{ from: center.key, to: other.key, kind: "similar", label: "Similarity 0.91, same policy direction" }],
  asOf: "2026-12-20T12:00:00Z",
};

let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 30_000);
afterAll(() => browser?.close());

async function show(body: ReactNode, width: number) {
  const file = join(mkdtempSync(join(runDir(), "k927-")), "page.html");
  writeFileSync(
    file,
    `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style>${renderToStaticMarkup(<main>{body}</main>)}`,
  );
  await browser.open(pathToFileURL(file).href, { width });
}

/** The elements under `selector` that start left of the screen or end right of it. */
const outside = (selector: string) =>
  browser.evaluate<string[]>(`[...document.querySelectorAll(${JSON.stringify(selector)})]
    .filter((e) => !e.closest("thead"))
    .filter((e) => { const r = e.getBoundingClientRect(); return r.width > 1 && (r.left < -0.5 || r.right > innerWidth + 0.5); })
    .map((e) => e.tagName + "." + e.className + " " + Math.round(e.getBoundingClientRect().left) + ".." + Math.round(e.getBoundingClientRect().right))`);

describe.each([320, 375])("at %i px (K-927)", (width) => {
  it("keeps the Connections view on the screen", async () => {
    await show(<ConnectionsExplorer initialGraph={graph} />, width);
    expect(await outside("main *:not(svg *)")).toEqual([]);
  }, 60_000);

  it("shows every zoom control of a graph", async () => {
    await show(
      <div className="law-web-stage">
        <canvas className="law-web-svg conn-canvas" />
        <GraphControls
          zoomReadoutRef={createRef<HTMLSpanElement>()}
          onZoomOut={() => {}}
          onZoomIn={() => {}}
          onFit={() => {}}
          onOrganize={() => {}}
          onToggleFullscreen={() => {}}
          fullscreen={false}
          canOrganize
        />
      </div>,
      width,
    );
    // The stage clips what it holds (contain: paint), so the controls must fit inside it, not only
    // inside the screen.
    const clipped = await browser.evaluate<string[]>(`(() => {
      const stage = document.querySelector(".law-web-stage").getBoundingClientRect();
      return [...document.querySelectorAll(".law-web-zoom-btn, .law-web-zoom-pct")]
        .filter((e) => { const r = e.getBoundingClientRect(); return r.left < stage.left - 0.5 || r.right > stage.right + 0.5; })
        .map((e) => e.textContent);
    })()`);
    expect(clipped).toEqual([]);
  }, 60_000);

  it("keeps Review position whole, on one line", async () => {
    await show(
      <ul className="row-list">
        <ReviewRow
          slug="acme"
          canEdit
          r={{
            billId: "1",
            identifier: "E2SHB 1000",
            title: "Concerning comprehensive residential landlord-tenant protections",
            clientId: null,
            clientName: "Washington Low Income Housing Alliance",
            fromLabel: "Second Substitute",
            toLabel: "Engrossed Second Substitute",
          } as never}
        />
      </ul>,
      width,
    );
    expect(await outside("main *")).toEqual([]);
    const button = await browser.evaluate<{ clipped: boolean; height: number }>(
      `(() => { const b = document.querySelector("a.btn"); return { clipped: b.scrollWidth > b.clientWidth, height: b.getBoundingClientRect().height }; })()`,
    );
    expect(button.clipped).toBe(false);
    expect(button.height).toBeLessThanOrEqual(44);
  }, 60_000);
});
