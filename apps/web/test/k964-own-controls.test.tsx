// K-964 (decision 0863): every control is Kestrel's own. The menus that replaced native selects keep
// their names and values with scripts off (decision 0067), the model field is the site's combobox,
// the native check boxes, radios, sliders, progress bars and file buttons take the site's look, and one
// tooltip and one field-error line replace the browser's. Interaction is checked in a real browser by
// test/k964-browser.test.ts; here, the markup, the pure helpers and the stylesheet.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { MenuSelect } from "@/components/MenuSelect";
import { suggestionsFor } from "@/components/SuggestField";
import { LobbyFilters } from "@/components/lobbying/LobbyFilters";
import { KeySettingsView } from "@/components/ai/account/KeySettings";
import { Demo } from "@/components/PositionDemo";
import { describedBy } from "@/lib/fieldErrors";
import { placeTip, TIP_DELAY_MS, TIP_EDGE, TIP_GAP, tipWorthShowing } from "@/lib/tips";
import { GRADE_LABELS } from "@kestrel/schema/positions";
import { DEMO_GRADES } from "@/lib/forOrgDemo";
import { siteCss } from "./k377-css";

vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));

const root = join(__dirname, "..");
const source = (rel: string) => readFileSync(join(root, rel), "utf8");
const themed = source("app/styles/themed.css").replace(/\/\*[\s\S]*?\*\//g, "");
const site = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
/** The declarations of every rule whose selector list is exactly `selector`. */
const rule = (css: string, selector: string) => {
  const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return [...css.matchAll(new RegExp(`(?:^|[\\n}])\\s*${esc} \\{([^}]*)\\}`, "g"))].map((m) => m[1]!).join(";");
};

describe("menus in place of native selects", () => {
  it("keeps the lobbying filters' names, values and labels, and a native stand-in without scripts", () => {
    const html = renderToStaticMarkup(
      <LobbyFilters
        place="wa"
        places={[{ value: "wa", label: "Washington" }, { value: "us", label: "Congress" }]}
        period="2026-01-01"
        periodChosen
        periods={[{ value: "2026", label: "2026" }, { value: "2025", label: "2025" }]}
        periodValue="2026"
        issue="TAX"
        issues={[{ value: "TAX", label: "TAX" }, { value: "HEA", label: "Health" }]}
        q={null}
        sentence="1 organization."
        clearHref={null}
      >
        {null}
      </LobbyFilters>,
    );
    // The visible labels stay.
    expect(html).toContain('<span class="label">Period</span>');
    expect(html).toContain('<span class="label">Issue</span>');
    // One control per name, as the GET form posts it (decision 0067).
    expect(html.match(/name="period"/g)).toHaveLength(1);
    expect(html.match(/name="issue"/g)).toHaveLength(1);
    expect(html).toMatch(/<select name="period"[^>]*class="sel-native"/);
    expect(html).toContain('<option value="">Every issue</option>');
    // An issue the list does not name is kept by the page, so submitting the form keeps it.
    expect(source("app/(public)/lobbying/page.tsx")).toContain("[{ value: f.issue, label: f.issue }]");
    expect(html).toMatch(/<option value="TAX"[^>]*>TAX<\/option>/);
    expect(html).toContain('<option value="HEA">Health</option>');
    expect(html).toContain('name="q"');
    // No <label> wraps a menu: a click on an option would reach the button through the label.
    expect(html).not.toMatch(/<label[^>]*>(?:(?!<\/label>)[\s\S])*class="sel"/);
  });

  it("offers every position in the demo with the position mark, and the help lines once open", () => {
    const html = renderToStaticMarkup(
      <Demo
        bill={{ place: "Washington", identifier: "HB 1234", title: "A bill", href: "/b", status: "In committee", lastActionOn: "Dec 1", lastAction: "Read", asOf: "Dec 2" } as never}
      />,
    );
    expect(html).toContain("Your position on this bill");
    for (const g of DEMO_GRADES) expect(html).toContain(`>${GRADE_LABELS[g]}</option>`);
    expect(html).toMatch(/<button type="button" tabindex="-1" aria-hidden="true" class="pos-mark pos-/);
    const demo = source("components/PositionDemo.tsx");
    expect(demo).toContain("GRADE_HELP[g]");
    expect(demo).toContain('id="demo-alert"');
    expect(demo).toContain('id="demo-client"');
  });

  it("lets a menu follow a value its owner sets, as the home map does on a click", () => {
    const opts = [
      { value: "", label: "Choose a legislature" },
      { value: "wa", label: "Washington" },
    ];
    const html = renderToStaticMarkup(<MenuSelect label="Choose a legislature" options={opts} value="wa" />);
    expect(html).toMatch(/<select[^>]*aria-label="Choose a legislature"/);
    expect(html).toContain('<span class="sel-current">Washington</span>');
    // No name: a menu that only drives the page posts nothing.
    expect(html).not.toContain("name=");
    const map = source("components/landing/YearMap.tsx");
    expect(map).toContain("value={selected ?? \"\"}");
    expect(map).toContain("document.getElementById(PICK_ID)?.focus()");
    expect(map).toContain("e.defaultPrevented");
  });

  it("keeps the billing interval's name and values", () => {
    const up = source("components/UpgradePrompt.tsx");
    expect(up).toMatch(/<MenuSelect\s+name="interval"\s+label="Billing"\s+defaultValue="monthly"/);
    expect(up).toContain('value: "monthly"');
    expect(up).toContain('value: "yearly"');
  });
});

describe("the model field's suggestions", () => {
  it("is the site's combobox, not a datalist, and keeps the field's id and help", () => {
    const html = renderToStaticMarkup(
      <KeySettingsView ready draft={{ provider: "anthropic", model: "", typed: "" } as never} saved={null} status={null} testing={false} />,
    );
    expect(html).not.toContain("<datalist");
    expect(html).not.toContain('list="');
    const field = html.match(/<input[^>]*id="ai-model-input"[^>]*>/)?.[0] ?? "";
    expect(field).toContain('role="combobox"');
    expect(field).toContain('aria-describedby="ai-model-help"');
    expect(field).toContain('type="text"');
    expect(html).toContain('role="listbox"');
  });

  it("filters as the reader types, shows all when the text names one, and keeps any typed text", () => {
    const all = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"];
    expect(suggestionsFor(all, "")).toEqual(all);
    expect(suggestionsFor(all, "SONNET")).toEqual(["claude-sonnet-5-5"]);
    expect(suggestionsFor(all, "claude-opus-5-5")).toEqual(all);
    expect(suggestionsFor(all, "my-own-model")).toEqual([]);
  });
});

describe("check boxes and radios", () => {
  it("are drawn by the site: 16 px, a --line-strong rim, navy with the check or the dot", () => {
    const base = rule(themed, 'input[type="checkbox"], input[type="radio"]');
    expect(base).toMatch(/appearance: none/);
    expect(base).toMatch(/-webkit-appearance: none/);
    expect(base).toMatch(/width: 16px; height: 16px/);
    expect(base).toMatch(/border: 1px solid var\(--line-strong\)/);
    expect(base).toMatch(/120ms var\(--ease\)/);
    expect(rule(themed, 'input[type="checkbox"]:is(:checked, :indeterminate)')).toMatch(/background-color: var\(--navy\).*background-image: var\(--k-check\)/);
    expect(rule(themed, 'input[type="checkbox"]:indeterminate')).toContain("var(--k-dash)");
    expect(rule(themed, 'input[type="radio"]:checked')).toMatch(/background-color: var\(--navy\).*inset 0 0 0 3px var\(--raised\)/);
    expect(rule(themed, 'input[type="checkbox"]:hover, input[type="radio"]:hover')).toContain("var(--navy)");
    expect(rule(themed, 'input[type="checkbox"]:focus-visible, input[type="radio"]:focus-visible')).toContain("outline: 2px solid var(--navy)");
    expect(rule(themed, 'input[type="checkbox"]:disabled, input[type="radio"]:disabled')).toContain("opacity: 0.6");
  });

  it("draw the check in each theme's raised color, and give way to forced colors and print", () => {
    for (const color of ["%23FFFFFF", "%231B2029", "%2316283F"]) expect(themed).toContain(`stroke='${color}'`);
    expect(themed).toMatch(/@media \(prefers-color-scheme: dark\) \{\s*:root:not\(\[data-theme="light"\]\) \{\s*--k-check/);
    expect(themed).toMatch(/:root\[data-theme="dark"\] \{\s*--k-check/);
    expect(themed).toMatch(/\.dark-band \{\s*--k-check/);
    expect(themed).toMatch(/@media \(forced-colors: active\) \{\s*input\[type="checkbox"\], input\[type="radio"\] \{ appearance: auto/);
    expect(themed).toMatch(/@media print \{\s*input\[type="checkbox"\], input\[type="radio"\] \{[^}]*print-color-adjust: exact/);
  });

  it("come after the older accent-color rule, so the site's look wins", () => {
    const at = (s: string) => site.indexOf(s);
    expect(at("accent-color: var(--navy); width: 16px")).toBeGreaterThan(-1);
    expect(at("appearance: none; -webkit-appearance: none;\n  box-sizing: border-box; width: 16px")).toBeGreaterThan(at("accent-color: var(--navy); width: 16px"));
  });
});

describe("sliders, progress bars, file buttons and date fields", () => {
  it("style each browser's own parts", () => {
    for (const part of [
      "::-webkit-slider-runnable-track",
      "::-webkit-slider-thumb",
      "::-moz-range-track",
      "::-moz-range-progress",
      "::-moz-range-thumb",
      "::-webkit-progress-bar",
      "::-webkit-progress-value",
      "::-moz-progress-bar",
      "::file-selector-button",
      "::-webkit-file-upload-button",
      "::-webkit-datetime-edit",
    ]) {
      expect(themed, part).toContain(part);
    }
    // A slider a component draws itself keeps its own rules.
    expect(themed).toContain(":not(:where(.krange-track input, .rise-year input))");
  });

  it("puts every date field inside DatePick", () => {
    for (const f of ["components/BillFilters.tsx", "components/FloorVoteFilters.tsx", "components/HearingFilters.tsx", "components/OrderFilters.tsx", "components/rules/RulesFilters.tsx"]) {
      const s = source(f);
      const opens = (s.match(/<DatePick\b/g) ?? []).length;
      expect(opens, f).toBeGreaterThan(0);
      expect((s.match(/type="date"/g) ?? []).length, f).toBeLessThanOrEqual(opens);
    }
  });
});

describe("the one tooltip", () => {
  it("is mounted once in the root layout with the field errors, and the stylesheet loads there", () => {
    const layout = source("app/layout.tsx");
    expect(layout.match(/<OwnControls \/>/g)).toHaveLength(1);
    expect(layout).toContain('import "./styles/themed.css";');
    const own = source("components/OwnControls.tsx");
    expect(own).toContain("installTips(aside, first)");
    expect(own).toContain("installAside()");
    expect(own).toContain('import("@/lib/tips")');
    expect(own).toContain("installFieldErrors()");
  });

  it("moves like the header tooltips: ink bubble, 4 px drop... 2 px, 120 ms on --ease", () => {
    const header = rule(site, "[data-tip]::after");
    const tip = rule(themed, ".k-tip");
    for (const d of ["background: var(--ink)", "color: var(--raised)", "padding: 4px 8px", "border-radius: 6px", "font: 500 var(--text-small)/1.3 var(--sans)", "transition: opacity 120ms var(--ease), transform 120ms var(--ease)", "translateY(-2px)"]) {
      expect(header, d).toContain(d);
      expect(tip, d).toContain(d);
    }
    expect(tip).toContain("pointer-events: none");
    expect(rule(themed, "html[data-k-tip] [data-tip]::after")).toContain("opacity: 0 !important");
    expect(TIP_DELAY_MS).toBe(400);
    expect(TIP_GAP).toBe(7);
  });

  it("sits under its element, over it when there is no room, and always inside the window", () => {
    const view = { width: 375, height: 600 };
    const size = { width: 120, height: 24 };
    expect(placeTip({ left: 100, top: 100, width: 40, height: 20 }, size, view)).toEqual({ left: 60, top: 127, above: false });
    const low = placeTip({ left: 100, top: 570, width: 40, height: 20 }, size, view);
    expect(low.above).toBe(true);
    expect(low.top).toBe(570 - TIP_GAP - 24);
    expect(placeTip({ left: 0, top: 100, width: 10, height: 20 }, size, view).left).toBe(TIP_EDGE);
    expect(placeTip({ left: 360, top: 100, width: 10, height: 20 }, size, view).left).toBe(375 - TIP_EDGE - 120);
    const wide = placeTip({ left: 0, top: 0, width: 375, height: 20 }, { width: 359, height: 40 }, view);
    expect(wide.left).toBeGreaterThanOrEqual(TIP_EDGE);
    expect(wide.left + 359).toBeLessThanOrEqual(375 - TIP_EDGE);
  });

  it("is skipped when the text is empty or the element's own text shown in full", () => {
    expect(tipWorthShowing("", "x", false)).toBe(false);
    expect(tipWorthShowing("   ", "x", true)).toBe(false);
    expect(tipWorthShowing("An act relating to  taxes", " An act relating to taxes ", false)).toBe(false);
    expect(tipWorthShowing("An act relating to taxes", "An act relating to taxes", true)).toBe(true);
    expect(tipWorthShowing("Zoom out (-)", "", false)).toBe(true);
  });

  it("listens once, by delegation, and sets the title aside only for the mouse", () => {
    const tips = source("lib/tips.ts");
    const aside = source("lib/titleAside.ts");
    expect(tips.match(/on\("/g)?.length).toBeLessThanOrEqual(8);
    expect(aside).toContain('e.pointerType !== "mouse"');
    // Parts that draw their own bubble are left alone, and the title goes back only as React has it.
    expect(aside).toContain('export const OWN_TIPS = "[data-seat], .gantt-plot, .gantt-axis, [data-tip]"');
    expect(aside).toContain("reactTitle(h.el)");
    expect(themed).toContain("abbr[data-k-title]");
    expect(tips).toContain('setAttribute("popover", "manual")');
    expect(tips).toContain('e.key === "Escape"');
    expect(tips).toContain(":focus-visible");
  });
});

describe("the field error line", () => {
  it("adds its id to the field's description and takes it away again", () => {
    expect(describedBy(null, "e1", true)).toBe("e1");
    expect(describedBy("help", "e1", true)).toBe("help e1");
    expect(describedBy("help e1", "e1", false)).toBe("help");
    expect(describedBy("e1", "e1", false)).toBe(null);
  });

  it("uses the site's field error style and leaves a page's own handling alone", () => {
    const fe = source("lib/fieldErrors.ts");
    expect(fe).toContain('"error field-help k-field-error"');
    expect(fe).toContain("late.defaultPrevented");
    expect(fe).toContain('addEventListener("invalid", onInvalid, true)');
    // It never submits, never stops a submit, and never sets what is valid.
    expect(fe).not.toMatch(/requestSubmit|\.submit\(|setCustomValidity|noValidate/);
  });
});
