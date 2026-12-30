// K-473 (decision 0525): every highlight on the site is the redesign's rounded shade, and every
// button, dropdown and navigation state changes smoothly on one easing curve.
//
// - A hovered or keyboard-current table row is a rounded --sunk shade inset from the row's rules and
//   the table's edges, fading in and out, never a square full-width slab (the owner's screenshot of a
//   workspace list in Table view). The list table's rows share one sliding highlight (lib/glide.ts).
// - The "Review position" tag is a bordered pill, not a square box.
// - Remove is the plain pill: the spec's buttons are primary, plain and quiet; --bad means "failed".
// - Every hover, selected or current shade sits on a row or control with 8 px corners or more.
// - Every button, menu and navigation control has a transition on --ease, the segmented thumb's
//   curve, and a reduced-motion rule drops it; menus fade out as they close.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { glideToBox } from "@/lib/glide";
import { ghostOut } from "@/lib/menuExit";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const source = (p: string) => readFileSync(join(WEB, p), "utf8");
const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

type Rule = { sels: string[]; body: string; media: string };

/** Split a selector list at its top-level commas (not the ones inside :is() or :not()). */
function splitList(list: string): string[] {
  const out: string[] = [];
  let depth = 0;
  let cur = "";
  for (const ch of list) {
    if (ch === "(" || ch === "[") depth++;
    if (ch === ")" || ch === "]") depth--;
    if (ch === "," && depth === 0) {
      out.push(cur.trim());
      cur = "";
    } else cur += ch;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}

/** Every style rule with the at-rule it sits in ("" at the top level). */
function parse(text: string): Rule[] {
  const rules: Rule[] = [];
  const walk = (src: string, media: string) => {
    let i = 0;
    while (i < src.length) {
      const open = src.indexOf("{", i);
      if (open < 0) break;
      const head = src.slice(i, open).trim();
      let depth = 1;
      let j = open + 1;
      while (j < src.length && depth > 0) {
        if (src[j] === "{") depth++;
        else if (src[j] === "}") depth--;
        j++;
      }
      const inner = src.slice(open + 1, j - 1);
      if (head.startsWith("@media") || head.startsWith("@supports")) walk(inner, head);
      else if (!head.startsWith("@")) rules.push({ sels: splitList(head), body: inner.trim(), media });
      i = j;
    }
  };
  walk(text, "");
  return rules;
}

const rules = parse(css);
const REDUCED = /prefers-reduced-motion:\s*reduce/;
const live = rules.filter((r) => !REDUCED.test(r.media));
const reduced = rules.filter((r) => REDUCED.test(r.media));
/** Every declaration of `prop` on rules whose list holds exactly `sel`, outside reduced motion. */
const decl = (sel: string, prop: string, from: Rule[] = live) =>
  from
    .filter((r) => r.sels.includes(sel))
    .flatMap((r) => [...r.body.matchAll(new RegExp(`(?:^|;)\\s*${prop}\\s*:\\s*([^;]+)`, "g"))].map((m) => m[1]!.trim()));
const last = (sel: string, prop: string) => decl(sel, prop).at(-1);

const STATE = /:hover|:focus-visible|\[aria-current(?:="page")?\]|\[aria-selected="true"\]|\.active\b|\[open\]|:has\(a:focus-visible\)/;
/** The rules that shade a hovered, selected, current or focused element. */
const shades = live.filter(
  (r) => r.sels.some((s) => STATE.test(s)) && /(?:^|;)\s*background(?:-color)?\s*:\s*var\(--(sunk|track)\)/.test(r.body),
);

describe("table rows: the owner's screenshot", () => {
  it("never shades a hovered or current row as a square slab on the row or its cells", () => {
    const slabs = live.filter(
      (r) => r.sels.some((s) => /\btr\b[^,]*(:hover|:has\()/.test(s)) && /(?:^|;)\s*background(?:-color)?\s*:/.test(r.body),
    );
    expect(slabs.map((r) => r.sels.join(", "))).toEqual([]);
  });

  it("registers --row-shade as a color so the shade fades, and fades it on --ease", () => {
    expect(siteCss()).toMatch(/@property --row-shade \{\s*syntax: "<color>";\s*inherits: true;\s*initial-value: transparent;\s*\}/);
    expect(last(".t tbody tr", "transition")).toMatch(/--row-shade 120ms var\(--ease\)/);
  });

  it("shades a hovered list row and a keyboard-current row through --row-shade", () => {
    const on = live.find((r) => r.sels.includes("tr[data-panel-row]:hover") && r.sels.includes(".t tbody tr:has(a:focus-visible)"));
    expect(on?.body).toMatch(/--row-shade: var\(--sunk\)/);
  });

  it("draws the shade over the whole row, edge to edge and rule to rule, with 8 px corners at both ends (K-1067)", () => {
    const cell = ".t tbody :is(td, th)";
    expect(last(cell, "background-position")).toBe("0 0");
    expect(last(cell, "background-size")).toBe("100% 100%");
    const first = live.find((r) => r.sels.includes(".t tbody :is(td, th):first-child"))?.body ?? "";
    expect(first).toMatch(/radial-gradient\(circle at 100% 100%, var\(--row-shade\) 7\.5px, transparent 8px\)/);
    expect(first).toMatch(/background-position: 0 0, 0 100%, 0 8px, 8px 0/);
    const lastCell = live.find((r) => r.sels.includes(".t tbody :is(td, th):last-child"))?.body ?? "";
    expect(lastCell).toMatch(/radial-gradient\(circle at 0 100%, var\(--row-shade\) 7\.5px, transparent 8px\)/);
    expect(lastCell).toMatch(/background-position: 100% 0, 100% 100%/);
  });

  it("never resets a cell's background image with the shorthand, which would hide the shade", () => {
    const resets = live.filter(
      (r) => r.sels.some((s) => /\b(td|th)\b/.test(s) && !/thead/.test(s)) && /(?:^|;)\s*background\s*:/.test(r.body),
    );
    expect(resets.map((r) => r.sels.join(", "))).toEqual([]);
  });

  it("slides one rounded highlight between the list table's rows", () => {
    expect(source("components/BillTable.tsx")).toMatch(/<RowGlide className="box scroll-x">/);
    const glide = source("components/RowGlide.tsx");
    expect(glide).toMatch(/useHoverGlide\(ref, "tbody tr\[data-panel-row\]"\)/);
    const host = live.find((r) => r.sels.includes(".row-glide::before"))?.body ?? "";
    expect(host).toMatch(/border-radius: 8px/);
    expect(host).toMatch(/background: var\(--sunk\)/);
    expect(host).toMatch(/width: var\(--glide-w, 0px\); height: var\(--glide-h, 0px\)/);
    expect(host).toMatch(/translate\(var\(--glide-x, 0px\), var\(--glide-y, 0px\)\)/);
    expect(last(".row-glide", "isolation")).toBe("isolate");
    expect(last(".row-glide[data-glide] tr[data-panel-row]:hover", "--row-shade")).toBe("transparent");
  });

  it("slides the Gantt's row highlight with the same glide, rounded and inset", () => {
    const gantt = source("components/GanttView.tsx");
    expect(gantt).toMatch(/glideToBox\(hl, \{/);
    expect(gantt).not.toMatch(/hl\.hidden/);
    const host = live.find((r) => r.sels.includes(".gantt-hl::before"))?.body ?? "";
    expect(host).toMatch(/border-radius: 8px/);
    expect(host).toMatch(/background: var\(--sunk\)/);
  });

  it("places a box with glideToBox as glideTo places an element", () => {
    const props: Record<string, string> = {};
    const host = {
      dataset: {} as Record<string, string>,
      style: { setProperty: (k: string, v: string) => void (props[k] = v) },
      offsetWidth: 0,
    } as unknown as HTMLElement;
    glideToBox(host, { x: 0, y: 80, w: 900, h: 40 }, true);
    expect(props).toEqual({ "--glide-x": "0px", "--glide-y": "80px", "--glide-w": "900px", "--glide-h": "40px" });
    expect(host.dataset.glide).toBe("on");
  });
});

describe("the Review position tag and the Remove button", () => {
  it("draws Review position as a bordered pill (design spec section 4, Position mark)", () => {
    expect(last(".pos-review", "border-radius")).toBe("999px");
    expect(last(".pos-review", "border")).toBe("1px solid var(--line-strong)");
  });

  it("draws Remove as the plain pill: no button rule uses the failed or a party color", () => {
    const colored = live.filter((r) => r.sels.some((s) => /\.btn\b/.test(s)) && /var\(--(bad|rep|dem|rep-ink|dem-ink)\)/.test(r.body));
    expect(colored.map((r) => r.sels.join(", "))).toEqual([]);
    expect(decl(".btn.danger", "color")).toEqual([]);
    expect(source("components/ConfirmButton.tsx")).toContain('className = "btn small danger"');
  });
});

describe("every highlight is the redesign's rounded shade", () => {
  // A shade sits on something with corners; these few keep a reason of their own.
  const KEPT: Record<string, string> = {
    ".pub-menu > summary": "the Menu pill: .pub-menu-btn is the same element, 999px",
    ".tilegrid a:not([class])": "a map tile, a grid cell of the tile map",
  };
  const base = (s: string) =>
    s
      .replace(/:not\(#_\)/g, "")
      .replace(new RegExp(STATE.source, "g"), "")
      .trim();
  const radiusOf = (sel: string) => {
    const all = live.filter((r) => r.sels.some((s) => s.replace(/:not\(#_\)/g, "") === sel));
    return all.flatMap((r) => [...r.body.matchAll(/(?:^|;)\s*border-radius\s*:\s*([^;]+)/g)].map((m) => m[1]!.trim())).at(-1);
  };

  it("finds the shades it checks", () => {
    expect(shades.length).toBeGreaterThan(8);
  });

  it("puts every hover, selected and current shade on 8 px corners or a pill", () => {
    const bad: string[] = [];
    for (const r of shades) {
      for (const s of r.sels.filter((x) => STATE.test(x))) {
        const b = base(s);
        if (b in KEPT) continue;
        const radius = radiusOf(b);
        const px = radius ? Number.parseFloat(radius) : 0;
        if (!(px >= 8 || radius === "50%")) bad.push(`${s} (base ${b}: ${radius ?? "none"})`);
      }
    }
    expect(bad).toEqual([]);
  });

  it("uses only tokens in highlight rules, and never yellow, a party color, or --bad", () => {
    const states = live.filter((r) => r.sels.some((s) => STATE.test(s)) && !r.sels.some((s) => /\.hl\b|\.k-new/.test(s)));
    const off = states.filter((r) => /#[0-9a-f]{3,8}\b|rgb\(|var\(--(hl|rep|dem|bad)\)/i.test(r.body.replace(/var\(--[\w-]+\)/g, (m) => (/--(hl|rep|dem|bad)\)/.test(m) ? m : ""))));
    expect(off.map((r) => r.sels.join(", "))).toEqual([]);
  });

  it("keeps a gap between a current row and a hovered row in every list with both", () => {
    expect(last(".tree .item + .item", "margin-top")).toBe("4px");
    expect(last(".pub-menu-panel li + li", "margin-top")).toBe("4px");
    expect(last('.pub-menu-panel li a[aria-current="page"]', "background")).toBe("var(--track)");
  });
});

describe("motion on one curve", () => {
  it("names the segmented thumb's curve once, as --ease", () => {
    expect(css).toMatch(/:root \{[^}]*--ease: cubic-bezier\(0\.32, 0\.72, 0, 1\);/);
  });

  // The base rule of every button, menu row and navigation control (design spec section 10, Motion).
  const INTERACTIVE = [
    ".btn",
    ".sel > button",
    ".sel li:not(#_)",
    ".seg a",
    ".seg button",
    ".k-btn",
    ".k-seg button",
    ".k-mi",
    ".k-input",
    ".pick-menu :is(button, a)",
    ".pub-nav ul a",
    ".pub-nav .search-btn",
    ".pub-menu-btn",
    ".pub-menu-panel li a",
    ".back",
    ".tree .item",
    ".menu .drop a",
    ".ws-bar > a:not(.ws-bar-brand)",
    ".ws-bar .btn.link",
    '.tablist [role="tab"]',
    ".settings-tabs a",
    ".card",
    ".ws-card",
    ".recent-card",
    ".bell-button",
    ".bell-list a",
    ".search-option",
    ".addr-combo-pop li",
    ".panel-close",
    ".md-tool",
    "details.more > summary",
    ".foot-cols a",
    'input[type="text"]',
    "select",
  ];

  it("gives every interactive control a transition on --ease", () => {
    const missing = INTERACTIVE.filter((sel) => !(last(sel, "transition") ?? "").includes("var(--ease)"));
    expect(missing).toEqual([]);
  });

  it("moves color, background, rim and shadow on a button, and keeps each change near 120 ms", () => {
    const t = last(".btn", "transition") ?? "";
    for (const p of ["background-color", "color", "border-color", "box-shadow"]) expect(t).toMatch(new RegExp(`(^|, )${p} 120ms var\\(--ease\\)`));
    for (const sel of INTERACTIVE) {
      for (const ms of [...(last(sel, "transition") ?? "").matchAll(/(\d+)ms/g)].map((m) => Number(m[1]))) {
        expect(ms, sel).toBeGreaterThanOrEqual(120);
        expect(ms, sel).toBeLessThanOrEqual(200);
      }
    }
  });

  it("opens every menu with the drop on --ease, and fades a closing menu out the same way", () => {
    for (const sel of [".sel ul:not(#_)", ".pick-menu", ".menu .drop", ".pub-menu-panel", ".addr-combo-pop", ".bell-panel", ".law-nav-popover", ".source-disclosure[open] > .source-drawer"]) {
      expect(last(sel, "animation"), sel).toBe("drop 120ms var(--ease)");
    }
    expect(css).toMatch(/@keyframes drop \{ from \{ opacity: 0; transform: translateY\(-4px\); \} \}/);
    expect(css).toMatch(/@keyframes drop-out \{ to \{ opacity: 0; transform: translateY\(-4px\); \} \}/);
    for (const sel of [".sel ul[data-closing]:not(#_)", ".pick-menu[data-closing]", ".law-nav-popover[data-closing]"]) {
      expect(last(sel, "animation"), sel).toBe("drop-out 120ms var(--ease) forwards");
      expect(last(sel, "pointer-events"), sel).toBe("none");
    }
  });

  it("shows a <details> menu's content at once on open, so focus can move into it", () => {
    // The site Menu and the workspace switcher are <details> and work without scripts. A fade on
    // ::details-content kept the Menu's links unfocusable as it opened (test/k433-browser), so
    // they open with the drop and close at once (decision 0525). The folds in the page's flow have a
    // motion of their own (K-1051, decision 0919): it names each fold, no menu among them, and opening
    // one never puts off `content-visibility`, so what it holds can take focus from the first frame.
    const motion = live.filter((r) => r.sels.some((s) => s.includes("::details-content")));
    const folds = ":is(.bill-fold, .more, .saved-views, .saved-view-edit, .add-entry, .pos-fold, .bill-jump-fold, .alert-details, .follow-alert-box, .source-disclosure:not(:is(.section-head, .k-head) *))";
    // Every selector in every list, not only the first: a menu added at a list's end is caught too.
    // While the reader is on what opens the fold (K-1046): its summary, or an alert's box above it.
    const acting = ":is(:focus-within, :has(> summary:hover), .alert-on:is(:focus-within, :hover) + *)";
    const esc = (x: string) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const named = new RegExp(`^${esc(folds)}(\\[open\\])?(${esc(acting)})?::details-content$`);
    const strangers = (sels: string[]) => sels.filter((s) => s.includes("::details-content") && !named.test(s));
    expect(motion.flatMap((r) => strangers(r.sels))).toEqual([]);
    expect(strangers([`${folds}::details-content`, ".site-menu::details-content"])).toEqual([".site-menu::details-content"]);
    const opening = motion.filter((r) => r.sels.some((s) => s.includes(`[open]${acting}`)));
    expect(opening).toHaveLength(1);
    expect(JSON.stringify(opening)).not.toContain("content-visibility");
  });

  it("keeps the Law caret beside its word, so the nav row stays one line (K-592)", () => {
    expect(last(".pub-links .law-nav-trigger", "flex-direction")).toBe("row");
    expect(last(".pub-links", "align-items")).toBe("center");
  });

  it("keeps each closing menu on screen as a ghost until its fade ends", () => {
    for (const f of ["MenuSelect", "MultiMenuSelect", "PositionSelect", "PickButton", "NavGroup"]) {
      expect(source(`components/${f}.tsx`), f).toMatch(/useExitRef\(/);
    }
  });

  it("drops every transition and animation under reduced motion, pseudo-elements included", () => {
    const all = reduced.find((r) => r.sels.includes("*") && r.sels.includes("::before") && r.sels.includes("::after"));
    expect(all?.body).toMatch(/transition: none !important/);
    expect(all?.body).toMatch(/animation: none !important/);
  });

  it("uses the glide for every list of rows that shade under the pointer or keys", () => {
    for (const f of ["SiteMenu", "AlertBell", "SearchDialog", "AddressCombobox", "RowGlide", "GanttView", "NavGroup", "AvatarMenu"]) {
      expect(source(`components/${f}.tsx`), f).toMatch(/from "@\/lib\/glide"/);
    }
    for (const host of [".pub-menu-panel ul", ".bell-list", ".search-results", ".addr-combo-pop ul", ".row-glide", ".gantt-hl", ".law-nav-grid"]) {
      const before = live.find((r) => r.sels.includes(`${host}::before`))?.body ?? "";
      expect(before, host).toMatch(/var\(--ease\)/);
    }
  });
});

describe("a closing menu's ghost", () => {
  afterEach(() => vi.unstubAllGlobals());

  type Node = { isConnected: boolean; parentNode: Parent | null; nextSibling: Node | null; attrs: Record<string, string>; removed: boolean };
  type Parent = { isConnected: boolean; inserted: Node[]; insertBefore: (n: Node, ref: Node | null) => void };
  function scene() {
    const parent: Parent = { isConnected: true, inserted: [], insertBefore: (n) => void parent.inserted.push(n) };
    const ghost: Node & { listeners: Record<string, () => void> } = {
      isConnected: true,
      parentNode: null,
      nextSibling: null,
      attrs: {},
      removed: false,
      listeners: {},
    };
    const el = {
      isConnected: true,
      parentNode: parent,
      nextSibling: null,
      cloneNode: () =>
        Object.assign(ghost, {
          removeAttribute: (k: string) => void delete ghost.attrs[k],
          setAttribute: (k: string, v: string) => void (ghost.attrs[k] = v),
          addEventListener: (k: string, f: () => void) => void (ghost.listeners[k] = f),
          remove: () => void (ghost.removed = true),
          querySelectorAll: () => [],
        }),
    };
    return { parent, ghost, el };
  }

  it("leaves a fading, hidden, inert copy where the menu was, then removes it", async () => {
    vi.stubGlobal("window", { matchMedia: () => ({ matches: false }) });
    const { parent, ghost, el } = scene();
    ghostOut(el as unknown as HTMLElement);
    el.isConnected = false; // React removes the menu after detaching its ref.
    await Promise.resolve();
    expect(parent.inserted).toEqual([ghost]);
    expect(ghost.attrs).toMatchObject({ "aria-hidden": "true", inert: "", "data-closing": "" });
    ghost.listeners.animationend!();
    expect(ghost.removed).toBe(true);
  });

  it("leaves nothing when the menu stays (a re-attached ref) or under reduced motion", async () => {
    vi.stubGlobal("window", { matchMedia: () => ({ matches: false }) });
    const a = scene();
    ghostOut(a.el as unknown as HTMLElement);
    await Promise.resolve();
    expect(a.parent.inserted).toEqual([]);
    vi.stubGlobal("window", { matchMedia: () => ({ matches: true }) });
    const b = scene();
    ghostOut(b.el as unknown as HTMLElement);
    b.el.isConnected = false;
    await Promise.resolve();
    expect(b.parent.inserted).toEqual([]);
  });
});

// K-491 (decision 0525, addendum). The owner (2026-12-04), on the workspace Dashboard: the client switch sat about 10 px above the
// Legislature menu beside it, the two were not the same height, and a panel's heading and its note
// did not share a line. Every line of controls shares one height (the control tokens) and one center.
describe("one line of controls, one height and one center", () => {
  const ROWS = [".row", ".menu-form", ".head .actions", ".makeup-pick", ".seat-controls", ".record-controls", ".md-bar", ".gantt-tools", ".pager-links", ".field-row-line"];

  it("centers every line of controls", () => {
    for (const sel of ROWS) expect([sel, last(sel, "align-items")]).toEqual([sel, "center"]);
  });

  it("takes every control's height from the control tokens", () => {
    const shared = live.find((r) => r.sels.includes(".btn") && r.sels.includes(".sel > button") && r.sels.includes('input[type="text"]'));
    expect(shared?.body).toMatch(/(?:^|;)\s*height: var\(--control-h\)/);
    // The segmented track: 3 px of rim around segments 6 px short of a control, so the track is one control tall.
    const top = live.filter((r) => !r.media);
    expect(decl(".seg a", "min-height", top)).toEqual(["calc(var(--control-h) - 6px)"]);
    expect(decl(".k-seg button", "min-height", top)).toEqual(["calc(var(--control-h) - 6px)"]);
    expect(decl(".seg", "padding", top)).toContain("3px");
    expect(decl(".k-seg", "padding", top)).toContain("3px");
    // A one-chamber legislature holds the switch's line at a control's height.
    expect(last(".view-switch[data-one-chamber]", "min-height")).toBe("var(--control-h)");
  });

  it("keeps the segmented track one control tall at touch widths, where each segment is 44 px", () => {
    const phone = rules.filter((r) => /max-width: 900px/.test(r.media));
    const track = phone.find((r) => r.sels.includes(":is(.seg, .k-seg):not(:is(.md-bar, .gantt-tools) .seg)"))?.body ?? "";
    expect(track).toMatch(/padding: 0 2px/);
    const seg = phone.find((r) => r.sels.includes(":is(.seg > a, .seg > button, .k-seg button):not(:is(.md-bar, .gantt-tools) button)"))?.body ?? "";
    expect(seg).toMatch(/border-width: 3px 1px/);
    expect(seg).toMatch(/background-clip: padding-box/);
    const thumb = phone.find((r) => r.sels.includes(".seg:not(:is(.md-bar, .gantt-tools) .seg) > .seg-thumb::before"))?.body ?? "";
    expect(thumb).toMatch(/inset: 3px 1px/);
  });

  it("drops a switch's own margin when it sits on a line with other controls", () => {
    const sel = ":is(.head .actions, .row, .menu-form, .makeup-pick, .seat-controls, .seat-bar, .record-controls, .section-head, .k-head) > .view-switch";
    expect(last(sel, "margin-bottom")).toBe("0");
  });

  it("puts a heading and its note on one baseline, and centers controls on a heading's line", () => {
    expect(last(".section-head", "align-items") ?? decl(".k-head", "align-items").at(-1)).toBe("baseline");
    const withControls = ":is(.section-head, .k-head):has(> :is(.row, .btn, .sel, .seg, .k-seg, .pick, form, .view-switch, .menu-form))";
    expect(last(withControls, "align-items")).toBe("center");
  });
});

describe("a label beside a control", () => {
  it("drops the stacked label's bottom margin, so it centers on the control's line", () => {
    expect(last("label", "margin-bottom")).toBe("6px");
    expect(last(".label-inline", "margin")).toBe("0");
  });
});

describe("the Position column", () => {
  // Production, 2026-12-04: a Monitor row's menu was narrower than a Support row's, since the sizer
  // measured the labels at the row's own weight (600 for a graded position, 400 for Monitor).
  it("sizes every position menu to the longest label at one weight", () => {
    expect(last(".sel > button.pos-mark .sel-sizer > span:not(.sel-current)", "font-weight")).toBe("600");
    expect(last(".sel > button:is(.pos-strong_support, .pos-support, .pos-support_if_amended)", "font-weight")).toBe("600");
    const src = source("components/PositionSelect.tsx");
    expect(src).toMatch(/<span className="sel-sizer">\s*\{OPTIONS\.map/);
  });
});
