// K-452: one button system. Every button and field shares one height token, the small size is 36 px
// and 44 px on a touch screen, every button keeps the 2 px navy focus outline and one disabled look,
// no page rule re-sizes or re-rounds a button outside a short list of reasons, and a field with its
// own button is drawn by one FieldRow (design spec section 4, "Buttons", "Fields", "Controls").
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { FieldRow } from "@/components/FieldRow";
import { MenuSelect } from "@/components/MenuSelect";
import { siteCss } from "./k377-css";
import { declsFor, rulesAt, tokenAt } from "./k434-css";

const WEB = join(__dirname, "..");
const source = (p: string) => readFileSync(join(WEB, p), "utf8");
const css = siteCss();
const DESKTOP = { width: 1280 };
const PHONE = { width: 375 };

/** Every rule (at any width) as its selector list and body, comments removed. */
function allRules(): { selectors: string; body: string }[] {
  const src = css.replace(/\/\*[\s\S]*?\*\//g, "");
  return [...src.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => ({
    selectors: m[1]!.trim().split("\n").pop()!.trim(),
    body: m[2]!,
  }));
}

describe("one height for buttons and fields", () => {
  it("sizes .btn, the select's button, and every typed field from --control-h in one rule", () => {
    const rule = rulesAt(DESKTOP).find((r) => r.selectors.includes(".btn") && r.selectors.includes('input[type="text"]'));
    expect(rule).toBeDefined();
    expect(rule!.selectors).toEqual(expect.arrayContaining([".sel > button", 'input[type="email"]', 'input[type="search"]', "select"]));
    expect(rule!.decls.get("height")).toBe("var(--control-h)");
    expect(tokenAt("--control-h", DESKTOP)).toBe("44px");
    expect(tokenAt("--control-h", PHONE)).toBe("44px");
  });

  it("makes the small size 36 px, and 44 px at 900 px and below", () => {
    expect(declsFor(".btn.small", DESKTOP).get("height")).toBe("var(--control-h-sm)");
    expect(declsFor(".pick.small .btn", DESKTOP).get("height")).toBe("var(--control-h-sm)");
    expect(tokenAt("--control-h-sm", DESKTOP)).toBe("36px");
    expect(tokenAt("--control-h-sm", { width: 900 })).toBe("44px");
    expect(tokenAt("--control-h-sm", PHONE)).toBe("44px");
  });
});

describe("focus and disabled", () => {
  it("gives every button, segment, and select button the 2 px navy outline", () => {
    const sel = ":is(.btn, .seg a, .seg button, .sel > button, .k-btn, .k-ghost, .k-seg button):focus-visible";
    expect(declsFor(sel, DESKTOP).get("outline")).toBe("2px solid var(--navy)");
    expect(declsFor(sel, PHONE).get("outline")).toBe("2px solid var(--navy)");
  });

  it("never drops the outline on a button", () => {
    const dropped = allRules().filter(
      (r) => /\.btn\b|\.seg\b|\.sel > button/.test(r.selectors) && /(^|[;\s])outline\s*:\s*(none|0)\b/.test(r.body),
    );
    expect(dropped.map((r) => r.selectors)).toEqual([]);
  });

  it("dims every disabled button the same way and keeps it still under the pointer", () => {
    expect(declsFor('.btn:is([disabled], [aria-disabled="true"])', DESKTOP).get("opacity")).toBe("0.6");
    expect(declsFor('.btn:not(.primary, .danger):is([disabled], [aria-disabled="true"]):hover', DESKTOP).get("border-color")).toBe(
      "var(--line-strong)",
    );
    expect(declsFor('.btn.primary:is([disabled], [aria-disabled="true"]):hover', DESKTOP).get("background")).toBe("var(--navy)");
    // No other rule sets a button's opacity.
    const others = allRules().filter((r) => /\.btn\b/.test(r.selectors) && /(^|[;\s])opacity\s*:/.test(r.body));
    expect(others.map((r) => r.selectors)).toEqual(['.btn:is([disabled], [aria-disabled="true"])']);
  });

  it("draws the quiet button as a navy word underlined only under the pointer", () => {
    expect(declsFor(".btn.link", DESKTOP).get("text-decoration")).toBe("none");
    expect(declsFor(".btn.link:hover", DESKTOP).get("text-decoration")).toBe("underline");
    expect(declsFor(".btn.link", DESKTOP).get("color")).toBe("var(--navy)");
  });

  it("draws the remove style as the plain pill, never party red or the failed color", () => {
    // K-473 (decision 0525): the spec's buttons are primary, plain and quiet; --bad means "failed".
    expect(declsFor(".btn.danger", DESKTOP).get("color")).toBeUndefined();
    expect(declsFor('.btn.danger:is([disabled], [aria-disabled="true"]):hover', DESKTOP).get("border-color")).toBe("var(--line-strong)");
    expect(allRules().filter((r) => /\.btn\b/.test(r.selectors) && /var\(--(rep|dem|bad)/.test(r.body))).toEqual([]);
  });
});

describe("no one-off button sizes", () => {
  // Each override that sets a button's height or corners, and why it is kept.
  const ALLOWED = new Set([
    ".btn", // the base pill
    '.btn, .sel > button, input:not([type]), input[type="text"], input[type="email"], input[type="password"], input[type="search"], input[type="url"], input[type="tel"], input[type="number"], input[type="date"], select', // the shared height
    ".btn.link", // the quiet button is a word, not a pill
    ".btn.small, .pick.small .btn", // the small size
    ".pub-nav .btn.link", // the header's Sign in: a 44 px touch target at 900 px and below
    ".search-close.btn.link", // the search dialog's Close: 44 px touch target
    ".keys-help-head .btn.link", // the shortcuts dialog's Close: 44 px touch target
    ".bell-head .btn.link", // the bell's Mark all read and Close: 44 px touch target
    ".finder > .note > .btn.link", // Use my location: 44 px touch target on its own line
    ".rep-actions .btn", // a card's long contact label wraps inside its button, from 44 px up
    ".geo-choices .btn", // an address choice may run to two lines, from the small height up
    // The pager's pills restate the small size so they win over the hearings foot's older pager
    // rule in votes.css, which K-452 may not edit (decision 0508).
    ".pager .pager-links .btn",
    ".pager .pager-links .pager-num",
  ]);

  it("sets a button's height or corners only in the allowed rules", () => {
    const found = allRules()
      .filter((r) => /\.btn\b/.test(r.selectors) && /(^|[;\s])(height|min-height|border-radius)\s*:/.test(r.body))
      .map((r) => r.selectors);
    expect(found.filter((s) => !ALLOWED.has(s))).toEqual([]);
  });

  it("drops the re-skins the shared classes now cover", () => {
    for (const gone of [".col-track .btn.primary", ".seen-bar .btn", ".bill-search .btn", ".ws-area .t .btn.link", ".vh-remove-btn", ".pub-nav .btn.primary"]) {
      expect(css).not.toContain(`${gone} {`);
    }
  });
});

describe("a field and its button", () => {
  it("renders the label above, then the field and the button on one row", () => {
    const html = renderToStaticMarkup(
      <FieldRow label="Title" htmlFor="title" button={<button className="btn">Save title</button>}>
        <input id="title" type="text" name="title" />
      </FieldRow>,
    );
    expect(html).toBe(
      '<div class="field-row"><label for="title">Title</label><div class="field-row-line"><div class="field-row-field">' +
        '<input id="title" type="text" name="title"/></div><button class="btn">Save title</button></div></div>',
    );
  });

  it("captions a menu, which names itself, and can hide a search field's label", () => {
    const menu = renderToStaticMarkup(
      <FieldRow label="Client" button={<button className="btn">Save client</button>}>
        <MenuSelect name="clientId" label="Client" options={[{ value: "", label: "No client" }]} />
      </FieldRow>,
    );
    expect(menu).toMatch(/^<div class="field-row"><p class="label">Client<\/p><div class="field-row-line"><div class="field-row-field"><div class="sel/);
    const hidden = renderToStaticMarkup(
      <FieldRow label="Find" htmlFor="q" hideLabel button={<button className="btn">Find</button>}>
        <input id="q" type="search" />
      </FieldRow>,
    );
    expect(hidden).toContain('<label for="q" class="sr-only">Find</label>');
  });

  it("puts the field and the button at the same height, the field growing, 8 px apart, wrapping", () => {
    const line = declsFor(".field-row-line", DESKTOP);
    expect(line.get("display")).toBe("flex");
    expect(line.get("flex-wrap")).toBe("wrap");
    expect(line.get("gap")).toBe("8px");
    expect(line.get("align-items")).toBe("center");
    expect(declsFor(".field-row-field", DESKTOP).get("flex")).toBe("1 1 12rem");
    expect(declsFor(".field-row-line > .btn", DESKTOP).get("flex")).toBe("none");
    expect(declsFor(".field-row > :is(label, .label)", DESKTOP).get("margin")).toBe("0 0 6px");
    // The input, the menu's button, and .btn all take their height from the one rule above.
    const height = rulesAt(DESKTOP).find((r) => r.selectors.includes(".btn") && r.selectors.includes('input[type="text"]'))!;
    expect(height.selectors).toEqual(expect.arrayContaining([".btn", 'input[type="text"]', ".sel > button"]));
    // A 12rem field and a button fit a 320 px aside; past that the button wraps under the field.
    expect(12 * 16 + 8 + 120).toBeLessThanOrEqual(320);
  });

  it("draws the drafting page's Title and Client, New client, and the address finder through it", () => {
    const draft = source("app/w/[ws]/drafts/[id]/page.tsx");
    expect(draft).toMatch(/<FieldRow label="Title" htmlFor="title" button=\{<SubmitButton className="btn">Save title<\/SubmitButton>\}>/);
    expect(draft).toMatch(/<FieldRow label="Client" button=\{<SubmitButton className="btn">Save client<\/SubmitButton>\}>/);
    expect(source("app/w/[ws]/settings/clients/page.tsx")).toMatch(/<FieldRow label="New client" htmlFor="client-name"/);
    expect(source("components/AddressForm.tsx")).toMatch(/<FieldRow\s+label=\{label\}\s+htmlFor="address"/);
  });
});

describe("row actions", () => {
  it("draws Following as a ruled list with a small plain Unfollow on the right", () => {
    const page = source("app/w/[ws]/people/page.tsx");
    const aside = page.slice(page.indexOf('<aside className="aside">'), page.indexOf("</aside>"));
    // GrowList draws the <ul> and its rows, so an unfollowed row folds away (K-1228).
    expect(aside).toMatch(/<GrowList\s+className="row-list"/);
    expect(aside).toContain('<div className="row-list-main">');
    expect(aside).toContain("<ActionForm remove action={unfollowFormAction.bind(null, ws.slug)}>");
    expect(aside).toContain('<SubmitButton className="btn small" aria-label={`Unfollow ${p.name}`}>');
    expect(aside).not.toContain("btn link");
    const li = declsFor(".row-list > li", DESKTOP);
    expect(li.get("display")).toBe("flex");
    expect(li.get("justify-content")).toBe("space-between");
    expect(li.get("border-top")).toBe("1px solid var(--line)");
  });

  it("asks before every remove with the danger style, never a bare link", () => {
    for (const f of ["components/BillTable.tsx", "app/w/[ws]/reports/(index)/page.tsx", "app/w/[ws]/lobbying/page.tsx", "app/w/[ws]/settings/page.tsx"]) {
      const src = source(f);
      for (const m of src.matchAll(/<ConfirmButton[\s\S]*?\/>/g)) expect(m[0]).not.toMatch(/className=/);
    }
    expect(source("components/ConfirmButton.tsx")).toContain('className = "btn small danger"');
  });

  it("uses the plain small pill for Track in a row and Mark all as seen", () => {
    expect(source("components/TrackButton.tsx")).toContain('const cls = small ? "btn small" : "btn primary";');
    expect(source("components/PickButton.tsx")).toContain('className={on ? "btn on" : small ? "btn" : "btn primary"}');
    expect(source("components/SeenBar.tsx")).toContain('<button className="btn small" type="submit">');
  });
});
