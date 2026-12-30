// K-461: menus keep their own padding inside any panel, menus that submit on change keep the
// reader's place, and the workspace trend table is a flat disclosure (decision 0514).
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { siteCss } from "./k377-css";

const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
const blocks = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)].map((m) => ({ sel: m[1]!.trim(), body: m[2]!.trim() }));

function tsx(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? tsx(p) : p.endsWith(".tsx") ? [p] : [];
  });
}
const sources = [...tsx("app"), ...tsx("components")].map((p) => ({ p, s: readFileSync(p, "utf8") }));

describe("a menu's box rules outrank any panel's list rules", () => {
  // .aside ul { padding: 0 } and .aside li { padding: 4px 0 } come after the menu rules, so on a
  // bill's side panel the options lost their padding and ran into the menu's edge.
  it("weights the list and option rules with :not(#_)", () => {
    const ul = blocks.find((b) => /^\.sel ul:not\(#_\)$/.test(b.sel));
    const li = blocks.find((b) => /^\.sel li:not\(#_\)$/.test(b.sel));
    expect(ul?.body).toMatch(/padding: 6px/);
    expect(ul?.body).toMatch(/list-style: none/);
    expect(li?.body).toMatch(/padding: 8px 28px 8px 10px/);
    expect(li?.body).toMatch(/margin: 0/);
  });

  it("leaves no plain .sel ul or .sel li rule that sets padding or margin", () => {
    const weak = blocks.filter(
      (b) => b.sel.split(",").some((s) => /^\.sel (ul|li)(\[[^\]]+\])?$/.test(s.trim())) && /\b(padding|margin)\s*:/.test(b.body),
    );
    expect(weak.map((b) => b.sel)).toEqual([]);
  });

  it("sets no list rule with an id's weight besides the guard, so the guard always wins", () => {
    const ids = blocks.filter((b) =>
      b.sel.split(",").some((sel) => /#[A-Za-z_]/.test(sel.replace(/:not\(#_\)/g, "")) && /\b(ul|li|ol)(\[[^\]]*\])?$/.test(sel.trim())),
    );
    expect(ids.map((b) => b.sel)).toEqual([]);
  });
});

describe("a menu that submits on change keeps the reader's place", () => {
  it("never puts an auto-submit menu in a plain GET form, which reloads the page at the top", () => {
    const plain = sources.filter(({ s }) => /<form[^>]*method="get"(?![^>]*onSubmit)[^>]*>/.test(s) && /submitOnChange/.test(s));
    expect(plain.map(({ p }) => p)).toEqual([]);
  });

  it("gives every next/form scroll={false} unless it jumps to an anchor on purpose", () => {
    const loose: string[] = [];
    for (const { p, s } of sources) {
      if (!/from "next\/form"/.test(s)) continue;
      for (const m of s.matchAll(/<Form\b[^>]*>/g)) {
        if (/scroll=\{false\}/.test(m[0]) || /#[a-z]/.test(m[0])) continue;
        loose.push(`${p}: ${m[0]}`);
      }
    }
    expect(loose).toEqual([]);
  });
});

describe("the trend panel's daily counts", () => {
  it("is a flat disclosure in the workspace, not a box", () => {
    const s = readFileSync("components/InsightTeam.tsx", "utf8");
    expect(s).toMatch(/<details className="more mt-3"[^>]*data-trend-table/);
    const flat = blocks.find((b) => b.sel === ".ws-area details.more > summary");
    expect(flat?.body).toMatch(/padding: 12px 0/);
  });
});
