// K-35: the side panel (design spec sections 4 and 10). A plain click on a name or bill link opens
// the panel; Cmd-click, Ctrl-click, Shift-click, and middle-click stay with the browser, so the
// full page opens as before. Tab and Shift-Tab stay inside the open panel.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SidePanelFrame } from "@/components/SidePanel";
import { PANEL_PARAM, isPlainClick, panelPath, panelUrl, trapFocus } from "@/lib/panel";

const ID = "3f0c1a52-7d4e-4b8a-9a51-2f1c6e0b9d11";
const ORIGIN = "https://kestrel.test";

const plain = { button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, defaultPrevented: false };

describe("which clicks open the panel", () => {
  it("a plain left click does", () => {
    expect(isPlainClick(plain)).toBe(true);
  });

  it.each([
    ["Cmd-click", { metaKey: true }],
    ["Ctrl-click", { ctrlKey: true }],
    ["Shift-click", { shiftKey: true }],
    ["Alt-click", { altKey: true }],
    ["middle-click", { button: 1 }],
    ["right-click", { button: 2 }],
    ["a click another handler already took", { defaultPrevented: true }],
  ])("%s does not", (_name, change) => {
    expect(isPlainClick({ ...plain, ...change })).toBe(false);
  });
});

describe("which links open the panel", () => {
  it.each([
    [`/people/${ID}`, `/people/${ID}`],
    [`/committees/${ID}`, `/committees/${ID}`],
    ["/bills/wa/2025-2026/hb-1001", "/bills/wa/2025-2026/hb-1001"],
    [`/w/acme/bills/${ID}`, `/w/acme/bills/${ID}`],
    [`${ORIGIN}/people/${ID}`, `/people/${ID}`],
  ])("%s", (href, path) => {
    expect(panelPath(href, ORIGIN)).toBe(path);
  });

  it.each([
    ["another site", `https://example.com/people/${ID}`],
    ["a list page", "/bills"],
    ["a vote", `/votes/${ID}`],
    ["a jump within a page", `/people/${ID}#bills`],
    ["a page of a list", `/people/${ID}?billsAfter=${ID}`],
    ["a workspace list", `/w/acme/lists/${ID}`],
    ["a mail link", "mailto:office@leg.wa.gov"],
    ["a person id that is not one", "/people/not-an-id"],
  ])("not %s", (_name, href) => {
    expect(panelPath(href, ORIGIN)).toBeNull();
  });

  it("puts the panel in the address so Back closes it", () => {
    expect(panelUrl(`${ORIGIN}/bills?state=wa`, `/people/${ID}`)).toBe(
      `/bills?state=wa&${PANEL_PARAM}=${encodeURIComponent(`/people/${ID}`)}`,
    );
    expect(panelUrl(`${ORIGIN}/bills?state=wa&${PANEL_PARAM}=x`, null)).toBe("/bills?state=wa");
  });
});

describe("the focus trap", () => {
  const items = ["full", "close", "a", "b"];

  it("wraps Tab from the last control to the first", () => {
    expect(trapFocus(items.length, 3, false)).toBe(0);
  });

  it("wraps Shift-Tab from the first control to the last", () => {
    expect(trapFocus(items.length, 0, true)).toBe(3);
  });

  it("leaves Tab between inner controls to the browser", () => {
    expect(trapFocus(items.length, 1, false)).toBeNull();
    expect(trapFocus(items.length, 2, true)).toBeNull();
  });

  it("pulls focus back in when it is outside the panel", () => {
    expect(trapFocus(items.length, -1, false)).toBe(0);
    expect(trapFocus(items.length, -1, true)).toBe(3);
  });

  it("keeps focus on the panel when it has no controls", () => {
    expect(trapFocus(0, -1, false)).toBe(-1);
  });
});

describe("the panel frame", () => {
  const html = renderToStaticMarkup(
    <SidePanelFrame href={`/people/${ID}`} title="Jamie Pedersen" eyebrow="State senator" onClose={() => {}}>
      <p>Body</p>
    </SidePanelFrame>,
  );

  it("is a labelled modal dialog", () => {
    expect(html).toContain('role="dialog"');
    expect(html).toContain('aria-modal="true"');
    const labelledBy = /aria-labelledby="([^"]+)"/.exec(html)?.[1];
    expect(labelledBy).toBeTruthy();
    expect(html).toContain(`id="${labelledBy}"`);
    expect(html).toMatch(/<h2[^>]*>Jamie Pedersen<\/h2>/);
  });

  it("links to the full page with a real link the panel does not catch", () => {
    const link = /<a([^>]*)>Open full page<\/a>/.exec(html)?.[1] ?? "";
    expect(link).toContain(`href="/people/${ID}"`);
    expect(link).toContain("data-no-panel");
  });

  it("has a close button with a name", () => {
    expect(html).toMatch(/<button[^>]*aria-label="Close panel"/);
  });
});
