import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// K-639: on public pages `.pub-nav ul a { white-space: nowrap }` reached the alert bell's rows, so
// "On the Resolution S.Res. 979, 51 Aye to 43 Nay" ran past the panel's edge (owner, 2026-12-07).
const css = readFileSync(join(__dirname, "../app/globals.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => [m[1]!.trim(), m[2]!] as const);

describe("lists in the public header", () => {
  it("keep only the nav row's own links on one line", () => {
    const nowrap = rules.filter(([, body]) => /white-space:\s*nowrap/.test(body)).flatMap(([sel]) => sel.split(",").map((s) => s.trim()));
    for (const sel of nowrap) expect(sel).not.toMatch(/^\.pub-nav\s+(ul\s+)?(li\s+)?a\b/);
    expect(nowrap).toContain(".pub-links > li > a");
  });
});
