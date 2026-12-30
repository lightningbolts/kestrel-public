// K-737: one header capsule holds the alert bell and Ask Kestrel under one border and radius, and
// the Ask part stands alone when signed out. The drawer is a full-height sheet at phone width.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { siteCss } from "./k377-css";

vi.mock("next/navigation", () => ({ usePathname: () => "/w/x", useRouter: () => ({ push: () => undefined }) }));
const { HeaderCapsule } = await import("@/components/assistant/HeaderCapsule");
const { ASK_COPY } = await import("@/lib/assistant/client/copy");

const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");

function rule(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?:^|\\n)\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? "";
}

describe("the header capsule", () => {
  it("holds the bell and Ask Kestrel together, each as its own button", () => {
    const html = renderToStaticMarkup(<HeaderCapsule unread={3} user="u1" />);
    expect(html).toContain('class="ask-capsule"');
    expect(html).toContain('class="bell-button"');
    expect(html).toContain('class="ask-button"');
    expect(html).toContain(`aria-label="${ASK_COPY.button}"`);
    expect(html).toContain(`>${ASK_COPY.button}</span>`);
    expect(html.indexOf("bell-button")).toBeLessThan(html.indexOf("ask-button"));
  });

  it("holds Ask Kestrel alone, with no bell, when signed out", () => {
    const html = renderToStaticMarkup(<HeaderCapsule />);
    expect(html).toContain('class="ask-capsule"');
    expect(html).toContain('class="ask-button"');
    expect(html).not.toContain("bell-button");
    expect(html).toContain(`aria-label="${ASK_COPY.button}"`);
  });

  it("does not draw the drawer before the first click", () => {
    const html = renderToStaticMarkup(<HeaderCapsule unread={0} user="u1" />);
    expect(html).not.toContain("ask-drawer");
    expect(html).toContain('aria-expanded="false"');
  });

  it("is one pill: one radius, one border, a thin divider, and 44 px hit areas", () => {
    const capsule = rule(".ask-capsule");
    expect(capsule).toMatch(/border:\s*1px solid var\(--line-strong\)/);
    expect(capsule).toMatch(/border-radius:\s*999px/);
    expect(capsule.match(/border-radius:/g)).toHaveLength(1);
    expect(rule(".ask-capsule-cell + .ask-capsule-cell")).toMatch(/border-left:\s*1px solid var\(--line\)/);
    expect(rule(".ask-capsule .bell-button")).toMatch(/min-height:\s*44px/);
    expect(rule(".ask-button")).toMatch(/min-height:\s*44px/);
    expect(rule(".ask-capsule .bell-button:focus-visible")).toMatch(/outline:\s*2px solid var\(--navy\)/);
    expect(rule(".ask-button:focus-visible")).toMatch(/outline:\s*2px solid var\(--navy\)/);
  });

  it("is a full-height sheet using dvh at 767 px and below", () => {
    const phone = /@media \(max-width: 767px\) \{([\s\S]*?)\n\}/.exec(css)?.[1] ?? "";
    expect(phone).toMatch(/\.ask-drawer\s*\{[^}]*inset:\s*0;/);
    expect(phone).toMatch(/\.ask-drawer\s*\{[^}]*height:\s*100dvh;/);
    expect(phone).toMatch(/\.ask-drawer\s*\{[^}]*max-height:\s*100dvh;/);
  });

  it("is a dialog that grows from the Ask button on wider screens (K-795)", () => {
    const drawer = rule(".ask-drawer");
    expect(drawer).toMatch(/position:\s*fixed/);
    expect(drawer).toMatch(/top:\s*min\(var\(--ask-anchor-top/);
    expect(drawer).toMatch(/right:\s*min\(var\(--ask-anchor-right/);
    expect(drawer).toMatch(/width:\s*min\(960px, 94vw\)/);
    expect(drawer).toMatch(/height:\s*min\(720px, 86vh\)/);
    expect(drawer).toMatch(/border:\s*1px solid var\(--line\)/);
    expect(drawer).toMatch(/transform-origin:\s*top right/);
  });
});
