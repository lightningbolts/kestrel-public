import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const root = resolve(import.meta.dirname, "..");
const read = (p: string) => readFileSync(resolve(root, p), "utf8");

describe("site-wide detail and layout guards", () => {
  const globalsCss = read("app/globals.css");
  const billsCss = read("app/styles/bills.css");
  const workspaceCss = read("app/styles/workspace.css");
  const mapCss = read("components/map/map.css");
  const publicBillPage = read("app/(public)/bills/[state]/[session]/[id]/page.tsx");
  const workspaceBillPage = read("app/w/[ws]/bills/[id]/page.tsx");

  it("bounds textareas, pre blocks, details, boxes, and aside children site-wide", () => {
    expect(globalsCss).toMatch(/textarea\s*\{[^}]*box-sizing:\s*border-box/);
    expect(globalsCss).toMatch(/textarea\s*\{[^}]*max-width:\s*100%/);
    expect(globalsCss).toMatch(/pre\s*\{[^}]*overflow-x:\s*auto/);
    expect(globalsCss).toMatch(/\.box\s*\{[^}]*min-width:\s*0/);
    expect(globalsCss).toMatch(/details\s*\{[^}]*min-width:\s*0/);
    expect(globalsCss).toMatch(/\.aside\s*>\s*\*[^{]*\{[^}]*min-width:\s*0/);
    expect(billsCss).toMatch(/textarea\.embed-code\s*\{[^}]*field-sizing:\s*fixed/);
    expect(mapCss).toMatch(/\.krange-field\s+input\[type="text"\]\.krange-date[^{]*\{[^}]*border:\s*0/);
    expect(mapCss).toMatch(/\.krange-field\s+input\[type="text"\]\.krange-date[^{]*\{[^}]*height:\s*100%/);
  });

  it("stacks .when sublines in all tables and separates date/time markup on both bill pages", () => {
    expect(globalsCss).toMatch(/\.t\s+\.when\s*\{[^}]*display:\s*block/);
    expect(publicBillPage).toContain('{h.time ? <>{" "}<span className="when">{h.time}</span></> : null}');
    expect(workspaceBillPage).toContain('{h.time ? <>{" "}<span className="when">{h.time}</span></> : null}');
  });

  it("keeps wrapped section-head and k-head source lines flush left site-wide", () => {
    expect(globalsCss).toMatch(/:is\(\.section-head,\s*\.k-head\)\s*>\s*:is\(\.source,\s*\.k-src\)\s*\{[^}]*margin:\s*0/);
    expect(globalsCss).toMatch(/:is\(\.section-head,\s*\.k-head\)\s*>\s*:has\(\+\s*:is\(\.source,\s*\.k-src\)\)\s*\{[^}]*margin-right:\s*auto/);
    expect(globalsCss).toMatch(/:is\(\.section-head,\s*\.k-head\)\s+\.source-drawer\s*\{[^}]*position:\s*absolute/);
    expect(billsCss).not.toMatch(/\.bill-area\s+\.section-head\s+\.source\s*\{[^}]*margin:\s*0\s+0\s+0\s+auto/);
    expect(workspaceCss).not.toMatch(/\.ws-bill\s+\.section-head\s+\.source\s*\{[^}]*margin:\s*0\s+0\s+0\s+auto/);
  });
});
