// K-628 (decision 0652): a box groups content; it is not a white card. Text, empty lines, forms,
// tables, and charts in the centered column sit on the page or its band. A white card is kept only
// for content beside the centered column: cards in a row (.rep-card) and an aside's cards. On
// 2026-12-07 the owner saw "Plan and billing" as one line in a white card and asked for this.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const APP = join(__dirname, "..", "app");
const files = ["globals.css", "styles/workspace.css", "styles/dashboards.css", "styles/people.css", "styles/bills.css", "styles/controls.css", "styles/utilities.css"];
const flat = (f: string) => readFileSync(join(APP, f), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

/** Every [selector, body] pair in the site's stylesheets, at any nesting. */
function rules(): [string, string][] {
  const out: [string, string][] = [];
  for (const f of files) for (const m of flat(f).matchAll(/([^{}]+)\{([^{}]*)\}/g)) out.push([m[1]!.trim(), m[2]!]);
  return out;
}

const fills = (body: string) => /background(-color)?:\s*var\(--(raised|surface)\)/.test(body);

describe("a box is not a card (K-628)", () => {
  it("the base .box draws no fill and no rule", () => {
    const base = rules().filter(([sel]) => sel === ".box");
    expect(base.length).toBe(1);
    expect(base[0]![1]).not.toMatch(/background|border/);
  });

  it("a box takes no inset, and neither do the blocks inside it", () => {
    const pad = rules().find(([sel]) => sel.split(",").map((s) => s.trim()).includes(".box.pad"));
    expect(pad?.[0]).toContain(".box .pad");
    expect(pad?.[0]).toContain(".box.filters");
    expect(pad?.[1]).toMatch(/padding:\s*0/);
  });

  it("no rule fills a box, a form, or a filter block in the centered column", () => {
    for (const [sel, body] of rules()) {
      if (!fills(body)) continue;
      // An aside's cards and the related-bills card beside a workspace bill are beside the column.
      const beside = /aside|ws-bill-related|ws-bill-card|rep-card|embed-card|drop|menu|popover|pop\b|toast|invite-card|crop|seg|sel|btn|source|input|select|option|svg|zoom|conflict|follow-alert-note|pp-alert/.test(sel);
      if (beside) continue;
      expect(sel).not.toMatch(/\.box\b|form-box|\.filters\b|fn-card/);
    }
  });

  it("cards side by side and an aside's cards keep their card", () => {
    const all = rules();
    expect(all.some(([sel, body]) => sel === ".pp-sec .rep-card" && fills(body))).toBe(true);
    expect(all.some(([sel, body]) => sel === ".ws-bill-card" && fills(body))).toBe(true);
  });
});

describe("the people filters' switches fit a phone (K-628)", () => {
  // The owner saw "Independents and others" overrun an equal quarter of the party switch at 375 px
  // on 2026-12-07, while "All" sat in a wide segment.
  const phone = [...flat("styles/people.css").matchAll(/@media \(max-width: 640px\) \{([\s\S]*?)\n\}/g)].map((m) => m[1]).join("\n");
  const body = (sel: string) => [...phone.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find((m) => m[1]!.trim() === sel)?.[2] ?? "";

  it("sizes each segment to its label and fills the width", () => {
    expect(body(".people-filters .seg")).toMatch(/grid-auto-columns:\s*auto/);
    expect(body(".people-filters .seg")).toMatch(/width:\s*100%/);
  });

  it("keeps every segment a whole tap target with room around its label", () => {
    const seg = body(".people-filters .seg > :is(a, button)");
    expect(Number(/min-width:\s*(\d+)px/.exec(seg)?.[1])).toBeGreaterThanOrEqual(44);
    expect(Number(/padding-left:\s*(\d+)px/.exec(seg)?.[1])).toBeGreaterThanOrEqual(8);
  });
});
